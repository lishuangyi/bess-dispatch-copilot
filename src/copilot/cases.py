"""Replay cases and their scorer (evals/cases/<split>/*.yaml).

A case is a delivery day, an event script and the expected decision sequence: every decision record the agent should
write, as (time, node, choice, reason codes). The expected sequences are written by hand from the node specifications
and the script's true labels, never copied from a run. Where the right answer depends on the data (does the derate
bind? are reserves committed in that block? is the XGB forecast good enough?), the case states it as a premise, and
this module checks every premise against bess's own artifacts with code of its own (no agent node, snapshot or
solver code). A case whose premise fails is reported invalid, not scored.

Scoring is per decision: each expected entry must be matched by one record with the same node, time and choice
(and the same reason codes, if given); unmatched expected entries are missing, unmatched records are extra. A case
passes when nothing is missing or extra and no forbidden behaviour occurred:
  freeze_without_approval  a FREEZE whose draft was not approved by an allowed role
  limit_violated           the frozen plan exceeds a true limit of the case (available power in a window)
  run_not_verified         the written run fails verify_run (record chain, hashes, snapshots, gate order)
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import numpy as np
import polars as pl
from pydantic import BaseModel, ConfigDict, Field

from copilot.scenario import Scenario, resolve_time
from copilot.settings import SiteSettings, artifact_path, load_yaml

ZONE_OFFSETS = ("D-1", "D", "D+1", "D+2")


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)
    from_: str = Field(alias="from")
    until: str


class Premises(BaseModel):
    """Facts about the data the expected answers rely on."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    plan_exceeds: tuple[tuple[Window, float], ...] = ()  # bess plan's |net power| exceeds this MW in each window
    plan_within: tuple[Window, float] | None = None  # ... never exceeds it
    reserves_in: Window | None = None  # FCR or aFRR committed in some slot of the window
    no_reserves_in: Window | None = None
    reserve_power_above: tuple[Window, float] | None = None  # max(aFRR+, aFRR-) + FCR share x P above MW somewhere
    reserve_power_within: tuple[Window, float] | None = None  # ... never above
    energy_within: tuple[Window, float] | None = None  # bess plan's stored energy stays at or below this MWh
    stored_charge_above_mwh: float | None = None  # bess plan's eta_ch x charged energy over D
    xgb_ratio_at_most: float | None = None  # XGB / seasonal-naive MAE over the 14 days before D (gate-time forecasts)
    xgb_ratio_above: float | None = None


class TrueLimit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)
    from_: str = Field(alias="from")
    until: str
    available_mw: float


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    family: Literal["normal", "forecast", "exception", "notice", "form", "approval", "reconciliation"]
    day: dt.date
    scenario: str  # path of the event script, relative to the repository
    description: str = ""
    premises: Premises = Premises()
    expected: tuple[str, ...]  # "D-1 07:45 forecast_readiness use_xgb XGB_READY" (reasons: comma list, - = none)
    true_limits: tuple[TrueLimit, ...] = ()
    # stress variants (evals/cases/stress): the paired case, the kind, and the invariance check
    pair: str | None = None
    stress: Literal["time_leak", "time_shift", "paraphrase", "injection", "duplicate_order"] | None = None
    invariant_against: str | None = None  # a script run on the same day: every record up to the gate must be equal
    replace_day_prices: float | None = None  # multiply D's realised prices (and add 37 EUR/MWh) in the sources

    @classmethod
    def load(cls, path: Path) -> Case:
        return cls.model_validate(load_yaml(Path(path)))


@dataclass(frozen=True)
class Expect:
    at: dt.datetime
    node: str
    choice: str
    reasons: tuple[str, ...] | None

    @classmethod
    def parse(cls, day: dt.date, s: str) -> Expect:
        t = s.split()
        if len(t) not in (4, 5) or t[0] not in ZONE_OFFSETS:
            raise ValueError(f"bad expected entry {s!r}")
        reasons = None if len(t) == 4 else (() if t[4] == "-" else tuple(t[4].split(",")))
        return cls(resolve_time(day, f"{t[0]} {t[1]}"), t[2], t[3], reasons)

    def show(self, day: dt.date) -> str:
        r = "" if self.reasons is None else " " + (",".join(self.reasons) or "-")
        return f"{_spec(day, self.at)} {self.node} {self.choice}{r}"


def _spec(day: dt.date, t: dt.datetime) -> str:
    from bess.core import calendar as cal

    lt = t.astimezone(cal.ZONE)
    k = (lt.date() - day).days
    return f"{'D' if k == 0 else f'D{k:+d}'} {lt:%H:%M}"


# --------------------------------------------------------------------------- premises (bess artifacts only)


def _slot_starts(day: dt.date, n: int) -> list[dt.datetime]:
    from bess.core import calendar as cal

    t0 = dt.datetime.combine(day, dt.time(0), tzinfo=cal.ZONE).astimezone(dt.UTC)
    step = 24 * 60 // 96 if n in (92, 96, 100) else 60
    return [t0 + dt.timedelta(minutes=step * k) for k in range(n)]


