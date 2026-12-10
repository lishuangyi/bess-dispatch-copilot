"""Opt-in checks against the real bess artifacts (set BESS_ARTIFACT_ROOT; skipped in CI)."""

import datetime as dt
import os
from pathlib import Path

import numpy as np
import pytest
from bess.core import calendar as cal
from synthetic import issue_event

from copilot.events import EventStore
from copilot.settings import ARTIFACT_ENV, SiteSettings

pytestmark = pytest.mark.local_data

if not os.environ.get(ARTIFACT_ENV):
    pytest.skip(f"{ARTIFACT_ENV} not set", allow_module_level=True)


@pytest.fixture(scope="module")
def env():
    from copilot.adapters.bess import load_sources, settings_sha256

    s = SiteSettings.load()
    return s, load_sources(s), settings_sha256(s)


def snap(env, day, hhmm):
    from copilot.snapshot import build_snapshot

    s, src, sh = env
    h, m = (int(x) for x in hhmm.split(":"))
    as_of = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(h, m), tzinfo=cal.ZONE)
    return build_snapshot(
        site_id=s.site_id,
        day=day,
        as_of=as_of,
        src=src,
        release=s.release,
        events=EventStore([issue_event(day, as_of)]),  # the forecast job runs and issues at as_of
        bess_commit=s.bess_commit,
        settings_sha256=sh,
    )


@pytest.mark.parametrize(
    "day,steps", [(dt.date(2026, 3, 10), 96), (dt.date(2026, 3, 29), 92), (dt.date(2026, 10, 25), 100)]
)
def test_forecast_is_ready_from_0800_and_equal_to_the_gate_forecast(env, day, steps):
    a, b = snap(env, day, "08:00").content.forecast, snap(env, day, "12:00").content.forecast
    assert a.status == b.status == "ok" and len(a.rows) == steps
    assert np.array_equal([r.forecast_eur_mwh for r in a.rows], [r.forecast_eur_mwh for r in b.rows])


def test_commitments_of_a_replay_day(env):
    c = snap(env, dt.date(2026, 3, 10), "11:10").content
    assert c.fcr_results.status == c.afrr_results.status == "released"
    assert len(c.commitments) == 6
    for b in c.commitments:
        assert 0 <= b.fcr_share <= 1 and b.afrr_pos_mw >= 0 and b.afrr_neg_mw >= 0
        assert b.fcr_share + b.afrr_pos_mw <= 1.0 + 1e-9 and b.fcr_share + b.afrr_neg_mw <= 1.0 + 1e-9


def test_replay_of_a_normal_day_on_real_data(env):
    from copilot.replay import replay_day
    from copilot.scenario import Scenario

    s, src, sh = env
    day = dt.date(2026, 3, 10)
    sc = Scenario.load(Path(__file__).resolve().parents[1] / "evals" / "events" / "normal.yaml")
    res = replay_day(day, s, src, sc.build_events(day, s.release, s.site_id), sh, until="gate")
    assert [c for _, c in res.choices()] == ["use_xgb", "QUEUE", "APPROVE", "FREEZE"]
    frozen = res.plans[res.records[-1].plan_hash]
    assert frozen.forecast_source == "xgb" and len(frozen.slots) == 96
    q = res.snapshots[res.records[0].snapshot_hash].content.quality
    assert q.status == "ok" and len(q.scored_days) == 14
    assert src.training_cutoff(day) == dt.date(2025, 12, 31)


GOLDEN_DAYS = [
    "2026-03-10",
    "2026-03-29",  # 23-hour day
    "2026-10-25",  # 25-hour day, FCR in blocks 4 and 5
    "2026-10-07",  # first day of the 1/3 h FCR band
    "2025-06-15",  # hourly products
    "2025-10-05",  # two optima (identical objective, different schedule)
    "2025-11-26",  # bess kept a stage-one schedule 1.57 EUR below the stage-two optimum
]


@pytest.fixture(scope="module")
def plan_rows(env):
    import polars as pl

    from copilot.settings import artifact_path

    return pl.read_parquet(artifact_path(env[0].artifacts.plan))


@pytest.mark.parametrize("day", GOLDEN_DAYS)
def test_solver_reproduces_bess_and_the_validator_agrees(env, plan_rows, day):
    from copilot.golden import golden_day

    s, src, sh = env
    g = golden_day(s, src, plan_rows, dt.date.fromisoformat(day), sh)
    assert g.agrees, g
    if day not in ("2025-10-05", "2025-11-26"):
        assert g.same_schedule, g


@pytest.mark.parametrize(
    "scenario,expected",
    [
        ("derate_evening", ["use_xgb", "QUEUE", "APPROVE", "REPLAN", "SUPERSEDE", "QUEUE", "APPROVE", "FREEZE"]),
        ("derate_commitment", ["use_xgb", "QUEUE", "APPROVE", "HOLD", "WITHDRAW", "NO_BID"]),
        ("derate_minor", ["use_xgb", "QUEUE", "APPROVE", "KEEP", "SUPERSEDE", "QUEUE", "APPROVE", "FREEZE"]),
    ],
)
def test_pre_gate_exception_on_a_real_day(env, scenario, expected):
    from copilot.replay import replay_day
    from copilot.scenario import Scenario

    s, src, sh = env
    day = dt.date(2026, 3, 10)
    sc = Scenario.load(Path(__file__).resolve().parents[1] / "evals" / "events" / f"{scenario}.yaml")
    res = replay_day(day, s, src, sc.build_events(day, s.release, s.site_id), sh, until="gate")
    assert [c for _, c in res.choices()] == expected


@pytest.mark.parametrize(
    "day", [dt.date(2026, 1, 2), dt.date(2026, 3, 10), dt.date(2026, 3, 29), dt.date(2026, 10, 25)]
)
def test_reconciliation_ledger_matches_bess_own_settlement(env, day):
    """The independent ledger, on a normal day run through settlement, against bess's daily settlement of its plan:
    FCR pay always; DA cash when the frozen plan is bess's (the XGB forecast was used)."""
    import polars as pl

    from copilot.replay import replay_day
    from copilot.scenario import Scenario
    from copilot.settings import artifact_path

    s, src, sh = env
    sc = Scenario.load(Path("evals/events/normal.yaml"))
    res = replay_day(
        day, s, src, sc.build_events(day, s.release, s.site_id), sh, world_specs=(sc.da_result, sc.settlement)
    )
    recs = [r for r in res.records if r.node.value == "reconciliation"]
    assert [r.choice for r in recs] == ["CONSISTENT", "CONSISTENT"]
    ev = {e.path: e.value for e in recs[-1].evidence}
    bess = pl.read_parquet(artifact_path(s.artifacts.plan_daily)).filter(pl.col("day") == day).row(0, named=True)
    assert ev["ledger.ledger_fcr_eur"] == pytest.approx(bess["fcr_eur"], abs=1e-6)
    gate = next(r for r in res.records if r.choice == "FREEZE")
    if res.plans[gate.plan_hash].forecast_source == "xgb":
        assert ev["ledger.ledger_da_cash_eur"] == pytest.approx(bess["da_eur"], abs=1e-4)


def test_every_dev_case_premise_holds_on_bess_data(env):
    from copilot.cases import check_premises, load_cases

    s, src, _ = env
    assert {c.id: check_premises(c, s, src) for c in load_cases("dev")} == {f"dev{k:02d}": [] for k in range(1, 13)}
