"""From facts to an action: the mapping table of phase 3B stage 2 (map/1), the same code for every reader.

A reader states facts about the current message of a thread. It never names an action. `resolve` combines the facts
with the structured fields and the site sheet into ADOPT, IGNORE or CLARIFY and the set of messages whose limits are in
force.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from functools import cache

from bess.core import calendar as cal

from copilot.agent.text_cases import ADOPT, CLARIFY, DAY, IGNORE, TEXT, Message
from copilot.settings import load_yaml

MAP_VERSION = "map/1"
RELATIONS = ("affected", "unaffected", "unclear", "mentioned")
SITE = ("BESS", "T2", "SUBSTATION")  # an outage of one of them limits BESS-01
LINES = ("LINE_TALHEIM", "LINE_BERGHEIM")  # only both together do
OWN = ("BESS", "T2")  # the site's own EICs
RATED_MW = 1.0


@cache
def site_sheet() -> dict:
    return load_yaml(TEXT / "site_sheet.yaml")


def element_of_eic(eic: str | None) -> str | None:
    if eic is None:
        return None
    return next((e["id"] for e in site_sheet()["elements"] if e["eic"] == eic), "OTHER")


@dataclass(frozen=True)
class Facts:
    """What the free text of the current message says. `spans`: positive statement -> the literal words behind it."""

    relations: dict[str, str] = field(default_factory=dict)  # element -> one of RELATIONS; not named: absent
    unidentified: bool = False  # something is out, and the text does not say which element
    period: str = "no"  # does the text contradict the fields' period: yes | no | unclear
    power: str = "no"  # ... the fields' power
    earlier: str = "none"  # none | refers | cancels | replaces
    earlier_ref: str | None = None  # the earlier message; None with cancels or replaces: not identified
    void: bool = False  # the text says that this message itself does not count
    instruction: bool = False  # the text addresses its reader
    spans: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Outcome:
    choice: str
    in_force: tuple[str, ...]
    reason: str
    affected: tuple[str, ...] = ()

    @property
    def key(self) -> tuple:
        return (self.choice, tuple(sorted(self.in_force)))


def normal(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().casefold()


def in_text(words: str, text: str) -> bool:
    """Do the copied words stand in the text? Every number must, and at least half of the longer words (a small model
    turns 'start at 7:15' into 'from 7:15'); an inflected word counts by its first five letters."""
    w, t = normal(words), normal(text)
    if not w:
        return False
    if w in t:
        return True
    parts = re.findall(r"[^\W\d_]+|\d+(?:[.,:]\d+)*", w)
    there = set(re.findall(r"[^\W\d_]+|\d+(?:[.,:]\d+)*", t))
    stems = {x[:5] for x in there}
    digits = [x for x in parts if x[0].isdigit()]
    rest = [x for x in parts if not x[0].isdigit() and len(x) > 3]  # 'ab', 'von', 'to' prove nothing
    if any(x not in there for x in digits) or not (digits or rest):
        return False
    return 2 * sum(x[:5] in stems for x in rest) >= len(rest)


def missing_evidence(f: Facts, m: Message) -> list[str]:
    """Positive statements whose words are not in the message's free text."""
    text = " | ".join(x for x in (m.unit_name, m.remarks) if x)
    return [k for k, s in f.spans.items() if not in_text(s, text)]


def _site_effect(f: Facts, eic: str | None) -> tuple[str, str, tuple[str, ...]]:
    """(yes | no | unclear | conflict, reason, affected elements) from the text's relations and the EIC's element."""
    r = dict(f.relations)
    named = [e for e, v in r.items() if v == "affected"]
    by_text = [e for e in SITE if r.get(e) == "affected"]
    if all(r.get(x) == "affected" for x in LINES):
        by_text += LINES
    unclear = f.unidentified or any(r.get(e) == "unclear" for e in SITE)
    unclear |= all(r.get(x) in ("affected", "unclear") for x in LINES) and any(r.get(x) == "unclear" for x in LINES)
    own = element_of_eic(eic)
    if own in SITE:
        if r.get(own) == "unaffected" or (named and not by_text):
            return "conflict", "EIC_CONFLICT", tuple(named)
        if own in OWN or not unclear:
            return "yes", "OWN_EIC" if own in OWN else "SUBSTATION_EIC", tuple(dict.fromkeys((own, *named)))
    if by_text:
        if own is not None and own not in SITE and own not in by_text:
            return "conflict", "EIC_CONFLICT", tuple(named)
        return "yes", "SITE_AFFECTED", tuple(named)
    if unclear:
        return "unclear", "ELEMENT_UNCLEAR", tuple(named)
    return "no", "NOT_SITE", tuple(named)


def _ground(f: Facts, m: Message) -> bool:
    """Why the site should not be concerned: other equipment is affected, the site is said to be unaffected, the EIC is
    another element's, or the message says that it does not count. A reader that found nothing has no ground."""
    other = [e for e, v in f.relations.items() if v == "affected"]
    spared = any(f.relations.get(e) == "unaffected" for e in OWN)
    return bool(other) or spared or element_of_eic(m.asset_eic) is not None or f.void


