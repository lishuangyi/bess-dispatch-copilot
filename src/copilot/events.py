"""Event store with available-time visibility, deduplication, revisions and a fixed same-instant order."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from copilot.hashing import sha256_obj
from copilot.schemas import EVENT_PRECEDENCE, Event


class EventConflict(ValueError):
    """The same (source, dedupe_key, version) arrived twice with different content."""


def processing_key(e: Event) -> tuple:
    return (e.available_at, EVENT_PRECEDENCE[e.kind], e.source, e.dedupe_key, e.version)


class EventStore:
    """Holds every event delivered so far, in any arrival order; answers what was visible at an instant."""

    def __init__(self, events: Iterable[Event] = ()):
        self._by_id: dict[str, Event] = {}
        self.duplicates = 0
        for e in events:
            self.add(e)

    def add(self, e: Event) -> bool:
        """Store `e`. Returns False for an exact duplicate; raises EventConflict for a conflicting one."""
        old = self._by_id.get(e.event_id)
        if old is not None:
            if sha256_obj(old) != sha256_obj(e):
                raise EventConflict(f"{e.event_id} delivered twice with different content")
            self.duplicates += 1
            return False
        self._by_id[e.event_id] = e
        return True

    def versions(self, fact_key: tuple[str, str]) -> list[Event]:
        """Every stored version of one fact, retracted or not, oldest version first."""
        return sorted((e for e in self._by_id.values() if e.fact_key == fact_key), key=lambda e: e.version)

    def all(self) -> list[Event]:
        return list(self._by_id.values())

    def __len__(self) -> int:
        return len(self._by_id)

    def visible(self, as_of: dt.datetime, asset_id: str | None = None) -> list[Event]:
        """The latest available version of every fact at `as_of` (retracted facts dropped), in processing order.

        An event is visible iff available_at <= as_of. Its effective time does not matter: a notice about tomorrow
        is known today."""
        if as_of.tzinfo is None:
            raise ValueError("as_of must be timezone-aware")
        latest: dict[tuple[str, str], Event] = {}
        for e in self._by_id.values():
            if e.available_at > as_of:
                continue
            if asset_id is not None and e.asset_id not in (None, asset_id):
                continue
            cur = latest.get(e.fact_key)
            if cur is None or e.version > cur.version:
                latest[e.fact_key] = e
        return sorted((e for e in latest.values() if not e.retracted), key=processing_key)

    def overlapping(
        self, as_of: dt.datetime, start: dt.datetime, end: dt.datetime, asset_id: str | None = None
    ) -> list[Event]:
        """Visible facts whose effective interval [effective_at, effective_until) overlaps [start, end)."""
        return [
            e
            for e in self.visible(as_of, asset_id)
            if e.effective_at < end and (e.effective_until is None or e.effective_until > start)
        ]
