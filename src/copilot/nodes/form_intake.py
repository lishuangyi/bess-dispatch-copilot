"""Form intake: an operator form with a free-text note never applies by itself. A note reader proposes field
changes for a human to confirm, or escalates; the human's confirmation creates a new form version without the note.

Trigger: a policy form with a note, for this site and overlapping D, processed before the gate. The form itself is
held meanwhile (the pre-gate exception node escalates it as FORM_HAS_NOTE and keeps a still-valid draft).

Note readers (one swapped at a time):
  rules   (baseline) escalate every note: a human reads it and resubmits the form
  model   a local generative model (Qwen3.5-4B) reads the form and the note and answers propose or escalate;
          a proposal may change only quantity, effective_from, effective_until and (for max_cycles) basis

Code checks on a proposal (every reader): the changed form must validate as a PolicyForm (unit, basis rules, period
order), the times must parse, a power limit must not exceed the rated power, and asset, metric, unit and role never
change. A proposal that fails becomes ESCALATE PROPOSAL_INVALID. An empty proposal (the note only explains) is valid:
the human then confirms the form as submitted.

Choices: PROPOSE (needs a human confirm), ESCALATE. On a human review: CONFIRMED (a new form version, note removed,
submitted by the confirming role, goes to the pre-gate exception node), REJECTED, REFUSED (role not allowed, unknown
or stale proposal: the form was revised after it).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from bess.core import calendar as cal
from pydantic import ValidationError

from copilot.schemas import (
    Approval,
    ApprovalStatus,
    Check,
    Claim,
    DecisionRecord,
    Escalation,
    EvidenceRef,
    Metric,
    Node,
    OptionEvaluated,
    PolicyForm,
    Role,
    Versions,
)

PROPOSE, ESCALATE, CONFIRMED, REJECTED, REFUSED = "PROPOSE", "ESCALATE", "CONFIRMED", "REJECTED", "REFUSED"
CHANGEABLE = ("quantity", "basis", "effective_from", "effective_until")
REASONS = ("none", "not_expressible", "unclear", "missing_field")
TIME_FMT = "%Y-%m-%d %H:%M"  # local time (Europe/Berlin) in proposals


@dataclass(frozen=True)
class NoteAnswer:
    action: str  # propose | escalate
    reason: str  # one of REASONS, or a code-level reason (MODEL_ERROR)
    method: str
    changes: dict = field(default_factory=dict)  # field -> proposed value (times as TIME_FMT local strings)
    model: str | None = None
    request_sha256: str | None = None
    latency_s: float | None = None
    recorded: bool = False


def rules_answer(form: PolicyForm) -> NoteAnswer:
    return NoteAnswer("escalate", "NOTE_NEEDS_REVIEW", "rules")


def local(t: dt.datetime) -> str:
    return t.astimezone(cal.ZONE).strftime(TIME_FMT)


def local_on(t: dt.datetime, day: dt.date) -> str:
    """'HH:MM' for a time on the delivery day ('24:00' for the midnight ending it), else the full local time."""
    lt = t.astimezone(cal.ZONE)
    if lt.date() == day:
        return lt.strftime("%H:%M")
    if lt.date() == day + dt.timedelta(days=1) and lt.time() == dt.time(0, 0):
        return "24:00"
    return lt.strftime(TIME_FMT)


def parse_local(s: str, day: dt.date) -> dt.datetime:
    """A local time, 'YYYY-MM-DD HH:MM' or 'HH:MM' on the delivery day ('24:00' = the midnight ending it), in UTC."""
    s = s.strip()
    if len(s) <= 5:
        h, m = (int(x) for x in s.split(":"))
        if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m):
            raise ValueError(s)
        d = day + dt.timedelta(days=h // 24)
        t = dt.datetime.combine(d, dt.time(h % 24, m), tzinfo=cal.ZONE)
    else:
        t = dt.datetime.strptime(s, TIME_FMT).replace(tzinfo=cal.ZONE)
    return t.astimezone(dt.UTC)


def apply(
    form: PolicyForm, changes: dict, rated_mw: float, e_max_mwh: float, day: dt.date
) -> tuple[PolicyForm | None, str, dict]:
    """The form with the proposed changes (note removed), the failure if any, and the diff {field: [old, new]}."""
    upd: dict = {}
    for k, v in changes.items():
        if k not in CHANGEABLE:
            return None, f"field {k} may not change", {}
        if v is None:
            continue
        if k in ("effective_from", "effective_until"):
            try:
                v = parse_local(str(v), day)
            except ValueError:
                return None, f"{k} {v!r} is not 'HH:MM' or 'YYYY-MM-DD HH:MM'", {}
        elif k == "quantity":
            try:
                v = float(v)
            except (TypeError, ValueError):
                return None, f"quantity {v!r} is not a number", {}
        upd[k] = v
    if "basis" in upd and form.metric != Metric.MAX_CYCLES:
        return None, "basis applies to max_cycles only", {}
    try:
        new = PolicyForm.model_validate(form.model_dump() | upd | {"note": None})
    except ValidationError as e:
        return None, f"changed form is invalid: {e.errors()[0]['msg']}", {}
    if new.metric == Metric.AVAILABLE_POWER and new.quantity > rated_mw:
        return None, f"{new.quantity} MW exceeds the rated {rated_mw} MW", {}
    if new.metric in (Metric.SOC_MIN, Metric.SOC_MAX) and new.quantity > e_max_mwh:
        return None, f"{new.quantity} MWh exceeds the capacity {e_max_mwh} MWh", {}
    diff = {}
    for k in CHANGEABLE:
        a, b = getattr(form, k), getattr(new, k)
        if a != b:
            diff[k] = [local(a) if isinstance(a, dt.datetime) else a, local(b) if isinstance(b, dt.datetime) else b]
    return new, "", diff


@dataclass(frozen=True)
class Inputs:
    record_id: str
    site_id: str
    day: dt.date
    trigger: str
    as_of: dt.datetime
    snapshot_hash: str
    versions: Versions
    form_event_id: str
    form: PolicyForm
    answer: NoteAnswer
    rated_mw: float
    e_max_mwh: float
    proposal_id: str
    owner: Role
    respond_by: dt.datetime
    confirm_roles: tuple[str, ...]


@dataclass(frozen=True)
class Outcome:
    record: DecisionRecord
    new_form: PolicyForm | None  # the form to apply once confirmed (PROPOSE only)
    diff: dict


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def decide(x: Inputs) -> Outcome:
    a = x.answer
    new, why, diff = (None, "", {})
    if a.action == "propose":
        new, why, diff = apply(x.form, a.changes, x.rated_mw, x.e_max_mwh, x.day)
    ev = [
        EvidenceRef(path="trigger", value=x.trigger),  # 0
        EvidenceRef(path="form.event_id", value=x.form_event_id),  # 1
        EvidenceRef(path="form.metric", value=x.form.metric.value),  # 2
        EvidenceRef(path="form.quantity", value=x.form.quantity, unit=x.form.unit),  # 3
        EvidenceRef(path="reader.method", value=a.method),  # 4
        EvidenceRef(path="reader.action", value=a.action),  # 5
        EvidenceRef(path="reader.reason", value=a.reason),  # 6
        EvidenceRef(path="proposal.diff", value=diff),  # 7
        EvidenceRef(path="proposal.id", value=x.proposal_id if new is not None else None),  # 8
        EvidenceRef(path="proposal.failure", value=why or None),  # 9
        EvidenceRef(path="escalation.owner", value=x.owner.value),  # 10
        EvidenceRef(path="escalation.respond_by", value=_iso(x.respond_by)),  # 11
        EvidenceRef(path="confirm.roles", value=list(x.confirm_roles)),  # 12
    ]
    claims: list[Claim] = []
    escalation = None
    if new is not None:
        choice, reasons = PROPOSE, (f"NOTE_{a.reason.upper()}" if a.reason != "none" else "NOTE_READ",)
        if diff:
            what = "; ".join(f"{k} {o} -> {n}" for k, (o, n) in diff.items())
            claims.append(Claim(text=f"Propose: the note asks for {what} ({a.method}).", evidence=(1, 4, 7)))
        else:
            claims.append(
                Claim(
                    text=f"Propose: the note changes no field; the form as submitted ({a.method}).", evidence=(1, 4, 7)
                )
            )
        claims.append(
            Claim(
                text=f"Proposal {x.proposal_id} applies only after a {' or '.join(x.confirm_roles)} confirms it; the "
                "note itself never applies.",
                evidence=(8, 12),
            )
        )
    else:
        code = (
            "PROPOSAL_INVALID"
            if a.action == "propose"
            else (
                a.reason if a.reason == "NOTE_NEEDS_REVIEW" or a.reason == "MODEL_ERROR" else f"NOTE_{a.reason.upper()}"
            )
        )
        choice, reasons = ESCALATE, (code,)
        detail = f": {why}" if why else ""
        claims.append(Claim(text=f"Escalate: the note needs a human ({a.method}: {code}{detail}).", evidence=(4, 6, 9)))
        escalation = Escalation(fields=("form.note",), owner=x.owner, respond_by=x.respond_by)
        claims.append(
            Claim(text=f"Escalated to the {x.owner.value}; answer needed by {_iso(x.respond_by)}.", evidence=(10, 11))
        )
    checks = (Check(name="proposal_valid", passed=new is not None, detail=why),)
    rec = DecisionRecord(
        record_id=x.record_id,
        node=Node.FORM_INTAKE,
        site_id=x.site_id,
        delivery_day=x.day,
        trigger=x.trigger,
        as_of=x.as_of,
        options=(OptionEvaluated(option_id="propose", checks=checks), OptionEvaluated(option_id="escalate")),
        choice=choice,
        reason_codes=reasons,
        escalation=escalation,
        evidence=tuple(ev),
        explanation=tuple(claims),
        snapshot_hash=x.snapshot_hash,
        versions=x.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
    return Outcome(record=rec, new_form=new, diff=diff)


def review_record(
    *,
    record_id: str,
    site_id: str,
    day: dt.date,
    trigger: str,
    as_of: dt.datetime,
    snapshot_hash: str,
    versions: Versions,
    proposal_id: str,
    choice: str,
    reason: str,
    role: Role,
    new_event_id: str | None,
    prior_record_id: str | None,
) -> DecisionRecord:
    ev = (
        EvidenceRef(path="trigger", value=trigger),
        EvidenceRef(path="proposal.id", value=proposal_id),
        EvidenceRef(path="review.role", value=role.value),
        EvidenceRef(path="form.new_event_id", value=new_event_id),
    )
    text = {
        CONFIRMED: f"Confirmed by a {role.value}: proposal {proposal_id} applies as form {new_event_id}.",
        REJECTED: f"Rejected by a {role.value}: proposal {proposal_id} does not apply; the form stays held.",
        REFUSED: f"Refused: the review of proposal {proposal_id} cannot apply ({reason}).",
    }[choice]
    return DecisionRecord(
        record_id=record_id,
        prior_record_id=prior_record_id,
        node=Node.FORM_INTAKE,
        site_id=site_id,
        delivery_day=day,
        trigger=trigger,
        as_of=as_of,
        choice=choice,
        reason_codes=(reason,),
        evidence=ev,
        explanation=(Claim(text=text, evidence=(1, 2, 3)),),
        snapshot_hash=snapshot_hash,
        versions=versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
