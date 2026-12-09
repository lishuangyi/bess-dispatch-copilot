import datetime as dt

import polars as pl
import pytest
from bess.input.prices import MarketData
from synthetic import RELEASE, berlin, market, plan_frame, sources

from copilot.events import EventStore
from copilot.hashing import canonical_json
from copilot.schemas import Event, OutageNoticePayload
from copilot.snapshot import LookAheadError, SnapshotContent, Stage, build_snapshot, info_at

D = dt.date(2026, 3, 10)
D1 = D - dt.timedelta(days=1)
COMMIT = "8bcfb47c9898f1cfa44a143c84e927603e89ed4d"
SETTINGS = "0" * 64


def snap(as_of, src=None, events=None, day=D):
    return build_snapshot(
        site_id="BESS-01",
        day=day,
        as_of=as_of,
        src=src or sources(days=(day,)),
        release=RELEASE,
        events=events or EventStore(),
        bess_commit=COMMIT,
        settings_sha256=SETTINGS,
    )


# --------------------------------------------------------------------------- release boundaries


@pytest.mark.parametrize(
    "hhmm,stage",
    [
        ("07:59", Stage.PRE_FCR_GATE),
        ("08:00", Stage.PRE_AFRR_GATE),
        ("09:00", Stage.PRE_DA_GATE),
        ("12:00", Stage.PRE_DA_GATE),
    ],
)
def test_stage_follows_gates(hhmm, stage):
    assert snap(berlin(D1, hhmm)).content.stage == stage


def test_after_da_gate_is_rejected():
    with pytest.raises(ValueError, match="after the DA gate"):
        snap(berlin(D1, "12:00") + dt.timedelta(seconds=1))


def test_naive_as_of_is_rejected():
    with pytest.raises(ValueError, match="timezone-aware"):
        snap(dt.datetime(2026, 3, 9, 11, 10))


def test_fcr_results_and_share_appear_exactly_at_release():
    before = snap(berlin(D1, "08:30") - dt.timedelta(microseconds=1)).content
    at = snap(berlin(D1, "08:30")).content
    assert before.fcr_results.status == "pending" and before.fcr_results.fcr == ()
    assert all(c.fcr_share is None for c in before.commitments)
    assert at.fcr_results.status == "released" and len(at.fcr_results.fcr) == 6
    assert [c.fcr_share for c in at.commitments] == [0.8, 0.0, 0.0, 0.0, 0.0, 0.8]
    assert all(c.afrr_pos_mw is None for c in at.commitments)  # aFRR not yet released


def test_afrr_results_and_accepted_mw_appear_exactly_at_release():
    before = snap(berlin(D1, "10:00") - dt.timedelta(microseconds=1)).content
    at = snap(berlin(D1, "10:00")).content
    assert before.afrr_results.status == "pending"
    assert all(c.afrr_pos_mw is None and c.afrr_neg_mw is None for c in before.commitments)
    assert at.afrr_results.status == "released" and len(at.afrr_results.afrr) == 12
    assert [c.afrr_pos_mw for c in at.commitments] == [0.0, 0.0, 0.0, 0.2, 0.0, 0.0]
    assert [c.afrr_neg_mw for c in at.commitments] == [0.0, 0.0, 0.1, 0.0, 0.0, 0.0]


def test_missing_reserve_results_are_reported_not_filled():
    src = sources(days=(D,))
    src = type(src)(**{**src.__dict__, "fcr": src.fcr.filter(pl.col("block") != 3)})
    c = snap(berlin(D1, "11:00"), src=src).content
    assert c.fcr_results.status == "missing" and c.fcr_results.fcr == ()


# --------------------------------------------------------------------------- DA price information


def test_publication_boundary_of_the_lag_day():
    """D-1's prices are published at D-2 13:00: one microsecond earlier the lag day is unknown."""
    d2 = D - dt.timedelta(days=2)
    early = snap(berlin(d2, "13:00") - dt.timedelta(microseconds=1)).content.forecast
    on_time = snap(berlin(d2, "13:00")).content.forecast
    assert early.status == "unavailable" and early.last_published_day == d2
    assert on_time.status == "ok" and on_time.last_published_day == D1


def test_target_day_and_later_prices_never_change_a_pre_gate_snapshot():
    base = market()
    changed = market(override={D: 9999.0, D + dt.timedelta(days=1): -500.0})
    for hhmm in ("08:00", "11:10", "12:00"):
        a = snap(berlin(D1, hhmm), src=sources(market_data=base))
        b = snap(berlin(D1, hhmm), src=sources(market_data=changed))
        assert a.sha256 == b.sha256
        assert a.manifest == b.manifest


def test_visible_price_change_changes_the_snapshot():
    a = snap(berlin(D1, "11:10"), src=sources(market_data=market()))
    b = snap(berlin(D1, "11:10"), src=sources(market_data=market(override={D1: 1.0})))
    assert a.sha256 != b.sha256
    assert a.manifest.inputs[0].sha256 != b.manifest.inputs[0].sha256


