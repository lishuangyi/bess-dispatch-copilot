"""Phase 3D: the ledger of holds, floor/2 (docs/confirm_release_experiment.md, the correction and the addition).

A hold is the restriction from one version of one message. Code sets it, and by itself it only gets tighter; it becomes
looser or ends only when a person who may set limits confirms it. The ledger is a log that is only added to. What holds
at an instant is computed from the entries up to that instant, so that nothing known later can matter.

A profile is the available power in every quarter-hour of the delivery day. Limits are (MW, start, stop).
What the readers find in a text is input here: no text is read and no model is called.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from functools import cached_property
from itertools import groupby

from copilot.agent.limit_events import LimitFeed, LimitSnapshot, local
from copilot.hashing import sha256_obj
from copilot.schemas import AssetStatusPayload, Event
from copilot.settings import SiteSettings

VERSION = "floor/2"  # rule 3 narrowed on 2026-12-26
RATED_MW = 1.0
QUARTER = dt.timedelta(minutes=15)
# (the ledger closes, the gate) on D-1: in between an entry can only tighten what is offered
CLOSINGS = (("07:58", "08:00"), ("08:58", "09:00"))  # FCR, aFRR
REPLY_BY, DA_GATE = "08:50", "12:00"
EPS = 1e-9

Limit = tuple[float, dt.datetime, dt.datetime]
Profile = tuple[float, ...]


def tightest(*profiles: Profile) -> Profile:
    return tuple(min(x) for x in zip(*profiles, strict=True))


def looser(a: Profile, b: Profile) -> bool:
    """Whether a allows more than b in at least one quarter-hour."""
    return any(x > y + EPS for x, y in zip(a, b, strict=True))


# ---------------------------------------------------------------------- what arrives
@dataclass(frozen=True)
class Reading:
    """What one reader finds in a message."""

    ours: bool = True  # False: the message does not concern the site
    limits: tuple[Limit, ...] = ()  # of this message itself
    withdraws: tuple[str, ...] = ()  # the message only ends these earlier ones (their refs)
    earlier: tuple[tuple[str, tuple[Limit, ...]], ...] = ()  # what is left of earlier messages: evidence, never applied
    changes: bool = False  # the message is read as only changing or ending an earlier one


@dataclass(frozen=True)
class Message:
    """One version of one message, the values of its form, and what the two readers find and when they finish."""

    thread: str
    version: int
    at: dt.datetime
    mw: float | None = None
    start: dt.datetime | None = None
    stop: dt.datetime | None = None
    text: str = ""
    unaccounted: bool = False  # rule 2: a value in the text that is neither in the form nor in a limit already held
    model: Reading = Reading()
    model_at: dt.datetime | None = None  # None: never finished
    words: Reading = Reading()
    words_at: dt.datetime | None = None

    @cached_property
    def ref(self) -> str:
        """The content, not the delivery: a second delivery has the same ref, the same version with another content
        has another one."""
        return f"{self.thread}.v{self.version}.{sha256_obj([self.mw, self.start, self.stop, self.text])[:8]}"

    @property
    def blank(self) -> bool:
        return self.mw is None and self.start is None and self.stop is None

    @property
    def read_at(self) -> dt.datetime | None:
        return None if self.model_at is None or self.words_at is None else max(self.at, self.model_at, self.words_at)


@dataclass(frozen=True)
class Reply:
    """The publisher's answer about one message."""

    ref: str
    at: dt.datetime
    read_at: dt.datetime | None = None
    status: str = "usable"  # usable | unreadable | contradicts
    limits: tuple[tuple[str, tuple[Limit, ...]], ...] = ()  # per message: what is left of it, as the model reads it
    tighter: tuple[Limit, ...] = ()  # tighter limits that either reader finds
    text: str = ""

    @property
    def thread(self) -> str:
        return self.ref.rsplit(".v", 1)[0]


@dataclass(frozen=True)
class Confirmation:
    """The limits that hold from now on for named holds: confirming, correcting and entering are the same act."""

    at: dt.datetime
    by: str  # person | simulated | model | code
    role: str
    limits: tuple[tuple[str, tuple[Limit, ...]], ...]
    basis: str  # Ledger.basis at the moment the card was shown


# ---------------------------------------------------------------------- what holds
@dataclass
class Hold:
    own: Profile
    since: dt.datetime
    confirmed: Profile | None = None
    valid: bool = False  # whether the confirmation still permits more than `own`
    history: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def profile(self) -> Profile:
        if self.confirmed is None:
            return self.own
        return self.confirmed if self.valid else tightest(self.own, self.confirmed)