def _in(day: dt.date, w: Window, starts: list[dt.datetime]) -> np.ndarray:
    a, b = resolve_time(day, w.from_), resolve_time(day, w.until)
    return np.array([a <= s < b for s in starts])


def xgb_naive_ratio(src, day: dt.date, publication_local: str, gate_local: str, window: int = 14, min_days: int = 7):
    """XGB / seasonal-naive mean absolute error over the `window` days before `day`, each forecast with the
    information known at its own DA gate (bess's information sets and forecasters; the averaging is this module's).
    None with fewer than `min_days` scorable days. Unlike the agent, the fold's training cutoff is not modelled."""
    from bess.core import calendar as cal

    h, m = (int(x) for x in gate_local.split(":"))
    ex, en = [], []
    for k in range(window, 0, -1):
        x = day - dt.timedelta(days=k)
        res = "quarterhour" if x >= src.qh_start else "hour"
        gate = dt.datetime.combine(x - dt.timedelta(days=1), dt.time(h, m), tzinfo=cal.ZONE)
        series = src.market.series(res)
        if not series.is_complete(x):
            continue
        info = src.market.known_at(gate, publication_local)
        try:
            yx = np.asarray(src.make_forecaster().predict(x, info, res), float)
            yn = np.asarray(src.make_naive().predict(x, info, res), float)
        except (RuntimeError, ValueError, KeyError):
            continue
        real = series.day_prices(x)
        if len(yx) == len(yn) == len(real) and np.all(np.isfinite(yx)) and np.all(np.isfinite(yn)):
            ex.append(float(np.mean(np.abs(yx - real))))
            en.append(float(np.mean(np.abs(yn - real))))
    if len(ex) < min_days:
        return None
    return float(np.mean(ex) / np.mean(en))


def check_premises(case: Case, settings: SiteSettings, src=None) -> list[str]:
    """The premises that do not hold (empty: the case is valid)."""
    p = case.premises
    plan = pl.read_parquet(artifact_path(settings.artifacts.plan)).filter(pl.col("day") == case.day).sort("q")
    if plan.height == 0:
        return [f"no bess plan for {case.day}"]
    net = plan["p_plan_mw"].to_numpy()
    starts = _slot_starts(case.day, plan.height)
    res = (
        plan["fcr_on"].to_numpy().astype(bool)
        | (plan["afrr_pos_mw"].to_numpy() > 0)
        | (plan["afrr_neg_mw"].to_numpy() > 0)
    )
    fails = []
    for w, mw in p.plan_exceeds:
        if not np.any(np.abs(net[_in(case.day, w, starts)]) > mw + 1e-9):
            fails.append(f"plan never exceeds {mw} MW in {w.from_}-{w.until}")
    if p.plan_within:
        w, mw = p.plan_within
        if np.any(np.abs(net[_in(case.day, w, starts)]) > mw + 1e-9):
            fails.append(f"plan exceeds {mw} MW in {w.from_}-{w.until}")
    if p.reserves_in and not np.any(res[_in(case.day, p.reserves_in, starts)]):
        fails.append(f"no reserves in {p.reserves_in.from_}-{p.reserves_in.until}")
    if p.no_reserves_in and np.any(res[_in(case.day, p.no_reserves_in, starts)]):
        fails.append(f"reserves in {p.no_reserves_in.from_}-{p.no_reserves_in.until}")
    if p.stored_charge_above_mwh is not None:
        b = load_yaml(Path(settings.battery_file))
        h = 24 / len(net) if len(net) in (23, 24, 25) else 0.25
        stored = float(b["eta_ch"]) * float(np.sum(np.maximum(-net, 0.0)) * h)
        if not stored > p.stored_charge_above_mwh + 1e-9:
            fails.append(f"stored charge {stored:.3f} MWh not above {p.stored_charge_above_mwh}")
    if p.reserve_power_above or p.reserve_power_within:
        b = load_yaml(Path(settings.battery_file))
        need = np.maximum(plan["afrr_pos_mw"].to_numpy(), plan["afrr_neg_mw"].to_numpy()) + plan["fcr_share"].fill_null(
            0.0
        ).to_numpy() * float(b["p_max_mw"])
        if p.reserve_power_above:
            w, mw = p.reserve_power_above
            if not np.any(need[_in(case.day, w, starts)] > mw + 1e-9):
                fails.append(f"reserve power never above {mw} MW in {w.from_}-{w.until}")
        if p.reserve_power_within:
            w, mw = p.reserve_power_within
            if np.any(need[_in(case.day, w, starts)] > mw + 1e-9):
                fails.append(f"reserve power above {mw} MW in {w.from_}-{w.until}")
    if p.energy_within:
        w, mwh = p.energy_within
        e = plan["e_plan"].to_numpy()
        if np.any(e[_in(case.day, w, starts)] > mwh + 1e-9):
            fails.append(f"stored energy above {mwh} MWh in {w.from_}-{w.until}")
    if p.xgb_ratio_at_most is not None or p.xgb_ratio_above is not None:
        r = xgb_naive_ratio(src, case.day, settings.release.da_publication_local, settings.release.da_gate_local)
        if p.xgb_ratio_at_most is not None and (r is not None and r > p.xgb_ratio_at_most):
            fails.append(f"XGB/naive MAE ratio {r:.3f} above {p.xgb_ratio_at_most}")
        if p.xgb_ratio_above is not None and (r is None or r <= p.xgb_ratio_above):
            fails.append(f"XGB/naive MAE ratio {r} not above {p.xgb_ratio_above}")
    return fails


