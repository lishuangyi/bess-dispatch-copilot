"""Limits a snapshot imposes on the draft, for the solver: the site's asset status and accepted operator forms.

  asset_status  available_mw caps both directions in every slot overlapping the event's effective interval;
                e_min_mwh / e_max_mwh bound the stored energy at the end of those slots
  policy form   applies only if it is for this site, from an allowed role and without a note:
                available_power (MW) -> cap, soc_min / soc_max (MWh) -> stored-energy bound, as above over the
                form's effective interval; max_cycles (cycles/day on stored_charge or discharge) -> daily cap when
                the interval overlaps the day. Anything else is an issue to escalate, not a limit.

Several limits on one slot combine to the tightest. The validator derives the same limits with its own code
(copilot.validator.derive_limits); a test checks that the two agree.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from copilot.plan import Limits
from copilot.schemas import AssetStatusPayload, EventKind, Metric, PolicyForm
from copilot.settings import FormRules


@dataclass(frozen=True)
class LimitIssue:
    event_id: str
    reason: str  # FORM_HAS_NOTE | FORM_ROLE_NOT_ALLOWED | FORM_OTHER_ASSET | FORM_BASIS_UNSUPPORTED
    detail: str


def _overlap(starts: list[dt.datetime], dt_h: float, a: dt.datetime, b: dt.datetime | None) -> list[int]:
    step = dt.timedelta(hours=dt_h)
    return [k for k, t in enumerate(starts) if t < (b or dt.datetime.max.replace(tzinfo=dt.UTC)) and t + step > a]


def limits_from_snapshot(
    content, starts: list[dt.datetime], dt_h: float, forms: FormRules, p_max_mw: float, e_max_mwh: float
) -> tuple[Limits, tuple[LimitIssue, ...]]:
    """Per-slot limits (slots without one get the battery's own: rated power, 0 and the capacity) and the issues
    to escalate."""
    n = len(starts)
    caps: list[float | None] = [None] * n
    lo: list[float | None] = [None] * n
    hi: list[float | None] = [None] * n
    cycles: tuple[float, str] | None = None
    sources: list[str] = []
    issues: list[LimitIssue] = []

    def tighten(arr, idx, v, fn):
        for k in idx:
            arr[k] = v if arr[k] is None else fn(arr[k], v)

    for ve in content.events:
        e, p = ve.event, ve.event.payload
        if e.kind == EventKind.ASSET_STATUS:
            assert isinstance(p, AssetStatusPayload)
            idx = _overlap(starts, dt_h, e.effective_at, e.effective_until)
            if not idx:
                continue
            if p.available_mw is not None:
                tighten(caps, idx, p.available_mw, min)
            if p.e_min_mwh is not None:
                tighten(lo, idx, p.e_min_mwh, max)
            if p.e_max_mwh is not None:
                tighten(hi, idx, p.e_max_mwh, min)
            sources.append(ve.event_id)
        elif e.kind == EventKind.POLICY_FORM:
            assert isinstance(p, PolicyForm)
            idx = _overlap(starts, dt_h, p.effective_from, p.effective_until)
            if not idx:
                continue
            if p.asset_id != content.site_id:
                issues.append(LimitIssue(ve.event_id, "FORM_OTHER_ASSET", f"form for {p.asset_id}"))
                continue
            if p.submitted_by.value not in forms.limit_roles:
                issues.append(LimitIssue(ve.event_id, "FORM_ROLE_NOT_ALLOWED", f"submitted by {p.submitted_by.value}"))
                continue
            if p.note:
                issues.append(LimitIssue(ve.event_id, "FORM_HAS_NOTE", "a note needs human review before it applies"))
                continue
            if p.metric == Metric.AVAILABLE_POWER:
                tighten(caps, idx, p.quantity, min)
            elif p.metric == Metric.SOC_MIN:
                tighten(lo, idx, p.quantity, max)
            elif p.metric == Metric.SOC_MAX:
                tighten(hi, idx, p.quantity, min)
            elif p.metric == Metric.MAX_CYCLES:
                if p.basis not in ("stored_charge", "discharge"):
                    issues.append(LimitIssue(ve.event_id, "FORM_BASIS_UNSUPPORTED", f"basis {p.basis}"))
                    continue
                if cycles is not None and cycles[1] != p.basis:
                    issues.append(LimitIssue(ve.event_id, "FORM_BASIS_UNSUPPORTED", "two cycle caps on two bases"))
                    continue
                cycles = (p.quantity, p.basis) if cycles is None else (min(cycles[0], p.quantity), p.basis)
            sources.append(ve.event_id)

    def full(arr, default):
        return None if all(v is None for v in arr) else tuple(default if v is None else float(v) for v in arr)

    limits = Limits(
        caps_mw=full(caps, p_max_mw),
        e_min_mwh=full(lo, 0.0),
        e_max_mwh=full(hi, e_max_mwh),
        max_cycles=None if cycles is None else float(cycles[0]),
        cycle_basis=None if cycles is None else cycles[1],  # type: ignore[arg-type]
        sources=tuple(sources),
    )
    return limits, tuple(issues)
