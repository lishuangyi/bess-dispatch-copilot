"""The independent validator on every DA draft of the plant, and the simulated approval service.

The draft is converted to the copilot Plan and checked by copilot.validator.validate_plan (unchanged, no shared code
with the solver) against a snapshot holding the released commitments, the start level and the active limit events, from
which the validator derives the caps itself. The battery is the vendored site battery; an operating constraint the brain
chose (buffered SoC, cycle budget) tightens it.
"""

from __future__ import annotations

import datetime as dt
from functools import cache
from types import SimpleNamespace

import numpy as np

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
from copilot.validator import ValidationResult, day_slots, derive_limits, slot_blocks, validate_plan

CONSTRAINT_KEYS = ("soc_min", "soc_max", "max_cycles_per_day", "p_max_mw")
MODEL_ID = "bess-xgb-gate"


@cache
def _site() -> tuple[SiteSettings, dict]:
    s = SiteSettings.load()
    return s, load_yaml(s.battery_file)


class EnergyBook:
    """The energy stored at the start of each day, carried from the plans that were booked. The plant is never asked:
    its drafts are checked against this. Without the day before, a day starts at the battery's initial level."""

    def __init__(self):
        self._last: tuple[dt.date, float] | None = None  # the last booked day and the energy at its end

    def start(self, day: str) -> float:
        if self._last and self._last[0] == dt.date.fromisoformat(day) - dt.timedelta(days=1):
            return self._last[1]
        _, bat = _site()
        return float(bat["soc_init"] * bat["e_max_mwh"])

    def close(self, draft: dict) -> None:
        _, bat = _site()
        lo, hi = (float(bat[k] * bat["e_max_mwh"]) for k in ("soc_min", "soc_max"))
        self._last = dt.date.fromisoformat(draft["day"]), min(max(float(draft["e_mwh"][-1]), lo), hi)


def to_plan(
    draft: dict, commitments: dict | None = None, events: tuple = (), *, e_start_mwh: float
) -> tuple[Plan, SnapshotContent]:
    """The draft as a Plan, and the snapshot it is checked against. `e_start_mwh` is the energy the day starts with
    by the books (EnergyBook), not by the draft. `commitments` are the MW recorded at the
    gate or by the exchange (fcr_share, pos_mw, neg_mw per block); without them the draft's own are taken, which
    checks nothing."""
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
    com = commitments or {
        "fcr_share": draft["fcr_share"],
        "pos_mw": draft["afrr_pos_mw"],
        "neg_mw": draft["afrr_neg_mw"],
    }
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
            BlockCommitment(
                block=b,
                fcr_share=min(1.0, com["fcr_share"][b]),
                afrr_pos_mw=com["pos_mw"][b],
                afrr_neg_mw=com["neg_mw"][b],
            )
            for b in range(6)
        ),
        targets=PlanTargets(e_start_mwh=e_start_mwh),
        events=events,
    )
    return plan, content


def validate(
    draft: dict,
    limits: dict | None = None,
    commitments: dict | None = None,
    events: tuple = (),
    *,
    e_start_mwh: float,
) -> tuple[ValidationResult, str]:
    """Validate a draft against the site battery, tightened by the draft's operating constraint and by `limits`
    (phase 2's whole-day derate, {"p_max_mw": 0.6}); tightening only, never loosening. `events` are the visible limit
    events (VisibleEvent), `commitments` the recorded MW, `e_start_mwh` the start energy by the books (see to_plan)."""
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
    plan, content = to_plan(draft, commitments, events, e_start_mwh=e_start_mwh)
    return validate_plan(plan, content, bat, s.validator, day_end="free", check_forecast=True), plan.sha256


def recheck(draft: dict, **kw) -> tuple[ValidationResult, str]:
    """validate() for a recorded draft, taken by itself. The record does not hold the books, so the start energy is not
    checked here; the run did that (since orchestrator/4)."""
    return validate(draft, e_start_mwh=draft["e_start_mwh"], **kw)


def held_above_cap(day: str, dt_h: float, commitments: dict, events: tuple) -> dict:
    """Committed reserve above the available power, MW per slot, by direction and for the FCR share alone. The caps are
    those the validator derives from the events."""
    s, bat = _site()
    starts = day_slots(dt.date.fromisoformat(day), dt_h)
    p, blk = float(bat["p_max_mw"]), slot_blocks(starts)
    caps = derive_limits(SimpleNamespace(events=events, site_id=s.site_id), starts, dt_h)["caps_mw"]
    caps = np.full(len(starts), p) if caps is None else np.minimum(caps, p)
    fcr = np.asarray(commitments["fcr_share"], float)[blk] * p
    pos, neg = (np.asarray(commitments[k], float)[blk] for k in ("pos_mw", "neg_mw"))
    return {k: np.maximum(0.0, v - caps) for k, v in (("pos", fcr + pos), ("neg", fcr + neg), ("fcr", fcr))}


class SimulatedApprover:
    """Stands in for the human approver in unattended runs (labelled 'simulated' in every trace record).

    It approves a draft only if the validator passed exactly this plan hash under exactly this limit snapshot; anything
    else is refused. `holds` is asked again when the plan is frozen: an approval under an older snapshot is stale."""

    label = "simulated_approval/1"

    def __init__(self):
        self.passed: set[tuple[str, str]] = set()
        self.approved: set[tuple[str, str]] = set()

    def register(self, plan_hash: str, result: ValidationResult, snapshot_id: str = "") -> None:
        if result.passed:
            self.passed.add((plan_hash, snapshot_id))

    def approve(self, plan_hash: str, snapshot_id: str = "") -> bool:
        ok = (plan_hash, snapshot_id) in self.passed
        if ok:
            self.approved.add((plan_hash, snapshot_id))
        return ok

    def withdraw(self, plan_hash: str) -> None:
        self.passed = {k for k in self.passed if k[0] != plan_hash}
        self.approved = {k for k in self.approved if k[0] != plan_hash}

    def holds(self, plan_hash: str, snapshot_id: str = "") -> bool:
        return (plan_hash, snapshot_id) in self.approved
