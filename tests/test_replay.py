import datetime as dt
import json

import pytest
from synthetic import LagForecaster, berlin, issue_event, market, sources

from copilot.decision_log import DecisionLog
from copilot.hashing import canonical_json, sha256_obj
from copilot.replay import RunIntegrityError, replay_day, verify_run
from copilot.scenario import Scenario, resolve_time
from copilot.schemas import ApprovalStatus, Node, Role
from copilot.settings import SiteSettings

D = dt.date(2026, 3, 10)
D1 = D - dt.timedelta(days=1)
S = SiteSettings.load()
SHA = "0" * 64


def run(scenario: dict | None = None, src=None, extra=(), out=None, reverse=False):
    sc = Scenario.model_validate({"name": "t", **(scenario or {})})
    events = sc.build_events(D, S.release) + list(extra)
    if reverse:
        events = events[::-1]
    return replay_day(D, S, src or sources(), events, SHA, out_dir=out, until="gate")


def readiness(res):
    return [r for r in res.records if r.node == Node.FORECAST_READINESS]


def fingerprint(res):
    return sha256_obj([r.model_dump(mode="json") for r in res.records])


# --------------------------------------------------------------------------- normal path and gate


def test_normal_day_without_approval_queues_reminds_expires_and_bids_nothing():
    res = run()
    assert res.choices() == [
        ("forecast_readiness", "use_xgb"),
        ("draft_approval", "QUEUE"),
        ("draft_approval", "REMIND"),
        ("draft_approval", "EXPIRE"),
        ("draft_approval", "NO_BID"),
    ]
    r = readiness(res)[0]
    assert r.as_of == berlin(D1, "07:45") and r.trigger == "event:forecast_job:xgb-2026-03-10:v1"
    assert r.reason_codes == ("XGB_READY",) and r.approval.status == ApprovalStatus.NOT_REQUIRED
    gate = res.records[-1]
    assert gate.as_of == berlin(D1, "12:00") and gate.reason_codes == ("DRAFT_NOT_APPROVED",)
    assert gate.evidence[2].value == r.record_id


def test_scenario_times_are_local_and_relative_to_the_day():
    assert resolve_time(D, "D-1 07:45") == berlin(D1, "07:45")
    assert resolve_time(dt.date(2026, 3, 29), "D-1 12:00") == dt.datetime(2026, 3, 28, 11, tzinfo=dt.UTC)
    with pytest.raises(ValueError):
        resolve_time(D, "07:45")


def test_records_carry_versions_and_cite_their_snapshot():
    res = run()
    queued = {r.draft_id: r.snapshot_hash for r in res.records if r.choice == "QUEUE"}
    for r in res.records:
        assert r.versions.bess_commit == S.bess_commit and r.snapshot_hash in res.snapshots
        if r.choice in ("REMIND", "EXPIRE", "APPROVE", "REJECT"):  # they act on the draft and cite its snapshot
            assert r.snapshot_hash == queued[r.draft_id]
            assert res.snapshots[r.snapshot_hash].content.as_of <= r.as_of
        else:
            assert res.snapshots[r.snapshot_hash].content.as_of == r.as_of


# --------------------------------------------------------------------------- fallbacks and holds


def test_forecast_after_the_deadline_is_late():
    res = run({"forecast": [{"at": "D-1 10:45", "run_at": "D-1 10:40"}]})
    r = readiness(res)
    assert [(x.choice, x.reason_codes, x.as_of) for x in r] == [
        ("fallback_naive", ("FORECAST_LATE",), berlin(D1, "10:30"))
    ]
    exc = [x for x in res.records if x.node == Node.PRE_GATE_EXCEPTION]
    assert [(x.choice, x.trigger, x.as_of) for x in exc] == [
        ("REPLAN", "event:forecast_job:xgb-2026-03-10:v1", berlin(D1, "10:45"))
    ]


