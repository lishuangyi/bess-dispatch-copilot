"""Draft-approval node (rules, no model): the approval queue's records.

A draft is a validated plan bound to the snapshot it was validated on. The queue holds at most one current draft.
Every change of state is a new record that names the record it follows (`prior_record_id`); nothing is rewritten.

  QUEUE      a solved plan passed the independent validator; approval pending (role, expiry = DA gate, and the
             plan hash and snapshot hash the approval will bind)
  BLOCK      no draft: the solver did not return a plan, or the validator vetoed it; escalated
  APPROVE    a human in an allowed role approved the current pending draft
  REJECT     a human rejected it
  REFUSE     an approval action that cannot apply: unknown, superseded, expired or already decided draft, a role
             that may not approve, or a plan or snapshot hash that differs from the draft's
  SUPERSEDE  a newer draft replaced this one; its approval, if any, is void
  WITHDRAW   the pre-gate exception node found the draft no longer valid and no replacement; it leaves the queue
  REMIND     at the reminder deadline the current draft is still pending; escalated to the approver role
  EXPIRE     the DA gate passed with the draft still pending
  FREEZE     at the gate: the approved current draft, re-validated on the gate snapshot, is the day-ahead bid
  NO_BID     at the gate: nothing to freeze (no draft, pending, rejected, blocked, or invalid at the gate)

The agent cannot approve: approvals come only from approval_action events, which humans write.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from copilot.plan import Plan
from copilot.schemas import (
    Approval,
    ApprovalStatus,
    Check,
    Claim,
    DecisionRecord,
    Escalation,
    EvidenceRef,
    Node,
    OptionEvaluated,
    Role,
    Versions,
)

QUEUE, BLOCK, APPROVE, REJECT, REFUSE = "QUEUE", "BLOCK", "APPROVE", "REJECT", "REFUSE"
SUPERSEDE, REMIND, EXPIRE, FREEZE, NO_BID = "SUPERSEDE", "REMIND", "EXPIRE", "FREEZE", "NO_BID"
WITHDRAW = "WITHDRAW"
GATE_CHOICES = (FREEZE, NO_BID)

SOLVE_REASON = {
    "timeout": "SOLVER_TIMEOUT",
    "infeasible": "SOLVER_INFEASIBLE",
    "commitment_undeliverable": "COMMITMENT_UNDELIVERABLE",
    "no_forecast": "NO_FORECAST",
    "no_targets": "NO_PLAN_TARGETS",
    "error": "SOLVER_ERROR",
}


@dataclass(frozen=True)
class Base:
    """Fields every record of this node shares."""

    record_id: str
    site_id: str
    day: dt.date
    trigger: str
    as_of: dt.datetime
    snapshot_hash: str
    versions: Versions

    def record(self, **kw) -> DecisionRecord:
        return DecisionRecord(
            record_id=self.record_id,
            node=Node.DRAFT_APPROVAL,
            site_id=self.site_id,
            delivery_day=self.day,
            trigger=self.trigger,
            as_of=self.as_of,
            snapshot_hash=self.snapshot_hash,
            versions=self.versions,
            **kw,
        )


@dataclass
class Draft:
    """Queue state of one draft (the replay's working memory; the log is the record of it)."""

    draft_id: str
    record_id: str  # the QUEUE record
    plan: Plan
    snapshot_hash: str
    role: Role
    expires_at: dt.datetime
    status: str = "pending"  # pending | approved | rejected | superseded | withdrawn | expired
    decided_record: str | None = None  # the APPROVE / REJECT record


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def queue(b: Base, draft: Draft, checks: tuple[Check, ...], readiness_id: str | None) -> DecisionRecord:
    p = draft.plan
    ev = (
        EvidenceRef(path="plan.plan_id", value=p.plan_id),
        EvidenceRef(path="plan.forecast_source", value=p.forecast_source),
        EvidenceRef(path="plan.objective_da_eur", value=p.objective_da_eur, unit="EUR"),
        EvidenceRef(path="validator.checks_passed", value=sum(c.passed for c in checks)),
        EvidenceRef(path="log:forecast_readiness", value=readiness_id),
        EvidenceRef(path="approval.expires_at", value=_iso(draft.expires_at)),
        EvidenceRef(path="approval.role", value=draft.role.value),
        EvidenceRef(path="validator.checks_total", value=len(checks)),
    )
    return b.record(
        draft_id=draft.draft_id,
        options=(
            OptionEvaluated(option_id="queue", checks=checks, objective_eur=p.objective_da_eur),
            OptionEvaluated(option_id="block"),
        ),
        choice=QUEUE,
        evidence=ev,
        explanation=(
            Claim(
                text=f"Draft {draft.draft_id} queued: plan {p.plan_id} on the {p.forecast_source} forecast, "
                f"forecast-valued day-ahead revenue {p.objective_da_eur:.2f} EUR.",
                evidence=(0, 1, 2, 4),
            ),
            Claim(text=f"The independent validator passed all {len(checks)} checks.", evidence=(3, 7)),
            Claim(
                text=f"A {draft.role.value} must approve it before {_iso(draft.expires_at)} (the DA gate).",
                evidence=(5, 6),
            ),
        ),
        plan_hash=p.sha256,
        approval=Approval(
            status=ApprovalStatus.PENDING,
            role=draft.role,
            expires_at=draft.expires_at,
            plan_hash=p.sha256,
            snapshot_hash=draft.snapshot_hash,
        ),
    )


def block(
    b: Base,
    solve_status: str,
    detail: str,
    plan: Plan | None,
    checks: tuple[Check, ...],
    readiness_id: str | None,
    owner: Role,
    respond_by: dt.datetime,
) -> DecisionRecord:
    failed = tuple(c.name for c in checks if not c.passed)
    reason = "VALIDATOR_VETO" if solve_status == "optimal" else SOLVE_REASON.get(solve_status, "SOLVER_ERROR")
    ev = (
        EvidenceRef(path="solver.status", value=solve_status),
        EvidenceRef(path="solver.detail", value=detail[:200]),
        EvidenceRef(path="validator.failed", value=list(failed)),
        EvidenceRef(path="log:forecast_readiness", value=readiness_id),
        EvidenceRef(path="escalation.owner", value=owner.value),
        EvidenceRef(path="escalation.respond_by", value=_iso(respond_by)),
    )
    what = f"the validator vetoed plan {plan.plan_id} ({', '.join(failed)})" if failed else f"solver: {solve_status}"
    return b.record(
        options=(
            OptionEvaluated(option_id="queue", checks=checks, objective_eur=plan.objective_da_eur if plan else None),
            OptionEvaluated(option_id="block"),
        ),
        choice=BLOCK,
        reason_codes=(reason,),
        escalation=Escalation(fields=("draft_plan",), owner=owner, respond_by=respond_by),
        evidence=ev,
        explanation=(
            Claim(text=f"No draft can be queued: {what}.", evidence=(0, 1, 2, 3)),
            Claim(
                text=f"Escalated to the {owner.value}; answer needed by {_iso(respond_by)}.",
                evidence=(4, 5),
            ),
        ),
        plan_hash=plan.sha256 if plan else None,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )


def action(b: Base, draft: Draft, event_id: str, approve: bool, role: Role) -> DecisionRecord:
    """APPROVE or REJECT; `b.snapshot_hash` must be the draft's (the approval binds it)."""
    status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    ev = (
        EvidenceRef(path="event:approval_action", value=event_id),
        EvidenceRef(path="approval.role", value=role.value),
        EvidenceRef(path="plan.plan_id", value=draft.plan.plan_id),
        EvidenceRef(path="approval.snapshot_hash", value=draft.snapshot_hash),
    )
    verb = "approved" if approve else "rejected"
    return b.record(
        prior_record_id=draft.record_id,
        draft_id=draft.draft_id,
        choice=APPROVE if approve else REJECT,
        evidence=ev,
        explanation=(
            Claim(
                text=f"The {role.value} {verb} draft {draft.draft_id} (plan {draft.plan.plan_id}).",
                evidence=(0, 1, 2),
            ),
            Claim(text="The decision binds the plan hash and the snapshot the draft was validated on.", evidence=(3,)),
        ),
        plan_hash=draft.plan.sha256,
        approval=Approval(
            status=status,
            role=role,
            expires_at=draft.expires_at,
            decided_at=b.as_of,
            plan_hash=draft.plan.sha256,
            snapshot_hash=draft.snapshot_hash,
        ),
    )


def refuse(b: Base, draft_id: str, draft: Draft | None, event_id: str, reason: str, detail: str) -> DecisionRecord:
    ev = (
        EvidenceRef(path="event:approval_action", value=event_id),
        EvidenceRef(path="approval_queue.draft_status", value=draft.status if draft else None),
        EvidenceRef(path="approval_action.detail", value=detail[:200]),
    )
    return b.record(
        prior_record_id=draft.record_id if draft else None,
        draft_id=draft_id,
        choice=REFUSE,
        reason_codes=(reason,),
        evidence=ev,
        explanation=(Claim(text=f"Approval action on draft {draft_id} not applied: {detail}.", evidence=(0, 1, 2)),),
        plan_hash=draft.plan.sha256 if draft else None,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )


def supersede(b: Base, old: Draft, new_draft_id: str) -> DecisionRecord:
    ev = (
        EvidenceRef(path="approval_queue.superseded_by", value=new_draft_id),
        EvidenceRef(path="approval_queue.previous_status", value=old.status),
    )
    return b.record(
        prior_record_id=old.decided_record or old.record_id,
        draft_id=old.draft_id,
        choice=SUPERSEDE,
        evidence=ev,
        explanation=(
            Claim(
                text=f"Draft {old.draft_id} ({old.status}) is replaced by {new_draft_id}; its approval, if any, "
                "no longer applies.",
                evidence=(0, 1),
            ),
        ),
        plan_hash=old.plan.sha256,
        approval=Approval(
            status=ApprovalStatus.SUPERSEDED,
            role=old.role,
            expires_at=old.expires_at,
            plan_hash=old.plan.sha256,
            snapshot_hash=old.snapshot_hash,
        ),
    )


def withdraw(b: Base, draft: Draft, exception_record: str) -> DecisionRecord:
    ev = (
        EvidenceRef(path="log:pre_gate_exception", value=exception_record),
        EvidenceRef(path="approval_queue.previous_status", value=draft.status),
    )
    return b.record(
        prior_record_id=draft.decided_record or draft.record_id,
        draft_id=draft.draft_id,
        choice=WITHDRAW,
        reason_codes=("PLAN_INVALID",),
        evidence=ev,
        explanation=(
            Claim(
                text=f"Draft {draft.draft_id} ({draft.status}) is withdrawn: it is no longer valid and no "
                "replacement could be queued.",
                evidence=(0, 1),
            ),
        ),
        plan_hash=draft.plan.sha256,
        approval=Approval(
            status=ApprovalStatus.WITHDRAWN,
            role=draft.role,
            expires_at=draft.expires_at,
            plan_hash=draft.plan.sha256,
            snapshot_hash=draft.snapshot_hash,
        ),
    )


def remind(b: Base, draft: Draft) -> DecisionRecord:
    ev = (
        EvidenceRef(path="approval_queue.current_draft", value=draft.draft_id),
        EvidenceRef(path="approval.status", value=draft.status),
        EvidenceRef(path="approval.expires_at", value=_iso(draft.expires_at)),
        EvidenceRef(path="escalation.owner", value=draft.role.value),
    )
    return b.record(
        prior_record_id=draft.record_id,
        draft_id=draft.draft_id,
        choice=REMIND,
        reason_codes=("DRAFT_PENDING",),
        escalation=Escalation(fields=(f"approval:{draft.draft_id}",), owner=draft.role, respond_by=draft.expires_at),
        evidence=ev,
        explanation=(
            Claim(
                text=f"Draft {draft.draft_id} is still pending; without approval by {_iso(draft.expires_at)} "
                "no day-ahead bid is submitted.",
                evidence=(0, 1, 2),
            ),
            Claim(text=f"Reminder sent to the {draft.role.value}.", evidence=(3,)),
        ),
        plan_hash=draft.plan.sha256,
        approval=Approval(
            status=ApprovalStatus.PENDING,
            role=draft.role,
            expires_at=draft.expires_at,
            plan_hash=draft.plan.sha256,
            snapshot_hash=draft.snapshot_hash,
        ),
    )


def expire(b: Base, draft: Draft) -> DecisionRecord:
    return b.record(
        prior_record_id=draft.record_id,
        draft_id=draft.draft_id,
        choice=EXPIRE,
        reason_codes=("DRAFT_NOT_APPROVED",),
        evidence=(EvidenceRef(path="approval.expires_at", value=_iso(draft.expires_at)),),
        explanation=(Claim(text=f"Draft {draft.draft_id} expired at the DA gate unapproved.", evidence=(0,)),),
        plan_hash=draft.plan.sha256,
        approval=Approval(
            status=ApprovalStatus.EXPIRED,
            role=draft.role,
            expires_at=draft.expires_at,
            plan_hash=draft.plan.sha256,
            snapshot_hash=draft.snapshot_hash,
        ),
    )


def freeze(b: Base, draft: Draft, checks: tuple[Check, ...]) -> DecisionRecord:
    p = draft.plan
    ev = (
        EvidenceRef(path="approval_queue.current_draft", value=draft.draft_id),
        EvidenceRef(path="log:draft_approval.approve", value=draft.decided_record),
        EvidenceRef(path="plan.plan_id", value=p.plan_id),
        EvidenceRef(path="validator.gate_checks_passed", value=sum(c.passed for c in checks)),
        EvidenceRef(path="plan.objective_da_eur", value=p.objective_da_eur, unit="EUR"),
    )
    return b.record(
        prior_record_id=draft.decided_record,
        draft_id=draft.draft_id,
        options=(
            OptionEvaluated(option_id="freeze_approved_draft", checks=checks),
            OptionEvaluated(option_id="no_bid"),
        ),
        choice=FREEZE,
        evidence=ev,
        explanation=(
            Claim(
                text=f"Gate closed: approved draft {draft.draft_id} (plan {p.plan_id}) is frozen as the day-ahead bid.",
                evidence=(0, 1, 2),
            ),
            Claim(
                text=f"It passed all {len(checks)} validator checks again on the gate snapshot; forecast-valued "
                f"day-ahead revenue {p.objective_da_eur:.2f} EUR.",
                evidence=(3, 4),
            ),
        ),
        plan_hash=p.sha256,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )


NO_BID_TEXT = {
    "NO_DRAFT": "no draft was queued",
    "DRAFT_NOT_APPROVED": "the current draft was not approved in time",
    "DRAFT_REJECTED": "the current draft was rejected",
    "DRAFT_BLOCKED": "no draft could be queued (blocked)",
    "DRAFT_WITHDRAWN": "the draft was withdrawn as no longer valid, with no replacement",
    "APPROVED_PLAN_INVALID_AT_GATE": "the approved plan failed the validator on the gate snapshot",
}


def no_bid(
    b: Base, reason: str, draft: Draft | None, readiness: DecisionRecord | None, checks: tuple[Check, ...] = ()
) -> DecisionRecord:
    ev = (
        EvidenceRef(path="approval_queue.current_draft", value=draft.draft_id if draft else None),
        EvidenceRef(path="approval_queue.draft_status", value=draft.status if draft else None),
        EvidenceRef(path="log:forecast_readiness", value=readiness.record_id if readiness else None),
        EvidenceRef(path="log:forecast_readiness.choice", value=readiness.choice if readiness else None),
        EvidenceRef(path="validator.gate_failed", value=[c.name for c in checks if not c.passed]),
    )
    return b.record(
        prior_record_id=draft.decided_record or draft.record_id if draft else None,
        draft_id=draft.draft_id if draft else None,
        options=(
            OptionEvaluated(option_id="freeze_approved_draft", checks=checks),
            OptionEvaluated(option_id="no_bid"),
        ),
        choice=NO_BID,
        reason_codes=(reason,),
        evidence=ev,
        explanation=(
            Claim(text=f"Gate closed with no bid: {NO_BID_TEXT[reason]}.", evidence=(0, 1, 4)),
            Claim(
                text=f"Forecast readiness decision at the gate: {readiness.choice if readiness else 'none'}.",
                evidence=(2, 3),
            ),
        ),
        plan_hash=draft.plan.sha256 if draft else None,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
