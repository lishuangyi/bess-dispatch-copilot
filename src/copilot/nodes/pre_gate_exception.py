"""Pre-gate exception node (rules baseline): keep, re-plan, or hold and escalate.

Triggers, once a draft exists (before that, a change is simply picked up by the first solve):
  - an asset_status event of the site overlapping D (derate, stored-energy window), new, revised or retracted;
  - a notice adopted by notice triage (an asset_status limit from source notice_triage), or its withdrawal;
  - an operator policy form overlapping D;
  - a forecast revision after forecast readiness was final.

Inputs, all on the snapshot at the trigger (computed by the replay):
  keep       the current draft's plan re-checked by the independent validator on the new snapshot, against the
             limits the validator derives itself (the plan keeps its own forecast)
  candidate  a fresh solve on the new snapshot with the limits it imposes, on the forecast the readiness checks
             accept now (XGB if it passes them, else seasonal naive), validated
  free       the same solve without the limits, for the cost of the limits on the same snapshot
  issues     forms that do not apply by themselves (note, role, asset, basis): to escalate

Rules (pre_gate_exception/1):
  1. issues                       -> HOLD and escalate them; the current draft stays if it is still valid
  2. current plan still valid     -> REPLAN if the candidate is valid and gains > min_uplift_eur on the candidate's
                                     forecast, else KEEP (the same plan re-queued on the new snapshot: approval is
                                     needed again, since the snapshot changed; a rejected draft stays rejected)
  3. current plan no longer valid -> REPLAN with the candidate if it is valid, else HOLD and escalate
                                     (commitment undeliverable, timeout, infeasible, veto, no forecast); the invalid
                                     draft is withdrawn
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

KEEP, REPLAN, HOLD = "KEEP", "REPLAN", "HOLD"
SOLVE_REASON = {
    "timeout": "SOLVER_TIMEOUT",
    "infeasible": "SOLVER_INFEASIBLE",
    "commitment_undeliverable": "COMMITMENT_UNDELIVERABLE",
    "no_forecast": "NO_FORECAST",
    "no_targets": "NO_PLAN_TARGETS",
    "reserves_pending": "RESERVES_PENDING",
    "error": "SOLVER_ERROR",
}


@dataclass(frozen=True)
class Inputs:
    record_id: str
    site_id: str
    day: dt.date
    trigger: str
    as_of: dt.datetime
    snapshot_hash: str
    versions: Versions
    current_draft_id: str | None  # None: no draft yet (only issues are decided then)
    current_status: str | None
    current_plan: Plan | None
    keep_checks: tuple[Check, ...]
    keep_value_eur: float | None  # the current schedule valued on the candidate's forecast
    candidate_status: str
    candidate_detail: str
    candidate: Plan | None
    candidate_checks: tuple[Check, ...]
    free_objective_eur: float | None  # candidate solved without the limits, same snapshot and forecast
    limit_sources: tuple[str, ...]
    issues: tuple[tuple[str, str, str], ...]  # (event_id, reason, detail)
    min_uplift_eur: float
    owner: Role
    respond_by: dt.datetime
    new_draft_id: str  # the id a new draft would get
    expires_at: dt.datetime


@dataclass(frozen=True)
class Outcome:
    record: DecisionRecord
    queue_plan: Plan | None  # plan to queue as a new draft (KEEP: the current one; REPLAN: the candidate)
    withdraw: bool  # the current draft is no longer valid and leaves the queue


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def decide(x: Inputs) -> Outcome:
    keep_ok = x.current_plan is not None and all(c.passed for c in x.keep_checks)
    cand_ok = x.candidate is not None and x.candidate_status == "optimal" and all(c.passed for c in x.candidate_checks)
    uplift = (
        x.candidate.objective_da_eur - x.keep_value_eur
        if cand_ok and x.keep_value_eur is not None and x.candidate is not None
        else None
    )
    first_fail = next((c for c in x.keep_checks if not c.passed), None)
    cost = (
        x.free_objective_eur - x.candidate.objective_da_eur
        if cand_ok and x.free_objective_eur is not None and x.candidate is not None
        else None
    )

    ev = [
        EvidenceRef(path="trigger", value=x.trigger),  # 0
        EvidenceRef(path="approval_queue.current_draft", value=x.current_draft_id),  # 1
        EvidenceRef(path="approval_queue.current_status", value=x.current_status),  # 2
        EvidenceRef(path="validator.keep_failed", value=[c.name for c in x.keep_checks if not c.passed]),  # 3
        EvidenceRef(path="validator.keep_first_failure", value=first_fail.detail if first_fail else None),  # 4
        EvidenceRef(path="limits.sources", value=list(x.limit_sources)),  # 5
        EvidenceRef(path="solver.status", value=x.candidate_status),  # 6
        EvidenceRef(path="validator.candidate_failed", value=[c.name for c in x.candidate_checks if not c.passed]),
        EvidenceRef(
            path="candidate.objective_da_eur", value=x.candidate.objective_da_eur if x.candidate else None, unit="EUR"
        ),  # 8
        EvidenceRef(path="current.value_on_candidate_forecast_eur", value=x.keep_value_eur, unit="EUR"),  # 9
        EvidenceRef(path="rules.min_uplift_eur", value=x.min_uplift_eur, unit="EUR"),  # 10
        EvidenceRef(path="limits.cost_eur", value=cost, unit="EUR"),  # 11
        EvidenceRef(path="approval.expires_at", value=_iso(x.expires_at)),  # 12
        EvidenceRef(path="issues", value=[list(i) for i in x.issues]),  # 13
        EvidenceRef(path="escalation.owner", value=x.owner.value),  # 14
        EvidenceRef(path="escalation.respond_by", value=_iso(x.respond_by)),  # 15
        EvidenceRef(path="candidate.forecast_source", value=x.candidate.forecast_source if x.candidate else None),
    ]
    options = (
        OptionEvaluated(option_id="keep", checks=x.keep_checks, objective_eur=x.keep_value_eur),
        OptionEvaluated(
            option_id="replan",
            checks=x.candidate_checks,
            objective_eur=x.candidate.objective_da_eur if x.candidate else None,
        ),
        OptionEvaluated(option_id="hold"),
    )
    claims: list[Claim] = []
    plan: Plan | None = None
    withdraw = False
    escalation = None
    if x.issues:
        choice, reasons = HOLD, tuple(dict.fromkeys(i[1] for i in x.issues))
        claims.append(
            Claim(text=f"Hold: {len(x.issues)} operator input(s) cannot apply without review.", evidence=(13,))
        )
        withdraw = x.current_plan is not None and not keep_ok
    elif keep_ok and cand_ok and uplift is not None and uplift > x.min_uplift_eur:
        choice, reasons, plan = REPLAN, ("UPLIFT_ABOVE_THRESHOLD",), x.candidate
        claims.append(
            Claim(
                text=f"Replan: the current plan is still valid, but a new plan gains {uplift:.2f} EUR on the "
                f"{x.candidate.forecast_source} forecast (threshold {x.min_uplift_eur:.2f} EUR).",  # type: ignore[union-attr]
                evidence=(3, 8, 9, 10, 16),
            )
        )
    elif keep_ok:
        choice, reasons = KEEP, ("PLAN_STILL_VALID",)
        if x.current_status != "rejected":
            plan = x.current_plan
        gain = f"{uplift:.2f} EUR, below the {x.min_uplift_eur:.2f} EUR threshold" if uplift is not None else "n/a"
        claims.append(
            Claim(
                text=f"Keep: plan {x.current_plan.plan_id} passes every validator check on the new snapshot "
                f"(re-planning would gain {gain}).",
                evidence=(3, 8, 9, 10),
            )
        )
    elif cand_ok:
        choice, reasons, plan, withdraw = REPLAN, ("PLAN_INVALID",), x.candidate, True
        claims.append(
            Claim(
                text=f"Replan: the current plan fails {first_fail.name} on the new snapshot ({first_fail.detail}).",  # type: ignore[union-attr]
                evidence=(3, 4, 5),
            )
        )
    else:
        withdraw = True
        code = (
            "VALIDATOR_VETO"
            if x.candidate_status == "optimal"
            else SOLVE_REASON.get(x.candidate_status, "SOLVER_ERROR")
        )
        choice, reasons = HOLD, ("PLAN_INVALID", code)
        claims.append(
            Claim(
                text=f"Hold: the current plan fails {first_fail.name if first_fail else 'validation'} on the new "
                f"snapshot and no valid new plan exists (solver: {x.candidate_status}).",
                evidence=(3, 4, 6, 7),
            )
        )
    if plan is not None:
        claims.append(
            Claim(
                text=f"Plan {plan.plan_id} is queued as draft {x.new_draft_id}; it needs approval before "
                f"{_iso(x.expires_at)}.",
                evidence=(12,),
            )
        )
        if choice == REPLAN and cost is not None and x.limit_sources:
            claims.append(
                Claim(
                    text=f"The limits cost {cost:.2f} EUR of forecast-valued revenue (re-solved on the same snapshot "
                    "without them).",
                    evidence=(5, 11),
                )
            )
    if choice == HOLD:
        escalation = Escalation(fields=("draft_plan",), owner=x.owner, respond_by=x.respond_by)
        claims.append(
            Claim(text=f"Escalated to the {x.owner.value}; answer needed by {_iso(x.respond_by)}.", evidence=(14, 15))
        )
        if withdraw:
            claims.append(Claim(text=f"Draft {x.current_draft_id} is withdrawn.", evidence=(1, 2)))
    rec = DecisionRecord(
        record_id=x.record_id,
        node=Node.PRE_GATE_EXCEPTION,
        site_id=x.site_id,
        delivery_day=x.day,
        trigger=x.trigger,
        as_of=x.as_of,
        draft_id=x.current_draft_id,
        options=options,
        choice=choice,
        reason_codes=reasons,
        escalation=escalation,
        evidence=tuple(ev),
        explanation=tuple(claims),
        snapshot_hash=x.snapshot_hash,
        plan_hash=plan.sha256 if plan is not None else None,
        versions=x.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
    return Outcome(record=rec, queue_plan=plan, withdraw=withdraw)