def test_forecast_exactly_at_the_deadline_is_late():
    """Clock deadlines are processed before events at the same instant."""
    res = run({"forecast": [{"at": "D-1 10:30", "run_at": "D-1 10:25"}]})
    assert [(x.choice, x.trigger) for x in readiness(res)] == [("fallback_naive", "clock:forecast_deadline")]


def test_no_forecast_before_the_deadline_means_no_decision_yet():
    res = run({"forecast": []})
    assert [x.as_of for x in readiness(res)] == [berlin(D1, "10:30")]


def test_stale_forecast_falls_back():
    src = sources(forecaster=LagForecaster(horizon=2))
    stale = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-2 12:59:59"}]}, src=src)
    fresh = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-2 13:00"}]}, src=sources())
    assert readiness(stale)[0].reason_codes == ("FORECAST_STALE",)
    assert readiness(fresh)[0].choice == "use_xgb"


def test_incomplete_forecast_falls_back():
    res = run({"forecast": [{"at": "D-1 07:45", "null_slots": [40]}]})
    assert [(x.choice, x.reason_codes) for x in readiness(res)] == [("fallback_naive", ("FORECAST_INCOMPLETE",))]


def test_forecast_worse_than_naive_falls_back():
    res = run(src=sources(forecaster=LagForecaster(bias=80.0)))
    r = readiness(res)[0]
    assert (r.choice, r.reason_codes) == ("fallback_naive", ("FORECAST_WORSE_THAN_NAIVE",))
    check = next(c for c in r.options[0].checks if c.name == "rolling_error")
    assert not check.passed and "limit x1.10" in check.detail


def test_hold_escalates_then_a_later_forecast_resolves_it():
    short = market(first=D - dt.timedelta(days=5))  # no week-old prices: the naive fallback is impossible
    res = run({"forecast": [{"at": "D-1 11:00", "run_at": "D-1 10:55"}]}, src=sources(market_data=short))
    hold, use = readiness(res)
    assert hold.choice == "hold" and hold.as_of == berlin(D1, "10:30")
    assert hold.escalation.fields == ("price_forecast",) and hold.escalation.owner == Role.OPERATOR
    assert hold.escalation.respond_by == berlin(D1, "11:30")
    assert set(hold.reason_codes) == {"FORECAST_LATE", "NAIVE_UNAVAILABLE"}
    assert use.choice == "use_xgb" and use.prior_record_id == hold.record_id
    assert any("not evaluable" in c.detail for c in use.options[0].checks)


def test_explanations_cite_the_evidence_they_state():
    r = readiness(run(src=sources(forecaster=LagForecaster(bias=80.0))))[0]
    first, mae = r.explanation[0], r.explanation[1]
    assert "FORECAST_WORSE_THAN_NAIVE" in first.text and set(first.evidence) == {3, 4, 8, 9}
    for i in mae.evidence:
        v = r.evidence[i].value
        assert (f"{v:.1f}" if isinstance(v, float) and i in (3, 4) else str(v) if i == 8 else f"{v:.2f}") in mae.text
    late = readiness(run({"forecast": []}))[0]
    assert late.explanation[0].evidence == (0,) and late.evidence[0].value == "not_issued"


# --------------------------------------------------------------------------- revisions and duplicates


def test_revision_lifecycle_never_retriggers_on_stale_versions():
    extra = [
        issue_event(D, berlin(D1, "08:00"), version=1),  # a lower version arriving after v2
        issue_event(D, berlin(D1, "07:45"), run_at=berlin(D1, "07:40"), version=2),  # duplicate of v2
    ]
    res = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40", "version": 2}]}, extra=extra)
    assert [x.trigger for x in readiness(res)] == ["event:forecast_job:xgb-2026-03-10:v2"]
    actions = [(t["item"], t["action"]) for t in res.trace]
    assert ("forecast_job:xgb-2026-03-10:v2", "duplicate_dropped") in actions
    assert ("forecast_job:xgb-2026-03-10:v1", "superseded_on_arrival") in actions


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_copies_at_one_instant_are_both_rejected(reverse):
    extra = [issue_event(D, berlin(D1, "07:45"), run_at=berlin(D1, "07:40"), null_slots=(1,))]
    res = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=extra, reverse=reverse)
    assert [t["action"] for t in res.trace].count("conflict_rejected") == 2
    assert [(x.choice, x.reason_codes) for x in readiness(res)] == [("fallback_naive", ("FORECAST_LATE",))]


