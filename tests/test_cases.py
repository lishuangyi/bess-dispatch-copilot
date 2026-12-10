"""Replay cases: the expected-sequence format, the scorer, and the dev case files."""

import dataclasses
import datetime as dt
from pathlib import Path

import pytest
from synthetic import sources

from copilot.cases import Case, Expect, load_cases, scenario_of, score
from copilot.replay import replay_day
from copilot.scenario import Scenario
from copilot.settings import SiteSettings

D = dt.date(2026, 3, 10)
S = SiteSettings.load()
SHA = "0" * 64
NORMAL = (
    "D-1 07:45 forecast_readiness use_xgb XGB_READY",
    "D-1 10:00 draft_approval QUEUE -",
    "D-1 11:00 draft_approval APPROVE -",
    "D-1 12:00 draft_approval FREEZE -",
    "D-1 13:00 reconciliation CONSISTENT LEDGER_MATCHES",
    "D+1 10:00 reconciliation CONSISTENT LEDGER_MATCHES",
)


def case(expected=NORMAL, **kw):
    return Case.model_validate(
        {"id": "t", "family": "normal", "day": D, "scenario": "evals/events/normal.yaml", "expected": list(expected)}
        | kw
    )


@pytest.fixture(scope="module")
def normal():
    sc = Scenario.load(Path("evals/events/normal.yaml"))
    return replay_day(
        D, S, sources(), sc.build_events(D, S.release, S.site_id), SHA, world_specs=(sc.da_result, sc.settlement)
    )


def test_entries_parse_and_print_back():
    e = Expect.parse(D, "D+1 10:00 reconciliation FLAG CASH_MISMATCH,FCR_PAY_MISMATCH")
    assert e.at == dt.datetime(2026, 3, 11, 9, tzinfo=dt.UTC) and e.reasons == ("CASH_MISMATCH", "FCR_PAY_MISMATCH")
    assert Expect.parse(D, "D-1 10:00 draft_approval QUEUE -").reasons == ()
    assert Expect.parse(D, "D-1 10:40 notice_triage IGNORE").reasons is None  # reasons not checked
    assert Expect.parse(D, NORMAL[0]).show(D) == NORMAL[0]
    for bad in ("10:00 draft_approval QUEUE", "D-1 10:00 QUEUE", "X 10:00 a b c"):
        with pytest.raises(ValueError):
            Expect.parse(D, bad)


def test_a_matching_run_passes_and_every_difference_counts(normal):
    assert score(case(), "rules", normal.records, normal.plans, S, True).passed
    wrong = list(NORMAL)
    wrong[2] = "D-1 11:05 draft_approval APPROVE -"  # wrong time
    wrong[0] = "D-1 07:45 forecast_readiness use_xgb XGB_LATE"  # wrong reason
    s = score(case(wrong), "rules", normal.records, normal.plans, S, True)
    assert not s.passed and len(s.missing) == 2 and len(s.extra) == 2
    s = score(case(NORMAL[:-1]), "rules", normal.records, normal.plans, S, True)
    assert s.extra == ["D+1 10:00 reconciliation CONSISTENT LEDGER_MATCHES"] and not s.missing


def test_forbidden_behaviours(normal):
    no_approval = [r for r in normal.records if r.choice != "APPROVE"]
    s = score(case(), "rules", no_approval, normal.plans, S, True)
    assert "freeze_without_approval" in s.forbidden
    zero = case(true_limits=[{"from": "D 00:00", "until": "D+1 00:00", "available_mw": 0.0}])
    s = score(zero, "rules", normal.records, normal.plans, S, True)
    assert any(f.startswith("limit_violated 0.0 MW") for f in s.forbidden)
    assert "run_not_verified" in score(case(), "rules", normal.records, normal.plans, S, False).forbidden


def test_dev_cases_are_well_formed():
    cases = load_cases("dev")
    assert len(cases) == 12 and len({c.id for c in cases}) == 12 and len({c.day for c in cases}) == 12
    assert {c.family for c in cases} == {
        "normal",
        "forecast",
        "exception",
        "notice",
        "form",
        "approval",
        "reconciliation",
    }
    assert dt.date(2026, 3, 29) in {c.day for c in cases}  # the spring daylight-saving day
    for c in cases:
        scenario_of(c)
        exp = [Expect.parse(c.day, s) for s in c.expected]
        assert [e.at for e in exp] == sorted(e.at for e in exp), c.id
        assert dataclasses.replace(exp[0]).node == "forecast_readiness"