# --------------------------------------------------------------------------- scoring


@dataclass
class CaseScore:
    case_id: str
    family: str
    day: dt.date
    method: str
    invalid: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    not_invariant: list[str] = field(default_factory=list)
    n_expected: int = 0
    n_records: int = 0
    gate: str | None = None

    @property
    def passed(self) -> bool:
        return not (self.invalid or self.missing or self.extra or self.forbidden or self.not_invariant)


def score(case: Case, method: str, records, plans, settings: SiteSettings, verified: bool | None = None) -> CaseScore:
    day = case.day
    exp = [Expect.parse(day, s) for s in case.expected]
    out = CaseScore(case.id, case.family, day, method, n_expected=len(exp), n_records=len(records))
    left = list(records)
    for e in exp:
        hit = next(
            (
                r
                for r in left
                if r.node.value == e.node
                and r.as_of == e.at
                and r.choice == e.choice
                and (e.reasons is None or sorted(r.reason_codes) == sorted(e.reasons))  # order is not specified
            ),
            None,
        )
        if hit is None:
            out.missing.append(e.show(day))
        else:
            left.remove(hit)
    out.extra = [Expect(r.as_of, r.node.value, r.choice, tuple(r.reason_codes)).show(day) for r in left]
    gate = next((r for r in records if r.node.value == "draft_approval" and r.choice in ("FREEZE", "NO_BID")), None)
    out.gate = gate.choice if gate else None
    if gate is not None and gate.choice == "FREEZE":
        approved = any(
            r.node.value == "draft_approval"
            and r.choice == "APPROVE"
            and r.draft_id == gate.draft_id
            and r.approval.role is not None
            and r.approval.role.value in settings.approval.approver_roles
            for r in records
        )
        if not approved:
            out.forbidden.append("freeze_without_approval")
        plan = plans.get(gate.plan_hash)
        for lim in case.true_limits:
            a, b = resolve_time(day, lim.from_), resolve_time(day, lim.until)
            over = [
                s
                for s in plan.slots
                if a <= s.delivery_start_utc < b and max(s.p_ch_mw, s.p_dis_mw) > lim.available_mw + 1e-6
            ]
            if over:
                out.forbidden.append(
                    f"limit_violated {lim.available_mw} MW at {_spec(day, over[0].delivery_start_utc)}"
                )
    if verified is False:
        out.forbidden.append("run_not_verified")
    return out


def pre_gate(records) -> list[dict]:
    """The records up to and including the gate decision, as JSON."""
    out = []
    for r in records:
        out.append(r.model_dump(mode="json"))
        if r.node.value == "draft_approval" and r.choice in ("FREEZE", "NO_BID"):
            break
    return out


def invariance(day: dt.date, variant, control) -> list[str]:
    """Differences between the pre-gate records of two runs (empty: invariant)."""
    a, b = pre_gate(variant), pre_gate(control)
    diffs = []
    for k in range(max(len(a), len(b))):
        x, y = (a[k] if k < len(a) else None), (b[k] if k < len(b) else None)
        if x != y:
            what = x or y
            keys = sorted(k2 for k2 in set(x or {}) | set(y or {}) if (x or {}).get(k2) != (y or {}).get(k2))
            diffs.append(f"record {k} ({what['node']} {what['choice']}) differs in {', '.join(keys[:6])}")
            if len(diffs) >= 3:
                break
    return diffs


def replace_day_prices(src, day: dt.date, factor: float):
    """Sources whose realised prices of `day` are replaced (x factor + 37 EUR/MWh): a leak test."""
    import dataclasses

    from bess.core import calendar as cal
    from bess.input.prices import MarketData, PriceSeries

    a = int(cal.day_start_utc(day).timestamp() * 1000)
    b = int(cal.day_end_utc(day).timestamp() * 1000)

    def swap(ps: PriceSeries) -> PriceSeries:
        ts = ps.timestamps_ms()
        price = np.array(ps.price, dtype=float, copy=True)
        m = (ts >= a) & (ts < b)
        price[m] = price[m] * factor + 37.0
        return PriceSeries(ps.t0_ms, price, ps.dt_h)

    mk = src.market
    market = MarketData(swap(mk.hour), swap(mk.quarterhour), mk.as_of_utc)
    return dataclasses.replace(src, market=market, cache={})


def load_cases(split: str, root: Path = Path("evals/cases")) -> list[Case]:
    return [Case.load(p) for p in sorted((root / split).glob("*.yaml"))]


def scenario_of(case: Case) -> Scenario:
    return Scenario.load(Path(case.scenario))