def test_a_later_conflicting_copy_loses_to_the_earlier_one():
    extra = [issue_event(D, berlin(D1, "08:00"), run_at=berlin(D1, "07:40"), null_slots=(1,))]
    res = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=extra)
    assert [x.choice for x in readiness(res)] == ["use_xgb"]
    assert [t["action"] for t in res.trace].count("conflict_rejected") == 1


def test_retraction_is_a_state_change_and_history_is_kept(tmp_path):
    sc = {"forecast": [{"at": "D-1 07:45"}, {"at": "D-1 08:00", "version": 2, "retracted": True}]}
    res = run(sc, out=tmp_path / "r")
    assert ("forecast_job:xgb-2026-03-10:v2", "retracted") in [(t["item"], t["action"]) for t in res.trace]
    gate = res.snapshots[res.records[-1].snapshot_hash].content
    assert gate.forecast.status == "not_issued"
    rows = [json.loads(x) for x in (tmp_path / "r" / "events.jsonl").read_text().splitlines()]
    kept = {
        (r["event"]["version"], r["event"]["retracted"], r["action"])
        for r in rows
        if r["event"]["source"] == "forecast_job"
    }
    assert kept == {(1, False, "new"), (2, True, "retracted")}


# --------------------------------------------------------------------------- determinism and leakage


def test_replay_is_deterministic_and_independent_of_script_order():
    sc = {"forecast": [{"at": "D-1 07:45", "null_slots": [3]}, {"at": "D-1 09:00", "version": 2}]}
    a, b, c = run(sc), run(sc), run(sc, reverse=True)
    assert fingerprint(a) == fingerprint(b) == fingerprint(c)
    assert canonical_json(a.trace) == canonical_json(c.trace)


def test_target_day_prices_do_not_change_any_decision():
    a = run(src=sources(market_data=market()))
    b = run(src=sources(market_data=market(override={D: 5000.0})))
    assert fingerprint(a) == fingerprint(b)


def test_nothing_is_decided_after_the_gate():
    gate = berlin(D1, "12:00")
    extra = [issue_event(D, gate, version=2), issue_event(D, gate + dt.timedelta(seconds=1), version=3)]
    with_late = run(extra=extra)
    assert all(r.as_of <= gate for r in with_late.records)
    assert [t["action"] for t in with_late.trace].count("after_gate") == 2
    assert fingerprint(with_late) == fingerprint(run())


def test_omitted_afrr_results_stay_pending_at_the_gate():
    res = run({"market_results": {"afrr": {"omit": True}}})
    gate = res.snapshots[res.records[-1].snapshot_hash].content
    assert gate.afrr_results.status == "pending" and gate.fcr_results.status == "released"


def test_delayed_afrr_results_are_visible_only_after_release():
    res = run({"market_results": {"afrr": {"at": "D-1 11:15"}}, "forecast": [{"at": "D-1 10:45"}]})
    first = res.snapshots[readiness(res)[0].snapshot_hash].content  # decided at 10:30
    assert first.afrr_results.status == "pending"
    gate = res.snapshots[res.records[-1].snapshot_hash].content
    assert gate.afrr_results.released_at == berlin(D1, "11:15")


# --------------------------------------------------------------------------- output files


def test_outputs_are_written_and_verifiable(tmp_path):
    res = run(out=tmp_path / "run")
    log = DecisionLog(tmp_path / "run" / "decisions.jsonl")
    assert [r.record_hash for r in log.records()] == [r.record_hash for r in res.records]
    for r in res.records:
        assert (tmp_path / "run" / "snapshots" / f"{r.snapshot_hash}.json").exists()
    assert (tmp_path / "run" / "trace.jsonl").read_text().count("\n") == len(res.trace)
    with pytest.raises(FileExistsError):
        run(out=tmp_path / "run")


