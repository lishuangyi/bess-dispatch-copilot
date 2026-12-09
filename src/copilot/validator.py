"""Independent plan validator: recomputes a draft from its powers and vetoes it if any rule fails.

Independence is the point. This module must not import the solver (copilot.solver), the bess MILP (bess.milp),
bess's market formulations (bess.core.markets), bess.planning or scipy; a test enforces it. The battery comes from
the vendored YAML as plain numbers, the reserve rules from the validator settings (restated from the
PQ-Bedingungen), the delivery slots and FCR blocks from the local calendar via zoneinfo. It trusts nothing the plan
says about itself: the stored-energy path, the objective and the limits are all recomputed or re-derived from the
snapshot.

Rules (P = rated power, E = capacity, P_VL = P / fcr_power_factor, y = FCR share of P_VL, c+ / c- = accepted aFRR MW,
h_band = FCR band hours of the delivery day, h_e = aFRR energy hours, eta = one-way efficiencies):
  power        0 <= p_ch, p_dis <= available power; never both in one slot
  occupancy    p_dis + c+ + y P <= available power;  p_ch + c- + y P <= available power   (y P = y P_VL x 1.25)
  energy       e[t+1] = e[t] + eta_ch p_ch dt - p_dis dt / eta_dis, from the plan's start level
  bounds       e_min <= e <= e_max at every point; operator limits at the end of each slot
  reserve band at both ends of every slot in a block with reserves:
               e >= e_min + c+ h_e / eta_dis + y max(0, P_VL h_band - e_min)
               e <= e_max - c- h_e eta_ch   - y max(0, e_max - (E - P_VL h_band))
  cycles       stored charge (eta_ch sum p_ch dt) and discharge (sum p_dis dt) both reported; the battery's basis
               must stay within max_cycles x E, and any operator cap within its own basis
  inputs       slots are exactly the delivery day's; forecast, commitments and start / end levels equal the
               snapshot's; the objective equals sum price (p_dis - p_ch) dt - c_deg sum p_dis dt
"""

from __future__ import annotations

import datetime as dt
import math
from zoneinfo import ZoneInfo

import numpy as np

from copilot.hashing import sha256_obj
from copilot.plan import Plan
from copilot.schemas import Check, Frozen
from copilot.settings import ValidatorRules

ZONE = ZoneInfo("Europe/Berlin")
BATTERY_KEYS = (
    "p_max_mw",
    "e_max_mwh",
    "eta_ch",
    "eta_dis",
    "soc_min",
    "soc_max",
    "c_deg_eur_per_mwh",
    "max_cycles_per_day",
    "cycle_basis",
)


class ValidationResult(Frozen):
    passed: bool
    plan_hash: str
    rules: str
    checks: tuple[Check, ...]

    @property
    def failed(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.checks if not c.passed)


def day_slots(day: dt.date, dt_h: float) -> list[dt.datetime]:
    """UTC start of every delivery slot of the local day (23, 24 or 25 hours)."""
    start = dt.datetime.combine(day, dt.time(0), tzinfo=ZONE).astimezone(dt.UTC)
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tzinfo=ZONE).astimezone(dt.UTC)
    step = dt.timedelta(hours=dt_h)
    n = (end - start) / step
    if n != int(n):
        raise ValueError(f"{day} is not a whole number of {dt_h} h slots")
    return [start + k * step for k in range(int(n))]