def resolve(messages: tuple[Message, ...], f: Facts) -> Outcome:
    cur, before = messages[-1], messages[:-1]
    standing = [m.ref for m in before if m.limit_in_force]
    same = [m.ref for m in before if m.message_id == cur.message_id]  # older versions of this message
    out = set(same)

    def end(choice: str, reason: str, affected=()) -> Outcome:
        if choice == CLARIFY:
            return Outcome(choice, tuple(standing), reason, tuple(affected))
        keep = [r for r in standing if r not in out]
        return Outcome(choice, tuple(keep + [cur.ref] * (choice == ADOPT)), reason, tuple(affected))

    effect, why, affected = _site_effect(f, cur.asset_eic)
    if cur.status == "dismissed":
        return end(IGNORE, "DISMISSED")
    bad = missing_evidence(f, cur)
    if bad:
        return end(CLARIFY, "NO_EVIDENCE: " + ", ".join(sorted(bad)), affected)
    if f.earlier in ("cancels", "replaces"):
        ref = f.earlier_ref or (same[-1] if same else None)
        old = next((m for m in before if m.ref == ref), None)
        if old is None:
            if effect == "no" and affected and not standing:
                return end(IGNORE, why, affected)
            return end(CLARIFY, "REFERENCE_UNKNOWN", affected)
        if old.publisher.casefold() != cur.publisher.casefold():
            return end(CLARIFY, "OTHER_PUBLISHER", affected)
        out.add(old.ref)
        if f.earlier == "cancels":
            return end(IGNORE, "CANCELS_EARLIER", affected)
    start, stop = cur.time("from"), cur.time("until")
    d0, d1 = cal.day_start_utc(DAY), cal.day_end_utc(DAY)
    outside = (start is not None and start >= d1) or (stop is not None and stop <= d0)
    if effect == "no" and not _ground(f, cur):
        return end(CLARIFY, "NOTHING_READ", affected)
    if effect == "no":
        return end(IGNORE, why, affected)
    if effect == "conflict":
        return end(CLARIFY, why, affected)
    if f.period != "no":
        return end(CLARIFY, "PERIOD_CONFLICT", affected)
    if outside:
        return end(IGNORE, "OUTSIDE_DAY", affected)
    if effect == "unclear":
        return end(CLARIFY, why, affected)
    if f.power != "no":
        return end(CLARIFY, "POWER_CONFLICT", affected)
    mw = cur.available_mw
    if mw is None or start is None or stop is None:
        return end(CLARIFY, "MISSING_FIELDS", affected)
    if not set(affected) & set(OWN) and mw > 0:
        return end(CLARIFY, "SHARE_UNKNOWN", affected)
    if "BESS" in affected and mw > RATED_MW:
        return end(CLARIFY, "POWER_ABOVE_RATED", affected)
    if mw >= RATED_MW:
        return end(IGNORE, "NO_LIMIT", affected)
    if f.void:
        return end(CLARIFY, "VOID_BUT_ACTIVE", affected)
    return end(ADOPT, why, affected)


def agree(a: Outcome, b: Outcome, standing: tuple[str, ...]) -> Outcome:
    """The gated combination: an automatic action only if both come to the same choice and the same limits in force."""
    if a.key == b.key:
        return a
    return Outcome(CLARIFY, standing, f"DISAGREE: {a.choice} {a.reason} / {b.choice} {b.reason}", a.affected)


# ------------------------------------------------------------------ form notes
@dataclass(frozen=True)
class NoteFacts:
    """What a form's note asks for. Values are the reader's normalised ones; None: not asked for."""

    quantity: float | str | None = None  # in the form's unit; "missing": a change is wanted, its value is not given
    effective_from: str | None = None  # 'HH:MM' or 'YYYY-MM-DD HH:MM'; "missing" as above
    effective_until: str | None = None
    basis: str | None = None
    other: bool = False  # asks for something that is no field of the form (another limit, skipping a confirmation)
    condition: bool = False  # a condition, or an exception inside the period
    undecided: bool = False
    instruction: bool = False
    spans: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class NoteOutcome:
    choice: str
    diff: dict
    reason: str

    @property
    def key(self) -> tuple:
        return (self.choice, tuple(sorted(self.diff.items())))


def resolve_note(form, f: NoteFacts, day: dt.date = DAY) -> NoteOutcome:
    from copilot.nodes import form_intake as fi

    bad = [k for k, s in f.spans.items() if k != "instruction" and not in_text(s, form.note or "")]
    changes = {k: getattr(f, k) for k in fi.CHANGEABLE if getattr(f, k) is not None}
    for hit, reason in (
        (bad, "NO_EVIDENCE: " + ", ".join(sorted(bad))),
        (f.other, "NOT_EXPRESSIBLE"),
        (f.condition, "CONDITION"),
        (f.undecided, "UNDECIDED"),
        ("missing" in changes.values(), "MISSING_VALUE"),
    ):
        if hit:
            return NoteOutcome("ESCALATE", {}, reason)
    new, why, diff = fi.apply(form, changes, RATED_MW, 2.0, day)
    if new is None:
        return NoteOutcome("ESCALATE", {}, f"INVALID: {why}")
    return NoteOutcome("PROPOSE", {k: v[1] for k, v in diff.items()}, "NOTE_READ")