def test_verify_run_detects_a_changed_or_missing_snapshot(tmp_path):
    res = run(out=tmp_path / "r")
    assert len(verify_run(tmp_path / "r")) == len(res.records)
    path = tmp_path / "r" / "snapshots" / f"{res.records[-1].snapshot_hash}.json"
    path.write_text(path.read_text().replace(S.bess_commit, "f" * 40))
    with pytest.raises(RunIntegrityError, match="does not match"):
        verify_run(tmp_path / "r")
    path.unlink()
    with pytest.raises(RunIntegrityError, match="missing"):
        verify_run(tmp_path / "r")


# --------------------------------------------------------------------------- review fixes (Codex, week 2)


class NoModel(LagForecaster):
    def predict(self, day, info, resolution):
        raise ValueError("no forward-fold model for year 2026, horizon 3")


def test_a_missing_model_or_horizon_falls_back_instead_of_aborting():
    res = run(src=sources(forecaster=NoModel()))
    r = readiness(res)[0]
    assert (r.choice, r.reason_codes) == ("fallback_naive", ("FORECAST_UNAVAILABLE",))
    assert res.snapshots[r.snapshot_hash].content.quality.status == "insufficient_history"


def test_unreleased_afrr_commitments_are_never_validated():
    import polars as pl
    from synthetic import plan_frame

    plan = plan_frame((D,)).with_columns(
        pl.when(pl.col("q") == 1).then(0.7).otherwise(pl.col("afrr_pos_mw")).alias("afrr_pos_mw")
    )
    res = run({"market_results": {"afrr": {"omit": True}}}, src=sources(plan=plan))
    gate = res.snapshots[res.records[-1].snapshot_hash].content
    assert gate.commitments[0].fcr_share == 0.8 and gate.commitments[0].afrr_pos_mw is None


def test_a_job_run_before_the_training_data_was_published_is_refused():
    from copilot.snapshot import LookAheadError

    src = sources(forecaster=LagForecaster(horizon=2), training_cutoff=lambda d: D1)  # trained through D-1
    with pytest.raises(LookAheadError, match="trained on later data"):
        run({"forecast": [{"at": "D-1 07:45", "run_at": "D-2 12:00"}]}, src=src)
    assert readiness(run(src=sources(training_cutoff=lambda d: D1)))[0].choice == "use_xgb"


def test_events_for_another_site_are_ignored():
    foreign = issue_event(D, berlin(D1, "07:45")).model_copy(update={"asset_id": "BESS-02"})
    res = run({"forecast": []}, extra=[foreign])
    assert [x.as_of for x in readiness(res)] == [berlin(D1, "10:30")]
    assert ("forecast_job:xgb-2026-03-10:v1", "other_site") in [(t["item"], t["action"]) for t in res.trace]


# --------------------------------------------------------------------------- review fixes, round 2


def test_a_conflict_at_the_gate_does_not_reach_back_to_an_earlier_valid_copy():
    gate = berlin(D1, "12:00")
    a = issue_event(D, gate, run_at=berlin(D1, "07:40"))
    b = issue_event(D, gate, run_at=berlin(D1, "07:40"), null_slots=(2,))
    base = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]})
    with_conflict = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=[a, b])
    assert fingerprint(with_conflict) == fingerprint(base)


def test_a_foreign_copy_never_suppresses_our_event():
    foreign = issue_event(D, berlin(D1, "07:45"), run_at=berlin(D1, "07:40"), null_slots=(2,))
    foreign = foreign.model_copy(update={"asset_id": "BESS-02"})
    res = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=[foreign])
    assert [x.choice for x in readiness(res)] == ["use_xgb"]


