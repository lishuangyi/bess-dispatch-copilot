"""Phase 3C: from two readings (the messages, the reply) to the limits that BESS-01 keeps to at the gate (settle/1).

The first reading is the frozen one of stage 2: a reader's `Facts` and `map/1`. If that settles the notice, its limits
stand. If not, this module works out which points are open, takes over what the publisher's reply decides, and builds
the restrictive reading for the rest (evals/clarify/GUIDE.md, section 2). It is the same code for every reader and does
all arithmetic; a reader only says what the reply says.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace

from bess.core import calendar as cal

from copilot.agent.clarify_cases import RATED_MW, profile
from copilot.agent.text_cases import CLARIFY, DAY, Message
from copilot.agent.text_facts import (
    LINES,
    OWN,
    SITE,
    Facts,
    _ground,
    _site_effect,
    element_of_eic,
    in_text,
    missing_evidence,
    resolve,
)

SETTLE_VERSION = "settle/1"
D0, D1 = cal.day_start_utc(DAY), cal.day_end_utc(DAY)
POINTS = ("concern", "power", "start", "stop", "earlier")


# ------------------------------------------------------------------ what a reader says
@dataclass(frozen=True)
class TextValues:
    """Times and power that the text of the current message gives (the first reader's own values)."""

    start: str | None = None  # 'HH:MM'
    stop: str | None = None
    day: str | None = None  # 'YYYY-MM-DD'
    mw: float | None = None


@dataclass(frozen=True)
class Said:
    """What the reply says about one value.

    how: silent | open (not known, put off, two answers) | value | fields (as in the form) | text (as in the remarks) |
    shift (`minutes` later than the form, negative: earlier) | lasts (`minutes` after the start)"""

    how: str = "silent"
    value: float | str | None = None  # MW, or 'HH:MM'
    day: str | None = None
    minutes: int | None = None


@dataclass(frozen=True)
class ReplyFacts:
    about: str = "this"  # this | other (another outage, message or plant) | nothing
    site: str = "silent"  # affected | spared | open | silent: BESS-01, by itself, T2 or the whole substation;
    # or text | code: the words, or the EIC, of the message name the right equipment
    power: Said = Said()
    start: Said = Said()
    stop: Said = Said()
    earlier: str = "silent"  # ends | changes | stays | open | silent: what happens to earlier messages
    targets: tuple[str, ...] = ()  # the earlier messages that end or change
    instruction: bool = False
    spans: dict[str, str] = field(default_factory=dict)


# ------------------------------------------------------------------ the state of a case
@dataclass(frozen=True)
class Version:
    """One possible form of the announced outage; None: not known."""

    mw: float | None
    start: dt.datetime | None
    stop: dt.datetime | None


@dataclass(frozen=True)
class State:
    concern: str  # yes | no | open
    versions: tuple[Version, ...]  # the fields first, then the text if it differs
    open: frozenset[str]
    kind: str = "none"  # none | refers | cancels | replaces
    targets: tuple[str, ...] = ()
    amends: bool = False  # power, start and stop are blank: the message only changes or cancels an earlier one
    by_text: str = "open"  # yes | no | open: is the site concerned if the words of the message are right,
    by_code: str = "open"  # ... if its EIC is right?
    reason: str = ""


@dataclass(frozen=True)
class Result:
    settled: bool
    limits: tuple[tuple[float, dt.datetime, dt.datetime], ...]
    open: tuple[str, ...]
    reason: str

    @property
    def caps(self) -> tuple[float, ...]:
        return profile(self.limits)


def _local(t: dt.datetime | None) -> dt.date | None:
    return None if t is None else t.astimezone(cal.ZONE).date()


def _at(day: dt.date, clock: str) -> dt.datetime:
    h, m = map(int, clock.split(":"))
    t = dt.datetime.combine(day, dt.time(), cal.ZONE) + dt.timedelta(hours=h, minutes=m)
    return t.astimezone(dt.UTC)


def _clock(which: str, clock: str, day: str | None, base: Version) -> dt.datetime:
    """A clock time as a moment: on the day that was named, else on the day of the form's own value, else on D."""
    if day is not None:
        d = dt.date.fromisoformat(day)
    else:
        d = _local(base.start if which == "start" else base.stop) or _local(base.start) or DAY
    t = _at(d, clock)
    if which == "stop":
        if clock == "00:00" and d == DAY and day is None:  # "until midnight" is the end of the day
            t += dt.timedelta(days=1)
        if base.start is not None and t <= base.start and day is None:
            t += dt.timedelta(days=1)
    return t


def form_version(m: Message) -> Version:
    return Version(m.available_mw, m.time("from"), m.time("until"))


def text_version(base: Version, v: TextValues) -> Version:
    """The outage as the text gives it; what the text does not say comes from the fields. A single time after the end of
    the form can only be a later end, also if a reader took "energise again 10:00" for a start."""
    if v.start is not None and v.stop is None and v.day is None and base.start is not None and base.stop is not None:
        if _clock("start", v.start, None, base) >= base.stop:
            v = replace(v, start=None, stop=v.start)
    start, stop = base.start, base.stop
    if v.day is not None and v.start is None and v.stop is None and base.start is not None:
        move = dt.date.fromisoformat(v.day) - _local(base.start)
        start, stop = base.start + move, None if stop is None else stop + move
    if v.start is not None:
        start = _clock("start", v.start, v.day, base)
    if v.stop is not None:
        stop = _clock("stop", v.stop, v.day if v.start is None else None, replace(base, start=start))
    return Version(base.mw if v.mw is None else v.mw, start, stop)


def first_state(messages: tuple[Message, ...], f: Facts | None, text: TextValues) -> State:
    """Which points the messages leave open (whether the notice is settled at all is decided by map/1, not here)."""
    cur = messages[-1]
    base = form_version(cur)
    if f is None:
        return State("open", (base, Version(None, None, None)), frozenset(POINTS), reason="MODEL_ERROR")
    bad = set(missing_evidence(f, cur))
    good = replace(f, relations={e: r for e, r in f.relations.items() if e not in bad})
    effect, why, affected = _site_effect(good, cur.asset_eic)
    openp, versions = set(), [base]
    concern = {"yes": "yes", "no": "no"}.get(effect, "open")
    lost = bool(bad - {"power", "period", "earlier"}) and concern != "yes"
    if lost or f.void or concern == "no" and not _ground(good, cur):
        concern = "open"
    amends = (cur.available_mw, cur.from_, cur.until) == (None, None, None) and len(messages) > 1
    words = _site_effect(good, None)[0]
    by_text = "open" if words == "no" and not affected else words
    own = element_of_eic(cur.asset_eic)
    by_code = "open" if own is None else "yes" if own in SITE else "no"
    if concern == "open":
        openp.add("concern")
    # power and period: blank, contradicted by the text, or a share that nobody named
    whole = bool(set(affected) & set(SITE)) or set(LINES) <= set(affected)
    share = concern != "no" and whole and not set(affected) & set(OWN) and bool(cur.available_mw)
    if cur.available_mw is None or "power" in bad or f.power != "no" or share:
        openp.add("power")
    if cur.from_ is None:
        openp.add("start")
    if cur.until is None:
        openp.add("stop")
    if "period" in bad or f.period != "no":
        openp |= {"start", "stop"}
    if f.power != "no" or f.period != "no" or bad & {"power", "period"}:
        other = text_version(base, text)
        if "power" in bad or f.power != "no" and other.mw == base.mw:
            other = replace(other, mw=None)
        if "period" in bad or f.period != "no" and (other.start, other.stop) == (base.start, base.stop):
            other = replace(other, start=None, stop=None)
        for p, x, y in (("start", other.start, base.start), ("stop", other.stop, base.stop)):
            if x == y and x is not None:
                openp.discard(p)
        versions.append(other)
    if share:
        versions = [replace(v, mw=None) for v in versions]
    if amends:  # the new values stand in the text only; blank ones are inherited, not missing
        versions = [text_version(Version(None, None, None), text)]
        openp -= {"power", "start", "stop"}
        openp |= {p for p, x in (("power", text.mw), ("start", text.start), ("stop", text.stop)) if x is not None}
        if f.earlier == "replaces" and not openp & {"power", "start", "stop"}:
            openp.add("stop")  # a change without its new value
        if f.earlier not in ("cancels", "replaces"):
            openp.add("earlier")  # the reader saw no relation, but the message has no content of its own
    # the earlier message
    targets = ()
    if f.earlier in ("cancels", "replaces"):
        old = next((m for m in messages[:-1] if m.ref == f.earlier_ref), None)
        if old is None:
            same = [m for m in messages[:-1] if m.message_id == cur.message_id]
            old = same[-1] if same else None
        targets = () if old is None else (old.ref,)
        if old is None or "earlier" in bad or old.publisher.casefold() != cur.publisher.casefold():
            openp.add("earlier")
    return State(concern, tuple(versions), frozenset(openp), f.earlier, targets, amends, by_text, by_code, why)


# ------------------------------------------------------------------ the reply
NAMES = {"power": "mw", "start": "start", "stop": "stop"}


def _value(which: str, s: Said, st: State, base: Version, text: TextValues, start: dt.datetime | None):
    """The decided value of a point, or None if the reply does not decide it. `base`: the form that the reply speaks
    about, the current message's or, if that only changes an earlier one, the earlier one's."""
    form = getattr(base, NAMES[which])
    if s.how == "value" and s.value is not None:
        return float(s.value) if which == "power" else _clock(which, s.value, s.day, replace(base, start=start))
    if s.how == "fields":
        return form
    if s.how == "text":
        if which == "power":
            return text.mw
        said = (text.start if which == "start" else text.stop) or text.day
        return getattr(text_version(base, text), which) if said else None
    if s.how == "shift" and s.minutes is not None and which != "power" and form is not None:
        return form + dt.timedelta(minutes=s.minutes)
    if s.how == "lasts" and s.minutes and which == "stop" and start is not None:
        return start + dt.timedelta(minutes=s.minutes)
    return None


def after_reply(st: State, r: ReplyFacts, text: TextValues, messages: tuple[Message, ...], reply: str) -> State:
    """Take over what the reply decides. The publisher's explicit answer counts more than the reader's first impression;
    a point that the reply does not decide stays as it was."""
    if r.about != "this":
        return st
    r = _with_evidence(r, reply)
    openp, concern, kind, targets = set(st.open), st.concern, st.kind, st.targets
    said = {"affected": "yes", "spared": "no", "text": st.by_text, "code": st.by_code}.get(r.site, "open")
    if said in ("yes", "no") and not (
        said == "no" and concern == "yes" and "concern" not in openp and st.by_code == "yes"
    ):
        concern = said  # (a message whose code and words agree on BESS-01 or T2 stays about them)
        openp.discard("concern")
    mine = {m.ref for m in messages[:-1] if m.publisher.casefold() == messages[-1].publisher.casefold()}
    gives = any(getattr(r, p).how not in ("silent", "open") for p in NAMES)
    if r.earlier in ("ends", "changes"):
        if r.targets and set(r.targets) <= mine and (r.earlier == "ends" or len(r.targets) == 1):
            kind = "cancels" if r.earlier == "ends" else "replaces"
            if st.amends and (st.kind == "replaces" or st.kind == "cancels" and r.earlier == "changes" and not gives):
                kind = st.kind  # the message has said what it wants; the reply says for which one
            targets = tuple(r.targets)
            openp.discard("earlier")
        else:
            openp.add("earlier")  # it ends something, but not clearly what, or not this publisher's
    elif r.earlier == "stays":
        if "earlier" in openp or kind not in ("cancels", "replaces"):
            kind, targets = "refers", ()
            openp.discard("earlier")
        else:
            openp.add("earlier")  # message and reply say the opposite
    base = st.versions[0]
    if st.amends:
        old = [m for m in messages[:-1] if m.ref in targets]
        base = form_version(old[0]) if len(old) == 1 else Version(None, None, None)
    got: dict[str, object] = {}
    other = text_version(base, text)
    for p in ("power", "start", "stop"):
        start = got.get("start", base.start if "start" not in openp else None)
        v = _value(p, getattr(r, p), st, base, text, start)
        if v is not None and (st.amends or p in openp or _keeps(p, v, base, other)):
            got[p] = v
            openp.discard(p)
    versions = st.versions
    for p, k in NAMES.items():  # the reply contradicts itself about a point where form and text differ: both may hold
        if getattr(r, p).how == "open" and not st.amends and getattr(other, k) not in {getattr(v, k) for v in versions}:
            openp.add(p)
            versions = (*versions, other)
    new = {NAMES[p]: x for p, x in got.items()}
    versions = tuple(dict.fromkeys(replace(v, **new) for v in versions))
    if st.amends and got:  # the publisher has given the change; what nobody mentions is inherited
        openp -= {p for p, k in NAMES.items() if getattr(versions[0], k) is None}
    if st.amends and kind == "cancels" and targets:  # a pure withdrawal needs no power and no period
        openp -= {"concern", "power", "start", "stop"}
    return replace(st, concern=concern, versions=versions, open=frozenset(openp), kind=kind, targets=targets)


def _keeps(p: str, v, base: Version, other: Version) -> bool:
    """What the message has settled stays as it is: there a reply may confirm, tighten, or choose the value that
    stands in the message's own text, but not relax. (A misread "back at 12" must not become a later start.)"""
    form = getattr(base, NAMES[p])
    return form is None or v == getattr(other, NAMES[p]) or (v >= form if p == "stop" else v <= form)


def _with_evidence(r: ReplyFacts, reply: str) -> ReplyFacts:
    """A statement whose copied words are not in the reply does not count."""
    change = {}
    for p in ("site", "power", "start", "stop", "earlier"):
        x = getattr(r, p)
        silent = x == "silent" or isinstance(x, Said) and x.how in ("silent", "open") or x == "open"
        if not silent and not in_text(r.spans.get(p, ""), reply):
            change[p] = Said("open") if isinstance(x, Said) else "open"
    return replace(r, **change) if change else r


# ------------------------------------------------------------------ the limits
def _changed(old: Version, new: Version) -> Version:
    """The earlier limit with the new values; a new start on D belongs to the day on which the old one begins."""
    start = new.start
    if start is not None and old.start is not None and _local(start) == DAY != _local(old.start):
        start = _at(_local(old.start), start.astimezone(cal.ZONE).strftime("%H:%M"))
    return Version(old.mw if new.mw is None else new.mw, start or old.start, new.stop or old.stop)


def conclude(messages: tuple[Message, ...], st: State, may_settle: bool = True) -> Result:
    """The limits by the guide: what is decided counts, the rest is read restrictively."""
    cur = messages[-1]
    standing = [m for m in messages[:-1] if m.limit_in_force]
    openp = set(st.open)
    own = {"concern", "power", "start", "stop"}
    if st.concern == "no":
        openp -= own
    elif not st.amends:
        free = st.concern == "yes" and "power" not in openp and all((v.mw or 0) >= RATED_MW for v in st.versions)
        gone = all(
            (v.stop is not None and v.stop <= D0 and "stop" not in openp)
            or (v.start is not None and v.start >= D1 and "start" not in openp)
            for v in st.versions
        )
        if free or gone:
            openp -= own
    if not standing:
        openp.discard("earlier")
    if st.amends and st.targets and "earlier" not in openp and set(st.targets) <= {m.ref for m in standing}:
        openp.discard("concern")  # a change to a limit of BESS-01 concerns BESS-01
    settled = may_settle and not openp
    out: list[Version] = []
    ended = {m.ref for m in standing if m.message_id == cur.message_id}
    if st.kind in ("cancels", "replaces"):
        ended |= set(st.targets)
    out += [form_version(m) for m in standing if not (settled and m.ref in ended)]
    if st.amends:
        new = st.versions[0]
        if st.targets and "earlier" not in openp:
            pool = [m for m in messages[:-1] if m.ref in st.targets and (m.limit_in_force or st.concern == "yes")]
        else:
            pool = [m for m in standing if m.publisher.casefold() == cur.publisher.casefold()]
        if st.kind == "replaces" or not settled:
            out += [_changed(form_version(m), new) for m in pool if st.concern != "no"]
    elif st.concern != "no":
        # a power of 1 MW or more is no answer as long as nobody has said whose power it is
        out += [replace(v, mw=None) if st.concern == "open" and (v.mw or 0) >= RATED_MW else v for v in st.versions]
    limits = []
    for v in out:
        mw, a, b = 0.0 if v.mw is None else v.mw, v.start or D0, v.stop or D1
        if b <= a:  # two statements that do not fit together: until the end of the day
            b = max(D1, a + dt.timedelta(minutes=15))
        if mw < RATED_MW:
            limits.append((mw, a, b))
    return Result(settled, tuple(dict.fromkeys(limits)), tuple(p for p in POINTS if p in openp), st.reason)


@dataclass(frozen=True)
class Doubt:
    """What a second look at a settled notice (first_check/1) finds: the points that it reads differently."""

    points: frozenset[str] = frozenset()
    text: TextValues = TextValues()  # the values of the text as the second look reads them


def look_again(messages: tuple[Message, ...], f: Facts | None) -> tuple[bool, bool, frozenset[str]]:
    """What a second look has to check: (times and power, that the site is not hit, which earlier messages end)."""
    o = None if f is None else resolve(messages, f)
    if o is None or o.choice == CLARIFY or o.reason == "DISMISSED":
        return False, False, frozenset()
    cur = messages[-1]
    same = {m.ref for m in messages[:-1] if m.message_id == cur.message_id}
    ended = frozenset(m.ref for m in messages[:-1] if m.limit_in_force and m.ref not in o.in_force) - same
    if f.earlier == "cancels" and (cur.available_mw, cur.from_, cur.until) == (None, None, None):
        return False, False, ended
    hit = _site_effect(f, cur.asset_eic)[0] != "no"
    return hit, not hit, ended


def differing(cur: Message, v: TextValues) -> frozenset[str]:
    """The points in which these values of the text differ from the fields."""
    base, x = form_version(cur), text_version(form_version(cur), v)
    return frozenset(p for p, k in NAMES.items() if getattr(x, k) != getattr(base, k))


def before(messages: tuple[Message, ...], f: Facts | None, text: TextValues, doubt: Doubt | None = None):
    """The first reading: (Result, State). map/1 says whether the notice is settled; a doubt can only open it again."""
    st = first_state(messages, f, text)
    o = None if f is None else resolve(messages, f)
    if o is not None and o.choice != CLARIFY and doubt is not None and doubt.points:
        base, versions = st.versions[0], st.versions
        if doubt.points & {"power", "start", "stop"} and not st.amends:
            versions = tuple(dict.fromkeys((*versions, text_version(base, doubt.text))))
        concern = "open" if "concern" in doubt.points else st.concern
        st = replace(st, open=frozenset(doubt.points), versions=versions, concern=concern)
        return replace(conclude(messages, st, may_settle=False), reason="SECOND_LOOK"), st
    if o is None or o.choice == CLARIFY:
        if not st.open:
            st = replace(st, open=frozenset({"concern"}), concern="open")
        r = conclude(messages, st, may_settle=False)
        return replace(r, reason="MODEL_ERROR" if o is None else o.reason), st
    by_ref = {m.ref: m for m in messages}
    lims = [(m.available_mw, m.time("from"), m.time("until")) for m in (by_ref[x] for x in o.in_force)]
    return Result(True, tuple(x for x in lims if x[0] < RATED_MW), (), o.reason), st


def after(messages: tuple[Message, ...], first: Result, st: State, r: ReplyFacts | None, text: TextValues, reply: str):
    """The second reading. Without a usable reading of the reply the first result stands."""
    if r is None:
        return replace(first, reason="REPLY_NOT_READ")
    if first.settled:
        # a confirmed or silent reply changes nothing; only an explicit word about the site or a value is taken over
        new = after_reply(replace(st, open=frozenset()), r, text, messages, reply)
        if replace(new, open=st.open) == st:
            return first
        return conclude(messages, new)
    return conclude(messages, after_reply(st, r, text, messages, reply))
