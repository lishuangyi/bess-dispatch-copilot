"""Reconciliation after the gate: the simulated DA result and statement against the frozen draft, on synthetic days."""

import ast
import datetime as dt
from pathlib import Path

from synthetic import sources

from copilot.replay import replay_day, verify_run
from copilot.scenario import Scenario
from copilot.schemas import Node
from copilot.settings import SiteSettings

D = dt.date(2026, 3, 10)
S = SiteSettings.load()
SHA = "0" * 64
APPROVE = [{"at": "D-1 11:00", "draft": 1, "action": "approve", "role": "trader"}]


def run(approvals=APPROVE, out=None, until="settlement", **world):
    sc = Scenario.model_validate({"name": "t", "approvals": approvals, **world})
    return replay_day(
        D,
        S,
        sources(),
        sc.build_events(D, S.release, S.site_id),
        SHA,
        out,
        world_specs=(sc.da_result, sc.settlement),
        until=until,
    )


def recon(res):
    return [(r.trigger.split(":")[0], r.choice, r.reason_codes) for r in res.records if r.node == Node.RECONCILIATION]


def ev(rec, path):
    return next(e.value for e in rec.evidence if e.path == path)


def test_normal_day_reconciles_both_stages_and_the_run_verifies(tmp_path):
    res = run(out=tmp_path / "r")
    assert recon(res) == [
        ("event", "CONSISTENT", ("LEDGER_MATCHES",)),
        ("event", "CONSISTENT", ("LEDGER_MATCHES",)),
    ]
    gate = next(k for k, r in enumerate(res.records) if r.choice == "FREEZE")
    assert all(r.node == Node.RECONCILIATION for r in res.records[gate + 1 :])
    last = res.records[-1]
    assert last.plan_hash == res.records[gate].plan_hash
    assert abs(ev(last, "ledger.ledger_da_cash_eur") - ev(last, "ledger.reported_da_cash_eur")) < 1e-6
    assert len(verify_run(tmp_path / "r")) == len(res.records)


def test_partial_fill_is_flagged_at_the_result_and_settles_consistently():
    res = run(da_result={"fill": [{"from": "D 05:00", "until": "D 07:00", "value": 0.5}]})
    (s1, c1, r1), (s2, c2, r2) = recon(res)
    assert (c1, r1) == ("FLAG", ("AWARD_MISMATCH",))
    assert (c2, r2) == ("CONSISTENT", ("LEDGER_MATCHES",))  # the statement matches the (partial) award
    flag = [r for r in res.records if r.choice == "FLAG"][0]
    assert flag.escalation.fields == ("award_matches_bid",) and flag.escalation.owner.value == "asset_manager"


def test_wrong_reported_price_shortfall_cash_and_fcr_errors_are_flagged():
    res = run(
        da_result={"price_error": [{"from": "D 10:00", "until": "D 11:00", "value": 5.0}]},
        settlement={
            "shortfall": [{"from": "D 00:00", "until": "D+1 00:00", "value": 0.01}],  # every traded slot
            "cash_error": [{"from": "D 08:00", "until": "D 09:00", "value": 3.0}],
            "fcr_eur_delta": -2.0,
        },
    )
    (_, c1, r1), (_, c2, r2) = recon(res)
    assert (c1, r1) == ("FLAG", ("PRICE_MISMATCH",))
    assert c2 == "FLAG" and set(r2) == {"CASH_MISMATCH", "DELIVERY_SHORTFALL", "FCR_PAY_MISMATCH"}


def test_missing_result_waits_at_the_deadline_and_the_statement_is_checked_against_the_bid():
    res = run(da_result={"omit": True})
    assert recon(res) == [
        ("clock", "WAIT", ("DA_RESULT_MISSING",)),
        ("event", "CONSISTENT", ("LEDGER_MATCHES",)),
    ]
    assert ev(res.records[-1], "ledger.expected_award_source") == "frozen_bid"


def test_late_statement_waits_then_reconciles_on_arrival():
    res = run(settlement={"at": "D+2 09:00"})
    assert [x[:2] for x in recon(res)] == [("event", "CONSISTENT"), ("clock", "WAIT"), ("event", "CONSISTENT")]
    assert res.records[-2].reason_codes == ("SETTLEMENT_MISSING",)


def test_no_bid_day_reconciles_to_no_award_and_the_reserves():
    res = run(approvals=[])
    gate = next(r for r in res.records if r.choice == "NO_BID")
    assert gate.plan_hash is not None  # the expired draft
    recs = [r for r in res.records if r.node == Node.RECONCILIATION]
    assert [r.choice for r in recs] == ["CONSISTENT", "CONSISTENT"]
    assert all(r.plan_hash is None for r in recs)  # nothing was bid
    assert ev(recs[-1], "ledger.awarded_mwh") == 0


def test_until_gate_stops_after_the_freeze():
    res = run(until="gate")
    assert res.records[-1].choice == "FREEZE" and not recon(res)


def test_post_gate_injections_never_change_a_pre_gate_record():
    plain = run()
    noisy = run(
        da_result={"fill": [{"from": "D 00:00", "until": "D+1 00:00", "value": 0.0}]},
        settlement={"omit": True},
    )
    gate = next(k for k, r in enumerate(plain.records) if r.choice == "FREEZE")
    assert [r.record_hash or r.model_dump() for r in plain.records[: gate + 1]] == [
        r.record_hash or r.model_dump() for r in noisy.records[: gate + 1]
    ]


def test_the_ledger_shares_no_code_with_the_simulator_or_bess():
    tree = ast.parse(Path("src/copilot/nodes/reconciliation.py").read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert not any(m and (m.startswith("bess") or m in ("copilot.world", "copilot.solver")) for m in mods)