def test_tied_copies_are_logged_in_the_same_order_whatever_the_script_order(tmp_path):
    """Two different payloads with the same processing key: only the content-hash tie-break orders them."""
    extra = [issue_event(D, berlin(D1, "07:45"), run_at=berlin(D1, "07:40"), null_slots=(5,))]
    run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=extra, out=tmp_path / "a")
    run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=extra, out=tmp_path / "b", reverse=True)
    a, b = ((tmp_path / x / "events.jsonl").read_text() for x in "ab")
    assert a == b and a.count("conflict_rejected") == 2


def test_a_plan_without_afrr_columns_still_freezes_when_afrr_is_not_released():
    from synthetic import plan_frame

    plan = plan_frame((D,), leaky=False).drop("afrr_pos_mw", "afrr_neg_mw")
    res = run({"market_results": {"afrr": {"omit": True}}}, src=sources(plan=plan))
    assert res.records[-1].choice == "NO_BID"


def test_training_guard_uses_the_fold_bess_would_pick():
    """Hourly data end two days early: bess picks the fold by the last hourly day, not the delivery day."""
    from copilot.snapshot import LookAheadError

    day = dt.date(2026, 1, 1)
    trunc = market(first=dt.date(2025, 11, 1))
    trunc = type(trunc)(
        trunc.hour.truncated_before(dt.datetime(2025, 12, 30, 23, tzinfo=dt.UTC)),
        trunc.quarterhour.truncated_before(dt.datetime(2025, 12, 30, 23, tzinfo=dt.UTC)),
    )
    picked = []

    def cutoff(decision_day):
        picked.append(decision_day)
        return dt.date(2025, 12, 31) if decision_day.year == 2026 else dt.date(2024, 12, 31)

    src = sources(days=(day,), market_data=trunc, forecaster=LagForecaster(horizon=2), training_cutoff=cutoff)
    sc = Scenario(name="t", forecast=({"at": "D-1 07:45", "run_at": "D-1 07:40"},))
    replay_day(day, S, src, sc.build_events(day, S.release), SHA, until="gate")
    assert dt.date(2025, 12, 31) in picked  # last hourly day 2025-12-30 -> the 2025 fold
    with pytest.raises(LookAheadError):  # a 2025 fold trained through D-1 while only D-2 was known
        src2 = sources(
            days=(day,), market_data=market(first=dt.date(2025, 11, 1)), training_cutoff=lambda d: dt.date(2026, 1, 1)
        )
        replay_day(day, S, src2, sc.build_events(day, S.release), SHA, until="gate")


def test_verify_run_requires_the_terminal_gate_record(tmp_path):
    run(out=tmp_path / "r")
    log = tmp_path / "r" / "decisions.jsonl"
    log.write_text(log.read_text().splitlines()[0] + "\n")
    with pytest.raises(RunIntegrityError, match="gate-freeze"):
        verify_run(tmp_path / "r")
    with pytest.raises(RunIntegrityError, match="no decision log"):
        verify_run(tmp_path / "missing")


def test_hold_and_success_claims_cite_owner_deadline_and_slot_total():
    short = market(first=D - dt.timedelta(days=5))
    hold = readiness(run({"forecast": []}, src=sources(market_data=short)))[0]
    claim = hold.explanation[-1]
    assert {11, 12} <= set(claim.evidence)
    assert hold.evidence[11].value == "operator" and hold.evidence[12].value in claim.text
    ok = readiness(run())[0]
    assert 10 in ok.explanation[0].evidence and str(ok.evidence[10].value) in ok.explanation[0].text


def test_deadline_evidence_keeps_seconds():
    from copilot.nodes import forecast_readiness as fr

    assert fr._iso(dt.datetime(2026, 3, 9, 10, 40, 58, tzinfo=dt.UTC)) == "2026-03-09T10:40:58Z"


def test_durable_mkdir_tolerates_a_parent_created_concurrently(tmp_path, monkeypatch):
    from pathlib import Path

    from copilot import replay as rp

    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: False if self == tmp_path / "runs" else real_exists(self))
    (tmp_path / "runs").mkdir()  # another replay got there first
    rp._durable_mkdir(tmp_path / "runs" / "a")
    assert (tmp_path / "runs" / "a").is_dir()