@dataclass
class State:
    holds: dict[str, Hold] = field(default_factory=dict)
    unread: dict[str, dt.datetime] = field(default_factory=dict)
    verdicts: list[tuple[Confirmation, str | None]] = field(default_factory=list)  # None: accepted


@dataclass(frozen=True)
class Proposal:
    thread: str
    limits: tuple[tuple[str, tuple[Limit, ...]], ...]  # per hold that becomes looser
    after: Profile  # the floor if it is confirmed
    basis: str


class Ledger:
    """The holds of one delivery day."""

    def __init__(self, day: dt.date, roles: tuple[str, ...] | None = None, simulated: bool = False):
        self.day, self.simulated = day, simulated
        self.roles = tuple(SiteSettings.load().forms.limit_roles if roles is None else roles)
        self.start, self.end = local(day, "00:00"), local(day, "24:00")
        self.free: Profile = (RATED_MW,) * ((self.end - self.start) // QUARTER)
        self.zero: Profile = (0.0,) * len(self.free)
        self.messages: list[Message] = []
        self.replies: list[Reply] = []
        self.confirmations: list[Confirmation] = []

    def add(self, *entries: Message | Reply | Confirmation) -> None:
        for e in entries:
            if e.at.tzinfo is None:
                raise ValueError("entries need a time zone")
            if isinstance(e, Message):  # a reader's impossible limit is an error of the program, not a restriction
                for r in (e.model, e.words):
                    self.caps(r.limits)
            elif isinstance(e, Reply):
                if e.ref not in {m.ref for m in self.messages}:
                    raise ValueError(f"a reply to an unknown message: {e.ref}")
                self.caps(e.tighter)
            kind = {Message: self.messages, Reply: self.replies, Confirmation: self.confirmations}[type(e)]
            kind.append(e)

    # ------------------------------------------------------------------ profiles
    def caps(self, limits: tuple[Limit, ...]) -> Profile:
        """The tightest limit per quarter-hour; a limit that touches a quarter-hour holds for all of it."""
        out = list(self.free)
        for mw, a, b in limits:
            if not (0.0 <= mw < float("inf")) or b <= a:
                raise ValueError(f"not a limit: {mw} MW, {a} to {b}")
            first, last = (a - self.start) // QUARTER, -((self.start - b) // QUARTER)
            for i in range(max(0, first), min(len(out), last)):
                out[i] = min(out[i], mw)
        return tuple(out)

    def _own(self, m: Message) -> Profile:
        """The hold that a message sets when both readers have finished (C1, order for a new message)."""
        if not m.model.ours and not m.words.ours:
            return self.free
        if m.unaccounted:  # rule 2, also for a withdrawal
            return self.zero
        if m.blank and m.model.withdraws and set(m.model.withdraws) == set(m.words.withdraws):
            return self.free  # the end of the earlier hold is a proposal
        if m.blank and (m.model.changes or m.words.changes):  # rule 3, second version: values are left to rule 2
            return tightest(self.caps(m.model.limits), self.caps(m.words.limits))
        if m.blank:  # rule 3
            return self.zero
        a, b = m.start or self.start, m.stop or self.end
        if b <= a:  # a form that does not fit together
            return self.zero
        form = self.caps(((m.mw if m.mw is not None and 0.0 <= m.mw < float("inf") else 0.0, a, b),))
        return tightest(form, self.caps(m.model.limits), self.caps(m.words.limits))

    # ------------------------------------------------------------------ the log up to an instant
    def _entries(self, t: dt.datetime) -> list[tuple[dt.datetime, int, str, object]]:
        """(time, order at the same instant, kind, entry): what tightens or voids comes before a confirmation."""
        out, same = [], {}
        for m in self.messages:
            same.setdefault(m.ref, []).append(m)
        for deliveries in same.values():  # a second delivery or a repeated reading starts nothing anew
            read = [m for m in deliveries if m.read_at is not None]
            # the first finished reading counts; of two at the same instant the tighter one
            first = (read or deliveries)[0]
            if len(read) > 1:
                first = min(read, key=lambda m: (m.read_at, self._own(m), sha256_obj(repr(m))))
            out.append((min(m.at for m in deliveries), 0, "message", first))
            if read:
                out.append((first.read_at, 1, "read", first))
        for r in self.replies:
            out.append((r.at, 0, "reply", r))
            if r.read_at is not None:
                out.append((max(r.at, r.read_at), 2, "reply_read", r))
        out += [(c.at, 3, "confirmation", c) for c in self.confirmations]
        return sorted((e for e in out if e[0] <= t), key=lambda e: e[:2])  # stable: confirmations keep their order

    def _fold(self, t: dt.datetime, closed: dt.datetime | None = None, verdicts: list | None = None) -> State:
        """What holds at t. With `closed`, entries from then on only tighten; `verdicts`: those of the open ledger."""
        s, found = State(), {}  # found: tighter limits of a reply to a message that is still being read
        for at, _, kind, e in self._entries(t):
            late = closed is not None and at >= closed
            if kind in ("message", "reply"):
                if kind == "message":
                    s.unread[e.ref] = at
                for ref, h in s.holds.items():  # every permission of the thread is void
                    if ref.rsplit(".v", 1)[0] == e.thread and h.valid:
                        h.valid, h.since = False, at
                        h.history.append((at.isoformat(), "void", kind))
            elif kind == "read" and not late:
                del s.unread[e.ref]
                s.holds[e.ref] = Hold(tightest(self._own(e), found.get(e.ref, self.free)), at)
            elif kind == "reply_read":
                tight = self.caps(e.tighter)
                h = s.holds.get(e.ref)
                if h is None:
                    found[e.ref] = tightest(tight, found.get(e.ref, self.free))
                elif looser(h.profile, tight):
                    h.own, h.since = tightest(h.own, tight), at
                    h.confirmed = None if h.confirmed is None else tightest(h.confirmed, tight)
                    h.history.append((at.isoformat(), "tightened", "reply"))
            elif kind == "confirmation":
                why = self._refuse(e, s) if verdicts is None else verdicts[len(s.verdicts)][1]
                s.verdicts.append((e, why))
                for ref, limits in () if why else e.limits:
                    if ref not in s.holds:  # read after the closing: still 0 MW for this gate
                        continue
                    h, new = s.holds[ref], self.caps(limits)
                    h.confirmed, h.valid = (tightest(h.profile, new), h.valid) if late else (new, True)
                    h.since = at
                    h.history.append((at.isoformat(), "confirmed", f"{e.by}:{e.role}"))
        return s

    def _refuse(self, c: Confirmation, s: State) -> str | None:
        if c.by not in ("person", "simulated"):
            return "NOT_A_PERSON"
        if c.by == "simulated" and not self.simulated:
            return "SIMULATED"
        if c.role not in self.roles:
            return "ROLE_NOT_ALLOWED"
        if c.at >= local(self.day, DA_GATE, -1):
            return "TOO_LATE"
        refs = [r for r, _ in c.limits]
        if any(r in s.unread for r in refs):
            return "UNREAD"
        if not refs or len(set(refs)) != len(refs) or any(r not in s.holds for r in refs):
            return "UNKNOWN_HOLD"
        try:
            now = self._basis(s, c.at, c.limits)
        except ValueError:
            return "INVALID_LIMITS"
        return None if c.basis == now else "STALE"

    # ------------------------------------------------------------------ questions to the ledger
    def closed_at(self, t: dt.datetime) -> dt.datetime | None:
        """The closing that applies at t, if t lies between a closing and its gate."""
        for a, b in CLOSINGS:
            if local(self.day, a, -1) <= t < local(self.day, b, -1):
                return local(self.day, a, -1)
        return None

    def state(self, t: dt.datetime) -> State:
        """What counts for the gate that comes next."""
        s, closed = self._fold(t), self.closed_at(t)
        return s if closed is None else self._fold(t, closed, s.verdicts)

    def _floor(self, s: State) -> Profile:
        return self.zero if s.unread else tightest(self.free, *(h.profile for h in s.holds.values()))

    def floor(self, t: dt.datetime) -> Profile:
        return self._floor(self.state(t))

    def _basis(self, s: State, t: dt.datetime, limits) -> str:
        """What a confirmation is bound to: the threads with their replies, the holds named, the floor, the limits."""
        threads = {r.rsplit(".v", 1)[0] for r, _ in limits}
        return sha256_obj(
            {
                "messages": sorted({m.ref for m in self.messages if m.thread in threads and m.at <= t}),
                "replies": sorted(
                    sha256_obj([r.ref, r.at, r.text]) for r in self.replies if r.thread in threads and r.at <= t
                ),
                "holds": {r: s.holds[r].profile for r, _ in sorted(limits) if r in s.holds},
                "floor": self._floor(s),
                "limits": {r: self.caps(x) for r, x in sorted(limits)},
            }
        )

    def basis(self, t: dt.datetime, limits) -> str:
        """The hash that a card shown at t carries."""
        return self._basis(self._fold(t), t, tuple(limits))

    def proposals(self, t: dt.datetime) -> list[Proposal]:
        """What the model's readings would release, one proposal per thread. Nothing here changes a hold."""
        s, by = self._fold(t), local(self.day, REPLY_BY, -1)
        msgs = {e.ref: e for _, _, kind, e in self._entries(t) if kind == "message"}
        out = []
        for thread in dict.fromkeys(m.thread for m in msgs.values()):
            mine = [m for m in msgs.values() if m.thread == thread]
            if any(m.ref in s.unread for m in mine):
                continue
            wants = {}
            for m in mine:
                wants[m.ref] = m.model.limits if m.model.ours else ()
                wants |= {r: () for r in m.model.withdraws} | dict(m.model.earlier)
            replies = [r for r in self.replies if r.thread == thread and r.at <= min(t, by)]
            if replies:
                last = max(replies, key=lambda r: r.at)
                if last.status != "usable" or last.read_at is None or last.read_at > t:
                    continue  # no proposal: the card shows the text
                wants |= dict(last.limits)
            elif t < by:
                continue  # the publisher may still answer
            limits = tuple(
                (r, x) for r, x in wants.items() if r in s.holds and looser(self.caps(x), s.holds[r].profile)
            )
            if limits:
                new = dict(limits)
                after = (self.caps(new[r]) if r in new else h.profile for r, h in s.holds.items())
                floor = self.zero if s.unread else tightest(self.free, *after)
                out.append(Proposal(thread, limits, floor, self._basis(s, t, limits)))
        return out

    def times(self) -> list[dt.datetime]:
        """Every instant at which something may change."""
        out = {x for m in self.messages for x in (m.at, m.read_at) if x}
        out |= {x for r in self.replies for x in (r.at, r.read_at and max(r.at, r.read_at)) if x}
        return sorted(out | {c.at for c in self.confirmations})

    def facts(self, t: dt.datetime, site_id: str) -> tuple[Event, ...]:
        """Every hold as limits of its own, as plant and validator read them; an unread message is 0 MW all day."""
        s, out = self.state(t), []
        rows = [(r, self.zero, at, "unread") for r, at in s.unread.items()]
        rows += [(r, h.profile, h.since, "hold") for r, h in s.holds.items()]
        for ref, caps, since, why in rows:
            i = 0
            for mw, run in groupby(caps):
                n = len(list(run))
                if mw < RATED_MW:
                    out.append(
                        Event(
                            source="holds",
                            dedupe_key=f"{ref}.{i}",
                            version=1,
                            asset_id=site_id,
                            available_at=since,
                            effective_at=self.start + i * QUARTER,
                            effective_until=self.start + (i + n) * QUARTER,
                            payload=AssetStatusPayload(available_mw=mw, reason=why),
                        )
                    )
                i += n
        return tuple(out)

    def report(self, t: dt.datetime) -> dict:
        """The ledger at t for the trace."""
        s = self.state(t)
        return {
            "version": VERSION,
            "simulated_confirmations": self.simulated,
            "floor": segments(self._floor(s)),
            "unread": sorted(s.unread),
            "holds": {r: {"caps": segments(h.profile), "history": h.history} for r, h in s.holds.items()},
            "confirmations": [
                {"at": c.at.isoformat(), "by": c.by, "role": c.role, "refused": w} for c, w in s.verdicts
            ],
        }


def segments(p: Profile) -> list[list]:
    """[MW, first quarter-hour, last quarter-hour + 1] wherever less than the rated power is left."""
    out, i = [], 0
    for mw, run in groupby(p):
        n = len(list(run))
        if mw < RATED_MW:
            out.append([mw, i, i + n])
        i += n
    return out


class HoldFeed(LimitFeed):
    """The limits of the control system, exact data as before, next to the holds of the ledgers."""

    def __init__(self, events=(), ledgers: tuple[Ledger, ...] = (), site_id: str | None = None):
        super().__init__(events, site_id)
        self.ledgers = {x.day: x for x in ledgers}

    def concerns(self, day: dt.date) -> bool:
        return super().concerns(day) or bool(day in self.ledgers and self.ledgers[day].messages)

    def at(self, day: dt.date, t: dt.datetime) -> LimitSnapshot:
        snap = super().at(day, t)
        if day not in self.ledgers:
            return snap
        facts = (*snap.facts, *self.ledgers[day].facts(t, self.site_id))
        return LimitSnapshot(tuple(sorted(facts, key=lambda e: e.event_id)))

    def arrivals(self, after: dt.datetime, before: dt.datetime) -> list[dt.datetime]:
        mine = {x for led in self.ledgers.values() for x in led.times() if after < x < before}
        return sorted(mine | set(super().arrivals(after, before)))

    def report(self, day: dt.date, t: dt.datetime) -> dict | None:
        return self.ledgers[day].report(t) if day in self.ledgers else None