def test_forecast_is_the_same_at_1110_and_at_the_gate():
    """bess publishes D's prices at D-1 13:00, so nothing new arrives between 11:10 and 12:00."""
    a = snap(berlin(D1, "11:10")).content.forecast
    b = snap(berlin(D1, "12:00")).content.forecast
    assert a.rows == b.rows and a.info_cutoff_utc == b.info_cutoff_utc


def test_forecaster_never_sees_target_day_prices():
    from synthetic import LagForecaster

    fc = LagForecaster()
    snap(berlin(D1, "12:00"), src=sources(forecaster=fc))
    ((day, latest),) = fc.calls
    assert day == D and latest < dt.datetime(2026, 3, 9, 23, 0, tzinfo=dt.UTC)


def test_missing_lag_day_makes_the_forecast_unavailable():
    h, q = market().hour, market().quarterhour
    holes = MarketData(
        h.truncated_before(dt.datetime(2026, 3, 8, 23, tzinfo=dt.UTC)),
        q.truncated_before(dt.datetime(2026, 3, 8, 23, tzinfo=dt.UTC)),
    )
    fc = snap(berlin(D1, "11:00"), src=sources(market_data=holes)).content.forecast
    assert fc.status == "unavailable" and "incomplete" in fc.reason and fc.rows == ()


class LeakyMarket(MarketData):
    def known_at(self, t, publication_hhmm="13:00"):
        return MarketData(self.hour, self.quarterhour, as_of_utc=t)  # ignores the cut


def test_an_information_set_that_ignores_the_cut_is_refused():
    m = market()
    with pytest.raises(LookAheadError):
        info_at(LeakyMarket(m.hour, m.quarterhour), berlin(D1, "11:00"), "13:00")


@pytest.mark.parametrize("day,steps", [(dt.date(2026, 3, 29), 92), (dt.date(2026, 10, 25), 100), (D, 96)])
def test_dst_days_have_the_right_grid_and_six_blocks(day, steps):
    c = snap(berlin(day - dt.timedelta(days=1), "11:00"), src=sources(days=(day,)), day=day).content
    assert len(c.forecast.rows) == steps
    assert len({r.delivery_start_utc for r in c.forecast.rows}) == steps
    assert [b.block for b in c.commitments] == list(range(6))


# --------------------------------------------------------------------------- whitelist and plan checks


def test_stage_two_and_settlement_columns_never_enter_the_snapshot():
    text = canonical_json(snap(berlin(D1, "12:00"), src=sources(plan=plan_frame((D,), leaky=True))))
    for forbidden in ("p_plan_mw", "e_plan", "fcr_eur_q", "realised", "999.0"):
        assert forbidden not in text


def test_snapshot_types_reject_extra_fields():
    c = snap(berlin(D1, "11:00")).content.model_dump()
    with pytest.raises(ValueError):
        SnapshotContent.model_validate({**c, "realised_eur_mwh": [1.0]})


def test_commitment_that_changes_inside_a_block_is_refused():
    plan = plan_frame((D,)).with_columns(
        pl.when(pl.col("q") == 1).then(0.3).otherwise(pl.col("fcr_share")).alias("fcr_share")
    )
    with pytest.raises(ValueError, match="inside a block"):
        snap(berlin(D1, "09:00"), src=sources(plan=plan))


# --------------------------------------------------------------------------- events and determinism


def notice(key, version, avail, text="BESS-01 derate to 0.6 MW", eff=None):
    eff = eff or dt.datetime(2026, 3, 10, 6, tzinfo=dt.UTC)
    return Event(
        source="synthetic_notices",
        dedupe_key=key,
        version=version,
        asset_id="BESS-01",
        available_at=avail,
        effective_at=eff,
        effective_until=eff + dt.timedelta(hours=4),
        payload=OutageNoticePayload(text=text, available_mw=0.6),
    )


def test_events_enter_the_snapshot_when_available():
    ev = [notice("n1", 1, berlin(D1, "11:10")), notice("n1", 2, berlin(D1, "11:40"), text="revised 0.5 MW")]
    store = EventStore(ev)
    assert snap(berlin(D1, "11:09"), events=store).manifest.events == ()
    assert snap(berlin(D1, "11:10"), events=store).manifest.events == ("synthetic_notices:n1:v1",)
    assert snap(berlin(D1, "12:00"), events=store).manifest.events == ("synthetic_notices:n1:v2",)


def test_events_for_other_days_are_not_in_the_snapshot():
    other = notice("n9", 1, berlin(D1, "09:00"), eff=dt.datetime(2026, 3, 12, 6, tzinfo=dt.UTC))
    assert snap(berlin(D1, "12:00"), events=EventStore([other])).manifest.events == ()


def test_snapshot_is_deterministic_and_independent_of_arrival_order():
    ev = [
        notice("n1", 1, berlin(D1, "10:00")),
        notice("n2", 1, berlin(D1, "10:00")),
        notice("n1", 2, berlin(D1, "11:00")),
    ]
    a = snap(berlin(D1, "11:30"), events=EventStore(ev))
    b = snap(berlin(D1, "11:30"), events=EventStore(reversed(ev)))
    assert a.sha256 == b.sha256 == snap(berlin(D1, "11:30"), events=EventStore(ev)).sha256
