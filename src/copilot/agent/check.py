"""The independent validator on every DA draft of the plant, and the simulated approval service.

The draft is converted to the copilot Plan and checked by copilot.validator.validate_plan (unchanged, no shared code
with the solver) against a snapshot holding the released commitments and the start level. The battery is the vendored
site battery; an operating constraint the brain chose (buffered SoC, cycle budget) tightens it.
"""

from __future__ import annotations

import datetime as dt
from functools import cache

from copilot.hashing import sha256_obj
from copilot.plan import BlockReserve, Plan, PlanSlot
from copilot.settings import SiteSettings, load_yaml
from copilot.snapshot import (
    BlockCommitment,
    ForecastQuality,
    ForecastRow,
    ForecastView,
    PlanTargets,
    ReserveResults,
    SnapshotContent,
    Stage,
)
from copilot.validator import ValidationResult, validate_plan

CONSTRAINT_KEYS = ("soc_min", "soc_max", "max_cycles_per_day", "p_max_mw")
MODEL_ID = "bess-xgb-gate"


@cache
def _site() -> tuple[SiteSettings, dict]:
    s = SiteSettings.load()
    return s, load_yaml(s.battery_file)


def to_plan(draft: dict) -> tuple[Plan, SnapshotContent]:
    s, _ = _site()
    day = dt.date.fromisoformat(draft["day"])
    starts = [dt.datetime.fromtimestamp(ms / 1000, tz=dt.UTC) for ms in draft["starts_ms"]]
    rows = tuple(
        ForecastRow(delivery_start_utc=t, forecast_eur_mwh=f) for t, f in zip(starts, draft["forecast"], strict=True)
    )
    view = ForecastView(
        status="ok", model_id=MODEL_ID, resolution=draft["resolution"], expected_slots=len(rows), rows=rows
    )
    reserves = tuple(
        BlockReserve(
            block=b,
            fcr_share=min(1.0, draft["fcr_share"][b]),
            afrr_pos_mw=draft["afrr_pos_mw"][b],
            afrr_neg_mw=draft["afrr_neg_mw"][b],
        )
        for b in range(6)
    )
    dt_h, pc, pd_ = draft["dt_h"], draft["p_ch_mw"], draft["p_dis_mw"]
    plan = Plan(
        site_id=s.site_id,
        delivery_day=day,
        resolution=draft["resolution"],
        dt_h=dt_h,
        forecast_source="xgb",
        forecast_model_id=MODEL_ID,
        forecast_sha256=sha256_obj(rows),
        e_start_mwh=draft["e_start_mwh"],
        e_end_mwh=draft["e_mwh"][-1],
        reserves=reserves,
        fcr_band_h=draft["band_h"],
        reserves_relaxed=draft["reserves_relaxed"],
        rules=f"plant/{draft['posture']}",
        slots=tuple(
            PlanSlot(delivery_start_utc=t, price_forecast_eur_mwh=f, p_ch_mw=max(0.0, c), p_dis_mw=max(0.0, d))
            for t, f, c, d in zip(starts, draft["forecast"], pc, pd_, strict=True)
        ),
        e_mwh=tuple(draft["e_mwh"]),
        objective_da_eur=float(sum(f * (d - c) for f, c, d in zip(draft["forecast"], pc, pd_, strict=True)) * dt_h),
    )
    rel = ReserveResults(market="fcr", status="released")
    content = SnapshotContent(
        site_id=s.site_id,
        delivery_day=day,
        as_of=starts[0] - dt.timedelta(hours=12),
        stage=Stage.PRE_DA_GATE,
        forecast=view,
        naive=view,
        quality=ForecastQuality(status="insufficient_history", window_days=14),
        fcr_results=rel,
        afrr_results=ReserveResults(market="afrr", status="released"),
        commitments=tuple(
            BlockCommitment(block=r.block, fcr_share=r.fcr_share, afrr_pos_mw=r.afrr_pos_mw, afrr_neg_mw=r.afrr_neg_mw)
            for r in reserves
        ),
        targets=PlanTargets(e_start_mwh=draft["e_start_mwh"]),
        events=(),
    )
    return plan, content


def validate(draft: dict, limits: dict | None = None) -> tuple[ValidationResult, str]:
    """Validate a draft against the site battery, tightened by the draft's operating constraint and by `limits`
    (an asset event such as a derate, {"p_max_mw": 0.6}); tightening only, never loosening."""
    s, bat = _site()
    bat = dict(bat)
    tight = dict(draft["battery"])
    for k, v in (limits or {}).items():
        tight[k] = v if tight.get(k) is None else (max(tight[k], v) if k == "soc_min" else min(tight[k], v))
    for k in CONSTRAINT_KEYS:  # an operating constraint may only tighten the site battery
        v = tight.get(k)
        if v is None:
            continue
        if k == "soc_min":
            bat[k] = max(bat[k], v)
        elif k in ("soc_max", "p_max_mw"):
            bat[k] = min(bat[k], v)
        elif bat.get(k) is not None:
            bat[k] = min(bat[k], v)
    plan, content = to_plan(draft)
    return validate_plan(plan, content, bat, s.validator, day_end="free", check_forecast=True), plan.sha256


class SimulatedApprover:
    """Stands in for the human approver in unattended runs (labelled 'simulated' in every trace record).

    It approves a draft only if the validator passed exactly this plan hash; anything else is refused."""

    label = "simulated_approval/1"

    def __init__(self):
        self.passed: set[str] = set()

    def register(self, plan_hash: str, result: ValidationResult) -> None:
        if result.passed:
            self.passed.add(plan_hash)

    def approve(self, plan_hash: str) -> bool:
        return plan_hash in self.passed
