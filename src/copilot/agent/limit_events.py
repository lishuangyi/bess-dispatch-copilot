"""Power limits on the gate clock: which limits are known at an instant (docs/text_events_experiment.md, stage 1).

A limit is an asset-status event of the site with `available_mw`. The snapshot at an instant holds the latest known
version of every such fact that concerns the delivery day, without the retracted ones. Its identifier is a hash of
these facts: offers and approvals carry it, and are stale once the current identifier differs.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from copilot.events import EventStore
from copilot.hashing import sha256_obj
from copilot.schemas import AssetStatusPayload, Event
from copilot.settings import SiteSettings, load_yaml
from copilot.snapshot import VisibleEvent

ZONE = ZoneInfo("Europe/Berlin")


def local(day: dt.date, clock: str, offset: int = 0) -> dt.datetime:
    """The UTC instant of a wall-clock time ("24:00" allowed) on `day` + offset days."""
    h, m, *s = (int(x) for x in clock.split(":"))
    d = day + dt.timedelta(days=offset + h // 24)
    return dt.datetime(d.year, d.month, d.day, h % 24, m, *s, tzinfo=ZONE).astimezone(dt.UTC)


@dataclass(frozen=True)
class LimitSnapshot:
    facts: tuple[Event, ...] = ()

    @property
    def id(self) -> str:
        return sha256_obj(self.facts)

    @property
    def visible(self) -> tuple[VisibleEvent, ...]:
        """The facts as the validator reads them; it derives the caps with its own code."""
        return tuple(VisibleEvent(event_id=e.event_id, event=e) for e in self.facts)

    def windows(self) -> list[dict]:
        """The facts as the plant reads them."""
        return [
            {
                "start_ms": round(e.effective_at.timestamp() * 1000),
                "end_ms": round(e.effective_until.timestamp() * 1000),
                "available_mw": e.payload.available_mw,
            }
            for e in self.facts
        ]


NO_LIMITS = LimitSnapshot()


class LimitFeed:
    """Every limit event of a run. It answers what is known at an instant, never what will be known later."""

    def __init__(self, events=(), site_id: str | None = None):
        self.site_id = site_id or SiteSettings.load().site_id
        self.store = EventStore(events)
        for e in self.store.all():
            p = e.payload
            if not isinstance(p, AssetStatusPayload):
                raise ValueError(f"{e.event_id}: only asset-status events are limits here, not {e.kind}")
            if p.available_mw is None or p.e_min_mwh is not None or p.e_max_mwh is not None:
                raise ValueError(f"{e.event_id}: stage 1 handles available_mw limits only")

    def concerns(self, day: dt.date) -> bool:
        """Whether any version of any limit of the site touches the delivery day (decides the code path only)."""
        a, b = local(day, "00:00"), local(day, "24:00")
        return any(
            e.asset_id == self.site_id and e.effective_at < b and e.effective_until > a for e in self.store.all()
        )

    def at(self, day: dt.date, t: dt.datetime) -> LimitSnapshot:
        """The limit snapshot of a delivery day at the instant t: events with available_at <= t."""
        facts = self.store.overlapping(t, local(day, "00:00"), local(day, "24:00"))
        return LimitSnapshot(tuple(sorted((e for e in facts if e.asset_id == self.site_id), key=lambda e: e.event_id)))

    def arrivals(self, after: dt.datetime, before: dt.datetime) -> list[dt.datetime]:
        """The instants in (after, before) at which an event becomes known."""
        return sorted({e.available_at for e in self.store.all() if after < e.available_at < before})


def load_events(path: Path) -> list[Event]:
    """A YAML or JSON list of events."""
    return [Event.model_validate(x) for x in load_yaml(path) or []]
