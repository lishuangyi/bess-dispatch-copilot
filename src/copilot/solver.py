"""Draft solver: bess's stage-two day-ahead re-solve on an as-of snapshot.

bess plans a day in two stages (bess.planning.run_plan): at the reserve gates one MILP chooses the FCR share and the
aFRR offers; at the DA gate a second MILP re-solves the day-ahead schedule with the FCR share and the accepted aFRR
MW fixed. This module is that second stage, fed only from the snapshot: the forecast the readiness node chose, the
released commitments and the candidate plan's start and day-end levels. It builds the problem from bess's own
building blocks (LinearProgram, add_battery, the three markets) rather than calling solve_schedule, so that asset
and operator limits can be added as extra rows. Without limits the problem is exactly bess's.

Reserve revenue is a constant once the commitments are fixed, so the objective holds the forecast-valued day-ahead
revenue minus degradation only. A solve that hits the time limit is "timeout" even with an incumbent: unsolved is
not infeasible, and neither becomes a draft.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

import numpy as np
from bess.core import calendar as cal
from bess.core.config import Battery
from bess.core.contracts import DayContext
from bess.core.markets.afrr import AFRRMarket
from bess.core.markets.day_ahead import DayAheadMarket
from bess.core.markets.fcr import P_FACTOR, FCRMarket, band_hours
from bess.input.fcr import block_of_steps
from bess.milp.model import LinearProgram, add_battery, cycle_terms, energy_trajectory

from copilot.hashing import sha256_obj
from copilot.plan import BlockReserve, Limits, Plan, PlanSlot
from copilot.settings import SolverRules

Status = Literal[
    "optimal",
    "timeout",
    "infeasible",
    "commitment_undeliverable",
    "no_forecast",
    "reserves_pending",
    "no_targets",
    "error",
]
RELAX = 1 - 1e-6  # bess.planning: committed MW scaled by this when rounding makes a binding energy limit infeasible


@dataclass(frozen=True)
class SolveResult:
    status: Status
    plan: Plan | None = None
    detail: str = ""
    solve_time_s: float = 0.0  # wall time: reported in the trace, never hashed

    @property
    def ok(self) -> bool:
        return self.status == "optimal"


def load_battery(path) -> Battery:
    from copilot.settings import load_yaml

    return Battery(**{k: v for k, v in load_yaml(path).items() if k in Battery.__dataclass_fields__})


def forecast_prices(content, source: str) -> tuple[np.ndarray, list] | None:
    view = content.forecast if source == "xgb" else content.naive
    if view.status != "ok" or not view.rows or any(r.forecast_eur_mwh is None for r in view.rows):
        return None
    prices = np.asarray([r.forecast_eur_mwh for r in view.rows], float)
    if not np.isfinite(prices).all():
        return None
    return prices, [r.delivery_start_utc for r in view.rows]


def solve_plan(
    content, source: Literal["xgb", "naive"], battery: Battery, rules: SolverRules, limits: Limits | None = None
) -> SolveResult:
    """Solve the day-ahead draft for the snapshot `content` on the `source` forecast."""
    limits = limits or Limits()
    fc = forecast_prices(content, source)
    if fc is None:
        return SolveResult("no_forecast", detail=f"{source} forecast is not complete in the snapshot")
    prices, starts = fc
    view = content.forecast if source == "xgb" else content.naive
    com = content.commitments
    if len(com) != 6 or any(c.fcr_share is None or c.afrr_pos_mw is None or c.afrr_neg_mw is None for c in com):
        return SolveResult("reserves_pending", detail="FCR and aFRR commitments are not both released")
    e0, e_end = content.targets.e_start_mwh, content.targets.e_end_mwh
    if e0 is None or (rules.day_end == "plan_level" and e_end is None):
        return SolveResult("no_targets", detail="the candidate plan's start or day-end level is not visible")
    if rules.day_end == "free":
        e_end = None

    day, n = content.delivery_day, len(prices)
    dt_h = cal.RESOLUTION_HOURS[view.resolution]
    blk = block_of_steps(day, dt_h)
    if len(blk) != n:
        return SolveResult("error", detail=f"forecast has {n} slots, the day {len(blk)}")
    y = np.asarray([c.fcr_share for c in com], float)
    cp = np.asarray([c.afrr_pos_mw for c in com], float)
    cn = np.asarray([c.afrr_neg_mw for c in com], float)
    P = battery.p_max_mw
    caps = np.full(n, P) if limits.caps_mw is None else np.minimum(np.asarray(limits.caps_mw, float), P)
    for name, arr in (("caps_mw", limits.caps_mw), ("e_min_mwh", limits.e_min_mwh), ("e_max_mwh", limits.e_max_mwh)):
        if arr is not None and len(arr) != n:
            return SolveResult("error", detail=f"limits.{name} has {len(arr)} slots, the day {n}")
    occ_pos, occ_neg = cp[blk] + P * y[blk], cn[blk] + P * y[blk]
    short = np.flatnonzero((occ_pos > caps + 1e-9) | (occ_neg > caps + 1e-9))
    if short.size:
        return SolveResult(
            "commitment_undeliverable",
            detail=f"committed reserve exceeds the available power in {short.size} slots, first slot {int(short[0])}",
        )
    band_h = band_hours(day) + rules.fcr_margin_h
    p_vl = P / P_FACTOR

    def build(scale: float) -> LinearProgram:
        ctx = DayContext(n=n, dt_h=dt_h, prices=prices, battery=battery)
        lp = LinearProgram()
        add_battery(lp, ctx, e0, e_end)
        markets = [
            DayAheadMarket(),
            FCRMarket(blk, np.zeros(6), p_vl, y, band_h=band_h, split=True),
            AFRRMarket(blk, np.zeros(6), np.zeros(6), fixed_pos=cp * scale, fixed_neg=cn * scale),
        ]
        for m in markets:  # same order as bess.milp.model.solve_schedule
            m.add_variables(lp, ctx)
            m.add_occupancy_constraints(lp, ctx)
            m.add_revenue(lp, ctx)
        _add_limits(lp, limits, caps, blk, P, n, dt_h, battery)
        return lp

    t0 = time.perf_counter()
    relaxed = False
    res, _ = build(1.0).solve(time_limit=rules.time_limit_s, mip_rel_gap=rules.mip_rel_gap)
    if res.status == 2:  # bess: rounding of the committed MW at a binding energy limit
        res2, _ = build(RELAX).solve(time_limit=rules.time_limit_s, mip_rel_gap=rules.mip_rel_gap)
        if res2.status == 0:
            res, relaxed = res2, True
    took = time.perf_counter() - t0
    if res.status == 1:
        return SolveResult("timeout", detail=str(res.message), solve_time_s=took)
    if res.status == 2:
        return SolveResult("infeasible", detail=str(res.message), solve_time_s=took)
    if res.status != 0 or res.x is None:
        return SolveResult("error", detail=f"status {res.status}: {res.message}", solve_time_s=took)

    lp = build(1.0)  # block layout only (identical for both scales)
    x = res.x
    u = np.round(x[lp.blocks["u"]])
    p_ch = np.where(u > 0.5, np.clip(x[lp.blocks["p_ch"]], 0.0, None), 0.0)
    p_dis = np.where(u > 0.5, 0.0, np.clip(x[lp.blocks["p_dis"]], 0.0, None))
    p_ch, p_dis = np.round(p_ch, 9) + 0.0, np.round(p_dis, 9) + 0.0
    e = energy_trajectory(p_ch, p_dis, dt_h, battery, e0)
    objective = float(np.sum(prices * (p_dis - p_ch)) * dt_h - battery.c_deg_eur_per_mwh * np.sum(p_dis) * dt_h)
    plan = Plan(
        site_id=content.site_id,
        delivery_day=day,
        resolution=view.resolution,
        dt_h=dt_h,
        forecast_source=source,
        forecast_model_id=view.model_id,
        forecast_sha256=sha256_obj(view.rows),
        e_start_mwh=float(e0),
        e_end_mwh=None if e_end is None else float(e_end),
        reserves=tuple(
            BlockReserve(block=b, fcr_share=float(y[b]), afrr_pos_mw=float(cp[b]), afrr_neg_mw=float(cn[b]))
            for b in range(6)
        ),
        fcr_band_h=band_h,
        reserves_relaxed=relaxed,
        limits=limits,
        rules=rules.version,
        slots=tuple(
            PlanSlot(delivery_start_utc=t, price_forecast_eur_mwh=float(p), p_ch_mw=float(c), p_dis_mw=float(d))
            for t, p, c, d in zip(starts, prices, p_ch, p_dis, strict=True)
        ),
        e_mwh=tuple(float(v) for v in e),
        objective_da_eur=objective,
    )
    return SolveResult("optimal", plan=plan, solve_time_s=took)


def _add_limits(
    lp: LinearProgram, limits: Limits, caps: np.ndarray, blk, P: float, n: int, dt_h: float, battery: Battery
) -> None:
    """Rows for asset and operator limits; none when `limits` is empty (the problem is then exactly bess's)."""
    for t in np.flatnonzero(caps < P):
        b = int(blk[t])
        fcr = (lp.idx("y_fcr", b), P)
        lp.add_row([(lp.idx("p_dis", t), 1.0), (lp.idx("c_pos", b), 1.0), fcr], -np.inf, float(caps[t]))
        lp.add_row([(lp.idx("p_ch", t), 1.0), (lp.idx("c_neg", b), 1.0), fcr], -np.inf, float(caps[t]))
    for t in range(n):  # stored-energy limits at the end of each slot
        if limits.e_min_mwh is not None:
            lp.add_row([(lp.idx("e", t + 1), 1.0)], float(limits.e_min_mwh[t]), np.inf)
        if limits.e_max_mwh is not None:
            lp.add_row([(lp.idx("e", t + 1), 1.0)], -np.inf, float(limits.e_max_mwh[t]))
    if limits.max_cycles is not None:
        basis = limits.cycle_basis or battery.cycle_basis
        name, coef = cycle_terms(Battery(eta_ch=battery.eta_ch, cycle_basis=basis), dt_h)
        lp.add_row([(lp.idx(name, t), coef) for t in range(n)], -np.inf, limits.max_cycles * battery.e_max_mwh)
