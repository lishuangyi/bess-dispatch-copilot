"""Approval queue on synthetic days: drafting, human actions, reminders, expiry and the gate freeze."""

import datetime as dt

import pytest
from synthetic import berlin, plan_frame, sources

from copilot import replay as replay_mod
from copilot.plan import Plan
from copilot.replay import RunIntegrityError, replay_day, verify_run
from copilot.scenario import Scenario, draft_id
from copilot.schemas import ApprovalStatus, Check, Event, MarketResultPayload, Role
from copilot.settings import SiteSettings
from copilot.validator import ValidationResult

D = dt.date(2026, 3, 10)
D1 = D - dt.timedelta(days=1)
S = SiteSettings.load()
SHA = "0" * 64
DRAFT1 = draft_id("BESS-01", D, 1)


def run(approvals=(), src=None, extra=(), out=None, **scenario):
    sc = Scenario.model_validate({"name": "t", "approvals": list(approvals), **scenario})
    return replay_day(
        D, S, src or sources(), sc.build_events(D, S.release, S.site_id) + list(extra), SHA, out, until="gate"
    )


def approve(at="D-1 11:00", draft=1, **kw):
    return {"at": at, "draft": draft, "action": "approve", "role": "trader", **kw}


def da(res):
    return [r for r in res.records if r.node.value == "draft_approval"]


def test_draft_waits_for_the_afrr_results_then_is_approved_and_frozen():
    res = run([approve()])
    assert res.choices() == [
        ("forecast_readiness", "use_xgb"),
        ("draft_approval", "QUEUE"),
        ("draft_approval", "APPROVE"),
        ("draft_approval", "FREEZE"),
    ]
    assert any(t["action"] == "awaiting_reserves" and t["at"] == berlin(D1, "07:45") for t in res.trace)
    q, a, f = da(res)
    assert q.as_of == berlin(D1, "10:00") and q.trigger == "event:afrr_results:afrr-2026-03-10:v1"
    assert q.draft_id == DRAFT1 and q.approval.status == ApprovalStatus.PENDING
    assert q.approval.role == Role.TRADER and q.approval.expires_at == berlin(D1, "12:00")
    assert q.approval.plan_hash == q.plan_hash and res.plans[q.plan_hash].forecast_source == "xgb"
    # the approval binds the draft's plan and snapshot
    assert a.prior_record_id == q.record_id and a.approval.status == ApprovalStatus.APPROVED
    assert (a.plan_hash, a.snapshot_hash) == (q.plan_hash, q.snapshot_hash)
    assert a.approval.decided_at == berlin(D1, "11:00")
    # the reminder found nothing pending; the gate re-validated and froze the same plan
    assert any(t["action"] == "no_pending_draft" for t in res.trace)
    assert f.plan_hash == q.plan_hash and f.prior_record_id == a.record_id and f.as_of == berlin(D1, "12:00")
    assert all(c.passed for c in f.options[0].checks)


def test_fallback_draft_uses_the_naive_forecast_then_the_late_xgb_replaces_it():
    res = run(
        [approve("D-1 10:40"), approve("D-1 11:00", draft=2)], forecast=[{"at": "D-1 10:45", "run_at": "D-1 10:40"}]
    )
    assert [r.choice for r in res.records] == [
        "fallback_naive",
        "QUEUE",
        "APPROVE",
        "REPLAN",
        "SUPERSEDE",
        "QUEUE",
        "APPROVE",
        "FREEZE",
    ]
    q1, q2 = (r for r in res.records if r.choice == "QUEUE")
    assert q1.as_of == berlin(D1, "10:30") and q1.trigger.startswith("record:")
    assert res.plans[q1.plan_hash].forecast_source == "naive"
    assert res.plans[q2.plan_hash].forecast_source == "xgb" and q2.draft_id == draft_id("BESS-01", D, 2)
    assert res.records[-1].plan_hash == q2.plan_hash


def test_a_revision_before_the_first_draft_is_used_by_it():
    res = run(
        forecast=[
            {"at": "D-1 07:45", "run_at": "D-1 07:40", "null_slots": [10]},
            {"at": "D-1 08:15", "run_at": "D-1 08:10", "version": 2},
        ]
    )
    assert any(t["action"] == "deferred" and t["at"] == berlin(D1, "08:15") for t in res.trace)
    q = next(r for r in res.records if r.choice == "QUEUE")
    assert readiness_choice(res) == "fallback_naive" and res.plans[q.plan_hash].forecast_source == "xgb"


def readiness_choice(res):
    return next(r.choice for r in res.records if r.node.value == "forecast_readiness")


def test_pending_draft_is_reminded_then_expires():
    res = run()
    _, rem, exp, gate = da(res)
    assert rem.as_of == berlin(D1, "11:45") and rem.escalation.owner == Role.TRADER
    assert rem.escalation.respond_by == berlin(D1, "12:00") and rem.reason_codes == ("DRAFT_PENDING",)
    assert exp.approval.status == ApprovalStatus.EXPIRED and gate.reason_codes == ("DRAFT_NOT_APPROVED",)


def test_rejected_draft_and_a_later_approval_of_it():
    res = run([{**approve(), "action": "reject"}, approve("D-1 11:10")])
    choices = [r.choice for r in da(res)]
    assert choices == ["QUEUE", "REJECT", "REFUSE", "NO_BID"]
    assert da(res)[2].reason_codes == ("ALREADY_DECIDED",)
    assert da(res)[-1].reason_codes == ("DRAFT_REJECTED",)


