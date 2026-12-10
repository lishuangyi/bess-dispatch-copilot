import datetime as dt

import pytest

from copilot.events import EventConflict, EventStore
from copilot.schemas import Event, MarketResultPayload, Metric, OutageNoticePayload, PolicyForm, Role

T0 = dt.datetime(2026, 3, 9, 10, tzinfo=dt.UTC)
EFF = dt.datetime(2026, 3, 10, 6, tzinfo=dt.UTC)


def notice(key="n1", version=1, at=T0, text="derate", retracted=False, asset="BESS-01"):
    return Event(
        source="notices",
        dedupe_key=key,
        version=version,
        asset_id=asset,
        available_at=at,
        effective_at=EFF,
        retracted=retracted,
        payload=OutageNoticePayload(message_id=key, publisher="p", remarks=text),
    )


def form(at=T0):
    f = PolicyForm(
        form_id="f1",
        version=1,
        asset_id="BESS-01",
        metric=Metric.AVAILABLE_POWER,
        quantity=0.6,
        unit="MW",
        effective_from=EFF,
        effective_until=EFF + dt.timedelta(hours=4),
        submitted_at=at,
        submitted_by=Role.OPERATOR,
    )
    return Event(
        source="forms", dedupe_key="f1", version=1, asset_id="BESS-01", available_at=at, effective_at=EFF, payload=f
    )


def result(at=T0):
    return Event(
        source="fcr",
        dedupe_key="2026-03-10",
        version=1,
        available_at=at,
        effective_at=EFF,
        payload=MarketResultPayload(market="fcr", delivery_day=dt.date(2026, 3, 10)),
    )


def test_visible_from_available_at_inclusive():
    s = EventStore([notice(at=T0)])
    assert s.visible(T0 - dt.timedelta(microseconds=1)) == []
    assert [e.event_id for e in s.visible(T0)] == ["notices:n1:v1"]


def test_future_effective_time_is_still_visible_once_available():
    s = EventStore([notice(at=T0)])
    assert s.visible(T0)[0].effective_at > T0


def test_revision_supersedes_only_after_it_is_available():
    s = EventStore([notice(version=1, at=T0), notice(version=2, at=T0 + dt.timedelta(hours=1), text="revised")])
    assert s.visible(T0 + dt.timedelta(minutes=59))[0].version == 1
    assert s.visible(T0 + dt.timedelta(hours=1))[0].version == 2


def test_out_of_order_arrival_gives_the_same_view():
    v1, v2 = notice(version=1, at=T0), notice(version=2, at=T0 + dt.timedelta(minutes=5))
    a, b = EventStore([v1, v2]), EventStore([v2, v1])
    t = T0 + dt.timedelta(hours=1)
    assert a.visible(t) == b.visible(t)


def test_late_lower_version_does_not_override_a_higher_one():
    s = EventStore([notice(version=2, at=T0), notice(version=1, at=T0 + dt.timedelta(minutes=5))])
    assert s.visible(T0 + dt.timedelta(hours=1))[0].version == 2


def test_exact_duplicate_is_dropped():
    s = EventStore()
    assert s.add(notice()) is True
    assert s.add(notice()) is False
    assert len(s) == 1 and s.duplicates == 1


def test_conflicting_duplicate_raises():
    s = EventStore([notice(text="a")])
    with pytest.raises(EventConflict):
        s.add(notice(text="b"))


def test_retraction_withdraws_the_fact():
    s = EventStore([notice(version=1), notice(version=2, at=T0 + dt.timedelta(minutes=1), retracted=True)])
    assert s.visible(T0) != [] and s.visible(T0 + dt.timedelta(minutes=1)) == []


def test_same_instant_precedence_market_then_notice_then_form():
    s = EventStore([form(), notice(), result()])
    assert [e.kind.value for e in s.visible(T0)] == ["market_result", "outage_notice", "policy_form"]


def test_asset_filter_keeps_site_wide_facts():
    s = EventStore([notice(asset="OTHER"), notice(key="n2"), result()])
    assert {e.dedupe_key for e in s.visible(T0, asset_id="BESS-01")} == {"n2", "2026-03-10"}


def test_naive_as_of_is_rejected():
    with pytest.raises(ValueError):
        EventStore([notice()]).visible(dt.datetime(2026, 3, 9, 12))
