"""Forecast-readiness node (rules baseline): use the XGB forecast, fall back to the seasonal-naive one, or hold.

Triggers: a processed forecast_issued event for D, and the forecast deadline (D-1 10:30) if nothing usable has been
decided yet. Before the deadline, no issued forecast means no decision yet.

XGB checks, all on the snapshot only:
  issued         a forecast_issued event for D has been processed
  computed       the forecaster produced a forecast on the job's information set
  fresh          the job's information set holds D-1's prices, complete (published D-2 13:00)
  complete       every delivery slot of D has a finite value
  rolling_error  gate-time backtest MAE <= max_mae_ratio x seasonal-naive MAE; not evaluable with too little
                 history, which passes (only demonstrated underperformance triggers a fallback)
Naive checks: computed, complete.

Choices: use_xgb if every XGB check passes; else fallback_naive if the naive forecast passes; else hold, which
escalates the missing forecast to the operator. Hold is not final: the next forecast event or the deadline
re-evaluates it as a new record linked to the previous one. use_xgb and fallback_naive are final for this node;
replacement forecasts after them belong to the pre-gate exception node.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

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
from copilot.settings import ReadinessRules
from copilot.snapshot import ForecastView, Snapshot

USE_XGB, FALLBACK, HOLD = "use_xgb", "fallback_naive", "hold"
FINAL = (USE_XGB, FALLBACK)
# evidence indices (see decide) that support each XGB check
CHECK_EVIDENCE = {"issued": (0,), "computed": (0,), "fresh": (1, 7), "complete": (2, 10), "rolling_error": (3, 4, 8, 9)}


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


REASON = {
    "issued": "FORECAST_LATE",
    "computed": "FORECAST_UNAVAILABLE",
    "fresh": "FORECAST_STALE",
    "complete": "FORECAST_INCOMPLETE",
    "rolling_error": "FORECAST_WORSE_THAN_NAIVE",
}


@dataclass(frozen=True)
class Context:
    record_id: str
    trigger: str
    at_deadline: bool  # the trigger is the forecast deadline (or later)
    snapshot: Snapshot
    prior: DecisionRecord | None  # this node's latest record for the day
    rules: ReadinessRules
    respond_by: dt.datetime
    versions: Versions


def _missing(v: ForecastView) -> int:
    return v.expected_slots - sum(r.forecast_eur_mwh is not None for r in v.rows)


def xgb_checks(s: Snapshot, rules: ReadinessRules) -> tuple[Check, ...]:
    c = s.content
    fc, q, day = c.forecast, c.quality, c.delivery_day
    issued = fc.status != "not_issued"
    computed = fc.status == "ok"
    fresh = issued and fc.last_published_day == day - dt.timedelta(days=1) and bool(fc.prev_day_complete)
    complete = computed and len(fc.rows) == fc.expected_slots and _missing(fc) == 0
    if q.status != "ok":
        err = Check(name="rolling_error", passed=True, detail=f"not evaluable: {len(q.scored_days)} scored days")
    else:
        ratio_ok = q.mae_xgb_eur_mwh <= rules.max_mae_ratio * q.mae_naive_eur_mwh
        err = Check(
            name="rolling_error",
            passed=ratio_ok,
            detail=f"MAE {q.mae_xgb_eur_mwh:.2f} vs naive {q.mae_naive_eur_mwh:.2f} EUR/MWh "
            f"over {len(q.scored_days)} days, limit x{rules.max_mae_ratio:.2f}",
        )
    return (
        Check(name="issued", passed=issued),
        Check(name="computed", passed=computed, detail=fc.reason or ""),
        Check(name="fresh", passed=fresh, detail=f"prices through {fc.last_published_day}"),
        Check(name="complete", passed=complete, detail=f"{_missing(fc)} of {fc.expected_slots} slots missing"),
        err,
    )


def naive_checks(s: Snapshot) -> tuple[Check, ...]:
    nv = s.content.naive
    ok = nv.status == "ok"
    return (
        Check(name="computed", passed=ok, detail=nv.reason or ""),
        Check(
            name="complete",
            passed=ok and len(nv.rows) == nv.expected_slots and _missing(nv) == 0,
            detail=f"{_missing(nv)} of {nv.expected_slots} slots missing",
        ),
    )


def decide(ctx: Context) -> DecisionRecord | None:
    if ctx.prior is not None and ctx.prior.choice in FINAL:
        return None
    s = ctx.snapshot
    c = s.content
    xc, nc = xgb_checks(s, ctx.rules), naive_checks(s)
    xgb_ok, naive_ok = all(k.passed for k in xc), all(k.passed for k in nc)
    issued = xc[0].passed
    if not issued and not ctx.at_deadline and ctx.prior is None:
        return None  # nothing to decide on yet
    # report the first broken link only: a forecast that was never issued is late, not also stale and incomplete
    failed = [k.name for k in xc if not k.passed]
    for gate in ("issued", "computed"):
        if gate in failed:
            failed = [gate]
            break
    if xgb_ok:
        choice, reasons = USE_XGB, ("XGB_READY",)
    elif naive_ok:
        choice, reasons = FALLBACK, tuple(REASON[f] for f in failed)
    else:
        choice, reasons = HOLD, (*(REASON[f] for f in failed), "NAIVE_UNAVAILABLE")

    fc, nv, q = c.forecast, c.naive, c.quality
    evidence = (
        EvidenceRef(path="forecast.status", value=fc.status),
        EvidenceRef(path="forecast.last_published_day", value=str(fc.last_published_day)),
        EvidenceRef(path="forecast.rows", value=_missing(fc) if fc.rows else fc.expected_slots, unit="slots missing"),
        EvidenceRef(path="quality.mae_xgb_eur_mwh", value=q.mae_xgb_eur_mwh, unit="EUR/MWh"),
        EvidenceRef(path="quality.mae_naive_eur_mwh", value=q.mae_naive_eur_mwh, unit="EUR/MWh"),
        EvidenceRef(path="naive.status", value=nv.status),
        EvidenceRef(path="naive.rows", value=_missing(nv) if nv.rows else nv.expected_slots, unit="slots missing"),
        EvidenceRef(path="forecast.prev_day_complete", value=fc.prev_day_complete),
        EvidenceRef(path="quality.scored_days", value=len(q.scored_days), unit="days"),
        EvidenceRef(path="rules.max_mae_ratio", value=ctx.rules.max_mae_ratio),
        EvidenceRef(path="forecast.expected_slots", value=fc.expected_slots, unit="slots"),
        EvidenceRef(path="escalation.owner", value=Role.OPERATOR.value if choice == HOLD else None),
        EvidenceRef(path="escalation.respond_by", value=_iso(ctx.respond_by) if choice == HOLD else None),
    )
    claims = _claims(choice, failed, fc, q, ctx)
    escalation = None
    if choice == HOLD:
        escalation = Escalation(fields=("price_forecast",), owner=Role.OPERATOR, respond_by=ctx.respond_by)
    return DecisionRecord(
        record_id=ctx.record_id,
        prior_record_id=ctx.prior.record_id if ctx.prior else None,
        node=Node.FORECAST_READINESS,
        site_id=c.site_id,
        delivery_day=c.delivery_day,
        trigger=ctx.trigger,
        as_of=c.as_of,
        options=(
            OptionEvaluated(option_id=USE_XGB, checks=xc),
            OptionEvaluated(option_id=FALLBACK, checks=nc),
            OptionEvaluated(option_id=HOLD),
        ),
        choice=choice,
        reason_codes=reasons,
        escalation=escalation,
        evidence=evidence,
        explanation=claims,
        snapshot_hash=s.sha256,
        versions=ctx.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )


def _claims(choice: str, failed: list[str], fc: ForecastView, q, ctx: Context) -> tuple[Claim, ...]:
    out = []
    if choice == USE_XGB:
        out.append(
            Claim(
                text=f"Use the XGB forecast: issued with prices through {fc.last_published_day}, "
                f"all {fc.expected_slots} slots present.",
                evidence=(0, 1, 2, 7, 10),
            )
        )
    else:
        out.append(
            Claim(
                text="The XGB forecast is not usable: " + ", ".join(REASON[f] for f in failed) + ".",
                evidence=tuple(sorted({i for f in failed for i in CHECK_EVIDENCE[f]})),
            )
        )
    if q.status == "ok":
        out.append(
            Claim(
                text=f"Rolling gate-time MAE {q.mae_xgb_eur_mwh:.1f} EUR/MWh against {q.mae_naive_eur_mwh:.1f} "
                f"EUR/MWh for the seasonal-naive forecast over {len(q.scored_days)} days "
                f"(limit x{ctx.rules.max_mae_ratio:.2f}).",
                evidence=(3, 4, 8, 9),
            )
        )
    if choice == FALLBACK:
        out.append(Claim(text="Use the seasonal-naive forecast instead; it covers every slot.", evidence=(5, 6)))
    if choice == HOLD:
        out.append(
            Claim(
                text="The seasonal-naive fallback is not usable either; the operator must supply a price forecast "
                f"by {_iso(ctx.respond_by)}.",
                evidence=(5, 6, 11, 12),
            )
        )
    return tuple(out)