def slot_blocks(starts: list[dt.datetime]) -> np.ndarray:
    """FCR / aFRR product block of every slot: local wall-clock hour // 4 (00-04 ... 20-24)."""
    return np.asarray([t.astimezone(ZONE).hour // 4 for t in starts], int)


def derive_limits(content, starts: list[dt.datetime], dt_h: float, form_roles=("asset_manager", "operator")) -> dict:
    """Limits the snapshot imposes, derived here without the solver's code (copilot.limits).

    Asset status events (the site's own systems) apply over their effective interval. An operator form applies only
    when it is for this site, from an allowed role and carries no note: power and stored-energy bounds over its own
    interval, a cycle cap for the whole day. A slot is limited when its interval [start, start + dt) overlaps the
    limit's. Several limits on a slot combine to the tightest."""
    n = len(starts)
    t0 = np.asarray([t.timestamp() for t in starts])
    t1 = t0 + dt_h * 3600.0
    caps, lo, hi = np.full(n, np.inf), np.full(n, -np.inf), np.full(n, np.inf)
    cyc: dict[str, float] = {}

    def hit(a: dt.datetime, b: dt.datetime | None) -> np.ndarray:
        return (t1 > a.timestamp()) & (t0 < (np.inf if b is None else b.timestamp()))

    for ve in content.events:
        e, p = ve.event, ve.event.payload
        kind = str(p.kind)
        if kind == "asset_status":
            m = hit(e.effective_at, e.effective_until)
            if p.available_mw is not None:
                caps[m] = np.minimum(caps[m], p.available_mw)
            if p.e_min_mwh is not None:
                lo[m] = np.maximum(lo[m], p.e_min_mwh)
            if p.e_max_mwh is not None:
                hi[m] = np.minimum(hi[m], p.e_max_mwh)
        elif kind == "policy_form":
            m = hit(p.effective_from, p.effective_until)
            if not m.any() or p.asset_id != content.site_id or str(p.submitted_by) not in form_roles or p.note:
                continue
            metric = str(p.metric)
            if metric == "available_power":
                caps[m] = np.minimum(caps[m], p.quantity)
            elif metric == "soc_min":
                lo[m] = np.maximum(lo[m], p.quantity)
            elif metric == "soc_max":
                hi[m] = np.minimum(hi[m], p.quantity)
            elif metric == "max_cycles" and p.basis in ("stored_charge", "discharge"):
                cyc[p.basis] = min(cyc.get(p.basis, np.inf), p.quantity)
    return {
        "caps_mw": None if np.isinf(caps).all() else caps,
        "e_min_mwh": None if np.isinf(lo).all() else lo,
        "e_max_mwh": None if np.isinf(hi).all() else hi,
        "cycles": cyc,  # basis -> cap (cycles/day)
    }


def _first(mask: np.ndarray, what: str) -> str:
    idx = np.flatnonzero(mask)
    return "" if idx.size == 0 else f"{idx.size} slot(s), first slot {int(idx[0])}: {what}"


def validate_plan(
    plan: Plan,
    content,
    battery: dict,
    rules: ValidatorRules,
    day_end: str = "plan_level",
    check_forecast: bool = True,
    form_roles: tuple[str, ...] = ("asset_manager", "operator"),
) -> ValidationResult:
    """Check `plan` against the snapshot `content`. Any failed check vetoes the plan.

    `check_forecast=False` re-checks a plan on a later snapshot (at the gate, or a plan kept after its forecast was
    revised): the schedule must still be feasible there, but it keeps the prices it was optimised against."""
    b = {k: battery.get(k) for k in BATTERY_KEYS}
    P, E = float(b["p_max_mw"]), float(b["e_max_mwh"])
    eta_ch, eta_dis = float(b["eta_ch"]), float(b["eta_dis"])
    e_lo, e_hi = float(b["soc_min"]) * E, float(b["soc_max"]) * E
    tm, te = rules.tol_mw, rules.tol_mwh
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append(Check(name=name, passed=bool(ok), detail=detail[:300]))

    dt_h = plan.dt_h
    pc = np.asarray([s.p_ch_mw for s in plan.slots], float)
    pd_ = np.asarray([s.p_dis_mw for s in plan.slots], float)
    price = np.asarray([s.price_forecast_eur_mwh for s in plan.slots], float)
    starts_plan = [s.delivery_start_utc for s in plan.slots]
    n = len(pc)

    # --- inputs: slots, forecast, commitments, levels
    finite = all(np.isfinite(a).all() for a in (pc, pd_, price)) and all(math.isfinite(v) for v in plan.e_mwh)
    add("values_finite", finite)
    expected = day_slots(plan.delivery_day, dt_h)
    same_slots = starts_plan == expected and plan.delivery_day == content.delivery_day
    add("day_slots", same_slots, "" if same_slots else f"plan has {n} slots, the day {len(expected)}")
    if not (finite and same_slots):
        return _result(plan, rules, checks)

    view = content.forecast if plan.forecast_source == "xgb" else content.naive
    if check_forecast:
        snap_rows = [(r.delivery_start_utc, r.forecast_eur_mwh) for r in view.rows]
        same_fc = (
            view.status == "ok"
            and view.model_id == plan.forecast_model_id
            and snap_rows == list(zip(starts_plan, price.tolist(), strict=True))
            and sha256_obj(view.rows) == plan.forecast_sha256
        )
        add("forecast_matches_snapshot", same_fc, "" if same_fc else f"{plan.forecast_source} forecast differs")

    com = {c.block: c for c in content.commitments}
    y, cp, cn = np.zeros(6), np.zeros(6), np.zeros(6)
    released, same_res = True, True
    for r in plan.reserves:
        c = com.get(r.block)
        if c is None or c.fcr_share is None or c.afrr_pos_mw is None or c.afrr_neg_mw is None:
            released = False
            continue
        y[r.block], cp[r.block], cn[r.block] = c.fcr_share, c.afrr_pos_mw, c.afrr_neg_mw  # the snapshot's values
        same_res &= (
            abs(r.fcr_share - c.fcr_share) <= tm
            and abs(r.afrr_pos_mw - c.afrr_pos_mw) <= tm
            and abs(r.afrr_neg_mw - c.afrr_neg_mw) <= tm
        )
    add(
        "reserves_match_commitments",
        released and same_res and sorted(com) == list(range(6)),
        "" if released else "commitments not released in the snapshot",
    )

    tg = content.targets
    ok_start = tg.e_start_mwh is not None and abs(plan.e_start_mwh - tg.e_start_mwh) <= te
    add("start_level", ok_start, f"plan {plan.e_start_mwh} MWh, snapshot {tg.e_start_mwh} MWh")

    # --- recomputed energy path
    e = np.concatenate([[plan.e_start_mwh], plan.e_start_mwh + np.cumsum((eta_ch * pc - pd_ / eta_dis) * dt_h)])
    same_path = len(plan.e_mwh) == n + 1 and np.allclose(e, plan.e_mwh, rtol=0, atol=te)
    add("energy_path", same_path, "" if same_path else "stored energy differs from the powers")
    if day_end == "plan_level":
        ok_end = tg.e_end_mwh is not None and plan.e_end_mwh is not None and abs(e[-1] - tg.e_end_mwh) <= te
        add("end_level", ok_end, f"ends at {e[-1]:.6f} MWh, snapshot level {tg.e_end_mwh} MWh")

    # --- limits
    lim = derive_limits(content, expected, dt_h, form_roles)
    caps = np.full(n, P) if lim["caps_mw"] is None else np.minimum(np.asarray(lim["caps_mw"], float), P)
    add(
        "power_bounds",
        not ((pc < -tm) | (pd_ < -tm) | (pc > caps + tm) | (pd_ > caps + tm)).any(),
        _first((pc > caps + tm) | (pd_ > caps + tm) | (pc < -tm) | (pd_ < -tm), "power outside [0, available]"),
    )
    both = (pc > tm) & (pd_ > tm)
    add("no_simultaneous", not both.any(), _first(both, "charges and discharges at once"))

    lo, hi = np.full(n + 1, e_lo), np.full(n + 1, e_hi)
    if lim["e_min_mwh"] is not None:
        lo[1:] = np.maximum(lo[1:], lim["e_min_mwh"])
    if lim["e_max_mwh"] is not None:
        hi[1:] = np.minimum(hi[1:], lim["e_max_mwh"])
    out = (e < lo - te) | (e > hi + te)
    add("energy_bounds", not out.any(), _first(out[1:] | out[:-1], "stored energy outside its bounds"))

    charge = float(eta_ch * pc.sum() * dt_h)
    discharge = float(pd_.sum() * dt_h)
    through = {"stored_charge": charge, "discharge": discharge}
    detail = f"stored charge {charge:.4f} MWh, discharge {discharge:.4f} MWh"
    ok_cyc = True
    if b["max_cycles_per_day"] is not None:
        ok_cyc &= through[b["cycle_basis"]] <= float(b["max_cycles_per_day"]) * E + te
    for basis, cap in lim["cycles"].items():
        ok_cyc &= through[basis] <= float(cap) * E + te
    add("cycle_limit", ok_cyc, detail)

    # --- reserves: power occupancy and stored-energy band
    blk = slot_blocks(expected)
    p_vl = P / rules.fcr_power_factor
    band = p_vl * rules.band_hours(plan.delivery_day)
    lo_gap, hi_gap = max(0.0, band - e_lo), max(0.0, e_hi - (E - band))
    occ_pos = pd_ + cp[blk] + y[blk] * P
    occ_neg = pc + cn[blk] + y[blk] * P
    bad = (occ_pos > caps + tm) | (occ_neg > caps + tm)
    add("reserve_power", not bad.any(), _first(bad, "energy trade plus committed reserve exceeds available power"))
    need_lo = e_lo + cp[blk] * rules.afrr_energy_h / eta_dis + y[blk] * lo_gap
    need_hi = e_hi - cn[blk] * rules.afrr_energy_h * eta_ch - y[blk] * hi_gap
    bad = (np.minimum(e[:-1], e[1:]) < need_lo - te) | (np.maximum(e[:-1], e[1:]) > need_hi + te)
    add("reserve_energy", not bad.any(), _first(bad, "stored energy leaves the reserve band"))

    # --- objective
    c_deg = float(b["c_deg_eur_per_mwh"] or 0.0)
    obj = float(np.sum(price * (pd_ - pc)) * dt_h - c_deg * discharge)
    add(
        "objective",
        abs(obj - plan.objective_da_eur) <= rules.tol_eur,
        f"recomputed {obj:.6f} EUR, plan {plan.objective_da_eur:.6f} EUR",
    )
    return _result(plan, rules, checks)


def _result(plan: Plan, rules: ValidatorRules, checks: list[Check]) -> ValidationResult:
    return ValidationResult(
        passed=all(c.passed for c in checks), plan_hash=plan.sha256, rules=rules.version, checks=tuple(checks)
    )
