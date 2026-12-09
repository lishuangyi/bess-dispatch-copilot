import datetime as dt

import pytest
from synthetic import LagForecaster, berlin, issue_event, market, sources

from copilot.decision_log import DecisionLog
from copilot.hashing import canonical_json, sha256_obj
from copilot.replay import replay_day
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
    return replay_day(D, S, src or sources(), events, SHA, out_dir=out)


def readiness(res):
    return [r for r in res.records if r.node == Node.FORECAST_READINESS]


def fingerprint(res):
    return sha256_obj([r.model_dump(mode="json") for r in res.records])


# --------------------------------------------------------------------------- normal path and gate


def test_normal_day_uses_xgb_then_freezes_no_bid():
    res = run()
    assert res.choices() == [("forecast_readiness", "use_xgb"), ("draft_approval", "NO_BID")]
    r = readiness(res)[0]
    assert r.as_of == berlin(D1, "07:45") and r.trigger == "event:forecast_job:xgb-2026-03-10:v1"
    assert r.reason_codes == ("XGB_READY",) and r.approval.status == ApprovalStatus.NOT_REQUIRED
    gate = res.records[-1]
    assert gate.as_of == berlin(D1, "12:00") and gate.reason_codes == ("NO_APPROVED_DRAFT",)
    assert gate.evidence[0].value == r.record_id


def test_scenario_times_are_local_and_relative_to_the_day():
    assert resolve_time(D, "D-1 07:45") == berlin(D1, "07:45")
    assert resolve_time(dt.date(2026, 3, 29), "D-1 12:00") == dt.datetime(2026, 3, 28, 11, tzinfo=dt.UTC)
    with pytest.raises(ValueError):
        resolve_time(D, "07:45")


def test_records_carry_versions_and_cite_their_snapshot():
    res = run()
    for r in res.records:
        assert r.versions.bess_commit == S.bess_commit and r.snapshot_hash in res.snapshots
        assert res.snapshots[r.snapshot_hash].content.as_of == r.as_of


# --------------------------------------------------------------------------- fallbacks and holds


def test_forecast_after_the_deadline_is_late():
    res = run({"forecast": [{"at": "D-1 10:45", "run_at": "D-1 10:40"}]})
    r = readiness(res)
    assert [(x.choice, x.reason_codes, x.as_of) for x in r] == [
        ("fallback_naive", ("FORECAST_LATE",), berlin(D1, "10:30"))
    ]
    assert any(t["action"] == "routed" and t["to"] == "pre_gate_exception" for t in res.trace)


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


def test_explanations_cite_evidence():
    r = readiness(run(src=sources(forecaster=LagForecaster(bias=80.0))))[0]
    assert r.explanation and all(c.evidence for c in r.explanation)
    assert r.evidence[3].unit == "EUR/MWh" and r.evidence[3].value > r.evidence[4].value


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


def test_conflicting_duplicate_is_rejected_not_applied():
    extra = [issue_event(D, berlin(D1, "07:45"), run_at=berlin(D1, "07:40"), null_slots=(1,))]
    res = run({"forecast": [{"at": "D-1 07:45", "run_at": "D-1 07:40"}]}, extra=extra)
    assert [t["action"] for t in res.trace].count("conflict_rejected") == 1
    assert len(readiness(res)) == 1


def test_retraction_is_a_state_change():
    res = run({"forecast": [{"at": "D-1 07:45"}, {"at": "D-1 08:00", "version": 2, "retracted": True}]})
    assert ("forecast_job:xgb-2026-03-10:v2", "retracted") in [(t["item"], t["action"]) for t in res.trace]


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
