"""Escalations nobody answers (escalation_fallback/1): follow-up, conservative fallback, human answers, gate list.

An escalation stays with the node that raised it (notice_triage, form_intake). Every later step is a record of that
node chained to the previous one by `prior_record_id`:

  raised       ESCALATE (notice) or ESCALATE / PROPOSE (form note: the form is held until a human acts)
  follow-up    ESCALATE UNANSWERED_ESCALATION      still open at follow_up_local; asked again of another limit role
  fallback     at fallback_local (at once for an escalation raised later), on what the item itself carries:
               notice  ADOPT UNANSWERED_ESCALATION               its own available_mw over its own period, if it
                                                                 names no other asset's EIC and has all fields
               form    APPLY_AS_SUBMITTED UNANSWERED_ESCALATION  the form without its note, if its submitter may
                                                                 set limits and it is for the site
               else    ESCALATE NO_CONSERVATIVE_VALUE | NOT_AUTHORISED   nothing applied, still open
  answer       a human answers a notice escalation (escalation_answer event; a form note is answered by the form
               review): ADOPT / IGNORE ANSWERED_BY_HUMAN, or REFUSED (ROLE_NOT_ALLOWED, MISSING_FIELDS,
               UNKNOWN_ESCALATION)

A fallback value only ever comes from the escalated item's own structured fields; no model supplies it, and the
re-planned draft still needs a human approval before the gate. The gate record names the escalations still open.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from copilot.schemas import (
    Approval,
    ApprovalStatus,
    Claim,
    DecisionRecord,
    Escalation,
    Event,
    EvidenceRef,
    Node,
    OutageNoticePayload,
    PolicyForm,
    Role,
    Versions,
)

ESCALATE, ADOPT, IGNORE, APPLY_AS_SUBMITTED, REFUSED = "ESCALATE", "ADOPT", "IGNORE", "APPLY_AS_SUBMITTED", "REFUSED"
UNANSWERED, ANSWERED = "UNANSWERED_ESCALATION", "ANSWERED_BY_HUMAN"
NO_VALUE, NOT_AUTHORISED = "NO_CONSERVATIVE_VALUE", "NOT_AUTHORISED"


@dataclass
class Open:
    """An escalation still waiting for a human."""

    record_id: str  # the record that raised it
    last: str  # the newest record of its chain
    node: Node
    kind: str  # notice | form
    event: Event  # the escalated notice or form
    raised_at: dt.datetime
    owner: Role
    fields: tuple[str, ...]
    proposal_id: str | None = None
    followed_up: bool = False
    fallback: str | None = None  # applied | no_value | not_authorised
    limit: Event | None = None  # the limit a notice fallback put in force


@dataclass(frozen=True)
class Ctx:
    """What every record of the chain shares."""

    record_id: str
    site_id: str
    day: dt.date
    trigger: str
    as_of: dt.datetime
    snapshot_hash: str
    versions: Versions


def _iso(t: dt.datetime | None) -> str | None:
    return None if t is None else t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def _record(
    c: Ctx,
    o: Open,
    choice: str,
    reasons: tuple[str, ...],
    extra: list[tuple[str, object]],
    claims: list[tuple[str, tuple[int, ...]]],
    escalation: Escalation | None,
) -> DecisionRecord:
    ev = [
        EvidenceRef(path="trigger", value=c.trigger),  # 0
        EvidenceRef(path="escalation.record_id", value=o.record_id),  # 1
        EvidenceRef(path="escalation.item", value=o.event.event_id),  # 2
        EvidenceRef(path="escalation.raised_at", value=_iso(o.raised_at)),  # 3
        *(EvidenceRef(path=p, value=v) for p, v in extra),  # 4 ...
    ]
    return DecisionRecord(
        record_id=c.record_id,
        prior_record_id=o.last,
        node=o.node,
        site_id=c.site_id,
        delivery_day=c.day,
        trigger=c.trigger,
        as_of=c.as_of,
        choice=choice,
        reason_codes=reasons,
        escalation=escalation,
        evidence=tuple(ev),
        explanation=tuple(Claim(text=t, evidence=e) for t, e in claims),
        snapshot_hash=c.snapshot_hash,
        versions=c.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )


def follow_up(c: Ctx, o: Open, owner: Role, respond_by: dt.datetime) -> DecisionRecord:
    return _record(
        c,
        o,
        ESCALATE,
        (UNANSWERED,),
        [("escalation.owner", owner.value), ("escalation.respond_by", _iso(respond_by))],
        [
            (f"Escalation {o.record_id} on {o.event.event_id} has no answer yet.", (1, 2, 3)),
            (
                f"Escalated again to the {owner.value}; answer needed by {_iso(respond_by)}, when the conservative "
                "fallback applies.",
                (4, 5),
            ),
        ],
        Escalation(fields=o.fields, owner=owner, respond_by=respond_by),
    )


def notice_fallback(o: Open, site_eic: tuple[str, ...], rated_mw: float) -> str:
    """applied | no_value | not_authorised: what the fallback can do with an escalated notice."""
    p = o.event.payload
    assert isinstance(p, OutageNoticePayload)
    if p.asset_eic is not None and p.asset_eic not in site_eic:
        return "not_authorised"  # another asset's numbers never become the site's limit
    if p.available_mw is None or p.event_start is None or p.event_stop is None or p.available_mw >= rated_mw:
        return "no_value"
    return "applied"


def form_fallback(o: Open, site_id: str, limit_roles: tuple[str, ...]) -> str:
    p = o.event.payload
    assert isinstance(p, PolicyForm)
    if p.asset_id != site_id or p.submitted_by.value not in limit_roles:
        return "not_authorised"
    return "applied"


def fallback(
    c: Ctx, o: Open, outcome: str, owner: Role, respond_by: dt.datetime, late: bool, new_event_id: str | None
) -> DecisionRecord:
    """The fallback record; `outcome` from notice_fallback / form_fallback. The item stays open for an answer."""
    when = "raised after the fallback time, with no time left to answer it" if late else "unanswered"
    esc = Escalation(fields=o.fields, owner=owner, respond_by=respond_by)
    tail = (f"An answer from the {owner.value} is still taken until {_iso(respond_by)}.", (4, 5))
    extra: list[tuple[str, object]] = [("escalation.owner", owner.value), ("escalation.respond_by", _iso(respond_by))]
    if outcome != "applied":
        reason = NO_VALUE if outcome == "no_value" else NOT_AUTHORISED
        if outcome == "no_value":
            why = "it carries no complete limit below the rated power (power and period)"
        elif o.kind == "form":
            why = "it is for another asset or from a role that may not set limits"
        else:
            why = "it names another asset's EIC, whose numbers are not the site's"
        return _record(
            c,
            o,
            ESCALATE,
            (reason,),
            extra,
            [(f"Escalation {o.record_id} is {when}; nothing is applied, since {why}.", (1, 2, 3)), tail],
            esc,
        )
    extra.append(("fallback.new_event_id", new_event_id))
    if o.kind == "notice":
        p = o.event.payload
        assert isinstance(p, OutageNoticePayload)
        extra += [
            ("notice.available_mw", p.available_mw),
            ("notice.event_start", _iso(p.event_start)),
            ("notice.event_stop", _iso(p.event_stop)),
        ]
        text = (
            f"Escalation {o.record_id} is {when}: the notice's own limit, {p.available_mw:.3f} MW from "
            f"{_iso(p.event_start)} to {_iso(p.event_stop)}, is applied as the conservative value ({new_event_id}); "
            "the re-planned draft still needs approval."
        )
        return _record(c, o, ADOPT, (UNANSWERED,), extra, [(text, (1, 2, 3, 6, 7, 8, 9)), tail], esc)
    text = (
        f"Escalation {o.record_id} is {when}: form {o.event.event_id} applies as submitted, without its note, as "
        f"{new_event_id}; the note stays unread by a human and the re-planned draft still needs approval."
    )
    return _record(c, o, APPLY_AS_SUBMITTED, (UNANSWERED,), extra, [(text, (1, 2, 3, 6)), tail], esc)


def answer(c: Ctx, o: Open, choice: str, reason: str, role: Role, event_id: str, effect: str | None) -> DecisionRecord:
    """A human's answer to a notice escalation (choice ADOPT / IGNORE / REFUSED)."""
    extra: list[tuple[str, object]] = [("answer.event_id", event_id), ("answer.role", role.value)]
    if choice == REFUSED:
        text = f"The answer {event_id} by the {role.value} is refused ({reason}); the escalation stays open."
    else:
        text = f"The {role.value} answers escalation {o.record_id}: {choice.lower()} ({event_id})."
    claims = [(text, (1, 4, 5))]
    if effect:
        claims.append((effect, (1,)))
    return _record(c, o, choice, (reason,), extra, claims, None)


def name_open_at_gate(rec: DecisionRecord, rows: list[dict]) -> DecisionRecord:
    """The gate record with the escalations still unanswered (evidence and one claim); unchanged when none is."""
    if not rows:
        return rec
    k = len(rec.evidence)
    ev = (*rec.evidence, EvidenceRef(path="escalations.open", value=rows))
    text = f"At the gate {len(rows)} escalation(s) are unanswered: " + "; ".join(
        f"{r['kind']} {r['item']} ({r['fallback']})" for r in rows
    )
    claim = Claim(text=text[:500], evidence=(k,))
    return DecisionRecord.model_validate({**rec.model_dump(), "evidence": ev, "explanation": (*rec.explanation, claim)})