@pytest.mark.parametrize(
    "action,reason",
    [
        (approve(role="operator"), "ROLE_NOT_ALLOWED"),
        (approve(draft=2), "UNKNOWN_DRAFT"),
        (approve(plan_hash="1" * 64), "PLAN_HASH_MISMATCH"),
        (approve(snapshot_hash="2" * 64), "SNAPSHOT_MISMATCH"),
    ],
)
def test_invalid_actions_are_refused_and_recorded(action, reason):
    res = run([action])
    refuse = next(r for r in res.records if r.choice == "REFUSE")
    assert refuse.reason_codes == (reason,) and refuse.approval.status == ApprovalStatus.NOT_REQUIRED
    assert res.records[-1].reason_codes == ("DRAFT_NOT_APPROVED",)


def test_an_action_quoting_the_right_hashes_is_applied():
    first = run()
    q = da(first)[0]
    res = run([approve(plan_hash=q.plan_hash, snapshot_hash=q.snapshot_hash)])
    assert res.records[-1].choice == "FREEZE"


def test_refused_role_then_the_trader_after_the_reminder():
    res = run([approve(role="operator"), approve("D-1 11:50")])
    assert [r.choice for r in da(res)] == ["QUEUE", "REFUSE", "REMIND", "APPROVE", "FREEZE"]


def test_approval_after_the_gate_changes_nothing():
    res = run([approve("D-1 12:05")])
    assert res.records[-1].choice == "NO_BID"
    assert any(t["action"] == "after_gate" and "operator_console" in t["item"] for t in res.trace)


def test_duplicate_approval_is_applied_once():
    a = approve()
    sc = Scenario.model_validate({"name": "t", "approvals": [a]})
    events = sc.build_events(D, S.release, S.site_id)
    res = replay_day(D, S, sources(), events + [events[-1]], SHA, until="gate")
    assert [r.choice for r in da(res)] == ["QUEUE", "APPROVE", "FREEZE"]
    assert any(t["action"] == "duplicate_dropped" for t in res.trace)


def test_approval_for_another_site_is_ignored():
    sc = Scenario.model_validate({"name": "t", "approvals": [approve()]})
    ev = sc.build_events(D, S.release, "BESS-02")[-1]
    res = run(extra=[ev])
    assert res.records[-1].choice == "NO_BID" and any(t["action"] == "other_site" for t in res.trace)


def test_no_day_end_level_blocks_and_escalates():
    res = run([approve()], src=sources(plan=plan_frame([D]).drop("e_end_day")))
    b = da(res)[0]
    assert b.choice == "BLOCK" and b.reason_codes == ("NO_PLAN_TARGETS",)
    assert b.escalation.owner == Role.OPERATOR and b.escalation.respond_by == berlin(D1, "11:30")
    assert [r.choice for r in da(res)][-2:] == ["REFUSE", "NO_BID"]  # nothing to approve
    assert res.records[-1].reason_codes == ("DRAFT_BLOCKED",)


def test_validator_veto_blocks_and_keeps_the_vetoed_plan(monkeypatch, tmp_path):
    def veto(plan, *a, **kw):
        return ValidationResult(
            passed=False, plan_hash=plan.sha256, rules="t", checks=(Check(name="reserve_energy", passed=False),)
        )

    monkeypatch.setattr(replay_mod, "validate_plan", veto)
    res = run(out=tmp_path / "r")
    b = da(res)[0]
    assert b.choice == "BLOCK" and b.reason_codes == ("VALIDATOR_VETO",) and b.plan_hash in res.plans
    assert b.evidence[2].value == ["reserve_energy"]
    assert verify_run(tmp_path / "r")[-1].reason_codes == ("DRAFT_BLOCKED",)


def test_reserves_never_released_means_no_draft():
    res = run([approve()], market_results={"afrr": {"omit": True}})
    assert [r.choice for r in da(res)] == ["REFUSE", "NO_BID"]
    assert res.records[-1].reason_codes == ("NO_DRAFT",)


def test_approved_plan_invalid_at_the_gate_is_not_frozen():
    # the aFRR results are withdrawn after the approval: the gate snapshot no longer shows the commitments
    withdraw = Event(
        source="afrr_results",
        dedupe_key=f"afrr-{D}",
        version=2,
        retracted=True,
        available_at=berlin(D1, "11:30"),
        effective_at=dt.datetime(2026, 3, 9, 23, tzinfo=dt.UTC),
        effective_until=dt.datetime(2026, 3, 10, 23, tzinfo=dt.UTC),
        payload=MarketResultPayload(market="afrr", delivery_day=D),
    )
    res = run([approve()], extra=[withdraw])
    gate = res.records[-1]
    assert gate.choice == "NO_BID" and gate.reason_codes == ("APPROVED_PLAN_INVALID_AT_GATE",)
    assert "reserves_match_commitments" in gate.evidence[4].value


def test_plans_are_written_before_records_and_verified(tmp_path):
    out = tmp_path / "r"
    res = run([approve()], out=out)
    recs = verify_run(out)
    assert [r.record_hash for r in recs] == [r.record_hash for r in res.records]
    h = res.records[-1].plan_hash
    path = out / "plans" / f"{h}.json"
    assert Plan.model_validate_json(path.read_text()).sha256 == h
    plan = Plan.model_validate_json(path.read_text())
    path.write_text(plan.model_copy(update={"objective_da_eur": 0.0}).model_dump_json())
    with pytest.raises(RunIntegrityError, match="plan"):
        verify_run(out)
    path.unlink()
    with pytest.raises(RunIntegrityError, match="missing plan"):
        verify_run(out)


def test_approval_path_is_deterministic():
    a, b = run([approve()]), run([approve()])
    assert [r.model_dump() for r in a.records] == [r.model_dump() for r in b.records]
