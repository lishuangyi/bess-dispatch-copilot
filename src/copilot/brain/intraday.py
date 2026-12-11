"""Experiment 2: intraday trades on top of a frozen bess plan, bounded by the rule floor (docs/intraday_experiment.md).

The DA position and the reserve awards of the day stay as bess planned them. At two gates the brain may add one
trade: move S MWh of stored energy from one 4-hour block of the local day to another (charge in the buy block,
discharge in the sell block, either order). A leg changes the stored-energy rate of every quarter of its block by
the same amount, so the day ends at the planned stored energy exactly; the grid power follows from the plan's power
and the efficiencies (a buy that nets against a planned discharge saves 1 / eta_dis per stored MWh, see `grid_power`).

Gates and menus:
  G1  D-1 before the first intraday auction (IDA1, 15:00): any block of D.
  G2  D 10:00 before IDA3: the blocks from 12:00 on, after G1's trade.

The rule floor (operator limits, bess's current settings; a trade that breaks one is not executed):
  F1 stored energy within the reserve band of every quarter: the FCR energy band of an offered block and the 60 min
     aFRR reservation of the accepted capacity (where the plan is already outside, the trade must not go further out);
  F2 grid power within P minus the FCR and accepted aFRR power of each direction (same no-worse rule);
  F3 stored charge of the day at most max_cycles_per_day x E (same no-worse rule);
  F4 price sanity: no buy leg in a block with a DA price above BUY_CAP, no sell leg in a block with a DA price below
     SELL_FLOOR (EUR/MWh, any quarter of the block).
Settlement of a trade (first order): the change of grid energy per quarter at the intraday index ID-AEP (DA where
missing), less COST per MWh of grid energy traded. The full effect (recovery orders, aFRR withdrawals, shortfalls) is
measured by bess's delivery replay of the changed plan (scripts/day_end_score.py).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BLOCK_H = 4
N_BLOCKS = 24 // BLOCK_H
SIZES = (0.25, 0.5, 1.0)  # MWh of stored energy moved
G2_BLOCKS = (3, 4, 5)  # 12:00-24:00, the delivery period of IDA3
BUY_CAP, SELL_FLOOR = 500.0, 0.0  # EUR/MWh (F4)
COST = 10.0  # EUR per MWh of grid energy traded (primary; sensitivity 0 / 5 / 20 / 50)
H_AFRR = 1.0  # hours of the aFRR energy reservation (bess.core.markets.afrr.H_ENERGY)
TOL = 1e-9


@dataclass(frozen=True)
class Trade:
    """Move `size` MWh of stored energy: charge in `buy` block, discharge in `sell` block."""

    gate: str  # "G1" | "G2"
    buy: int
    sell: int
    size: float

    def label(self) -> str:
        return f"{self.gate}:buy{self.buy}-sell{self.sell}-{self.size:g}"


def menu(gate: str) -> list[Trade | None]:
    """None (hold) first, then every ordered pair of distinct blocks x every size."""
    blocks = range(N_BLOCKS) if gate == "G1" else G2_BLOCKS
    return [None] + [Trade(gate, b, s, z) for b in blocks for s in blocks if b != s for z in SIZES]


@dataclass
class Day:
    """One delivery day of a bess plan, per local quarter hour (n quarters; 92 / 100 on clock-change days)."""

    p: np.ndarray  # planned grid power, MW, discharge > 0
    e: np.ndarray  # planned stored energy at the start of each quarter, n + 1 values (last = end of day)
    fcr_mw: np.ndarray  # FCR power of the quarter (P_VL x share, 0 outside offered blocks)
    band_h: float  # FCR energy band, hours of the FCR power kept free at both ends
    cpos: np.ndarray  # accepted aFRR MW, positive (discharge) direction
    cneg: np.ndarray  # accepted aFRR MW, negative direction
    block: np.ndarray  # block index (local hour // BLOCK_H) of each quarter
    da: np.ndarray  # DA price per quarter, EUR/MWh
    idx: np.ndarray  # ID-AEP per quarter (DA where missing), EUR/MWh

    @property
    def n(self) -> int:
        return len(self.p)


@dataclass(frozen=True)
class Battery:
    p_max: float
    e_max: float
    eta_c: float
    eta_d: float
    max_cycles: float


def stored_rate(p: np.ndarray, b: Battery) -> np.ndarray:
    """Stored energy per hour at grid power p (discharge > 0)."""
    return np.where(p > 0, -p / b.eta_d, -p * b.eta_c)


def grid_power(s: np.ndarray, b: Battery) -> np.ndarray:
    """Grid power that gives the stored-energy rate s (inverse of stored_rate)."""
    return np.where(s > 0, -s / b.eta_c, -s * b.eta_d)


def leg_rates(day: Day, trades: list[Trade | None]) -> np.ndarray:
    """Added stored-energy rate per quarter (MWh/h) of the given trades together."""
    s = np.zeros(day.n)
    for t in trades:
        if t is None:
            continue
        for blk, sign in ((t.buy, 1.0), (t.sell, -1.0)):
            m = day.block == blk
            s[m] += sign * t.size / (m.sum() * 0.25)
    return s


def bounds(day: Day, b: Battery) -> tuple[np.ndarray, np.ndarray]:
    """Stored-energy band (lo, hi) of each quarter: FCR energy band and aFRR 60 min reservation (F1)."""
    band = day.fcr_mw * day.band_h
    lo = np.maximum(band, H_AFRR * day.cpos / b.eta_d)
    hi = np.minimum(b.e_max - band, b.e_max - H_AFRR * day.cneg * b.eta_c)
    return np.clip(lo, 0.0, b.e_max), np.clip(hi, 0.0, b.e_max)


def _excess(x: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    return np.maximum(lo - x, 0.0) + np.maximum(x - hi, 0.0)


def apply(day: Day, ds: np.ndarray, b: Battery) -> tuple[np.ndarray, np.ndarray]:
    """(grid power, stored energy) of the plan with the added stored-energy rate ds."""
    s = stored_rate(day.p, b) + ds
    e = day.e + np.r_[0.0, np.cumsum(ds * 0.25)]
    return grid_power(s, b), e


def floor_check(day: Day, trades: list[Trade | None], b: Battery) -> str | None:
    """None if the trades keep the rule floor, else the first broken rule (F1..F4)."""
    if all(t is None for t in trades):
        return None
    for t in trades:
        if t is None:
            continue
        if np.any(day.da[day.block == t.buy] > BUY_CAP):
            return "F4"
        if np.any(day.da[day.block == t.sell] < SELL_FLOOR):
            return "F4"
    ds = leg_rates(day, trades)
    p1, e1 = apply(day, ds, b)
    lo, hi = bounds(day, b)
    for e_pt, lo_, hi_ in ((slice(0, -1), lo, hi), (slice(1, None), lo, hi)):  # start and end of every quarter
        if np.any(_excess(e1[e_pt], lo_, hi_) > _excess(day.e[e_pt], lo_, hi_) + TOL):
            return "F1"
    head_dis = b.p_max - day.fcr_mw - day.cpos
    head_ch = b.p_max - day.fcr_mw - day.cneg
    over1 = np.maximum(p1 - head_dis, 0.0) + np.maximum(-p1 - head_ch, 0.0)
    over0 = np.maximum(day.p - head_dis, 0.0) + np.maximum(-day.p - head_ch, 0.0)
    if np.any(over1 > over0 + TOL):
        return "F2"
    cap = b.max_cycles * b.e_max
    ch1 = float(np.sum(np.clip(stored_rate(p1, b), 0.0, None)) * 0.25)
    ch0 = float(np.sum(np.clip(stored_rate(day.p, b), 0.0, None)) * 0.25)
    if ch1 > max(cap, ch0) + TOL:
        return "F3"
    return None


def cash(day: Day, trades: list[Trade | None], b: Battery, cost: float = COST) -> float:
    """First-order settlement of the trades: grid energy change at ID-AEP, less `cost` per MWh traded."""
    p1, _ = apply(day, leg_rates(day, trades), b)
    dg = (p1 - day.p) * 0.25  # grid energy sold (> 0) or bought (< 0), MWh
    return float(np.sum(dg * day.idx) - cost * np.sum(np.abs(dg)))


def combos(day: Day, b: Battery, gates: tuple[str, ...] = ("G1", "G2")) -> list[tuple[Trade | None, Trade | None]]:
    """Every feasible (G1, G2) pair other than (hold, hold); G1's trade must keep the floor on its own."""
    menus = [menu(g) if g in gates else [None] for g in ("G1", "G2")]
    out = []
    for t1 in menus[0]:
        if t1 is not None and floor_check(day, [t1], b) is not None:
            continue
        for t2 in menus[1]:
            if (t1 is not None or t2 is not None) and floor_check(day, [t1, t2], b) is None:
                out.append((t1, t2))
    return out


def best(day: Day, b: Battery, cost: float = COST, gates: tuple[str, ...] = ("G1", "G2"), pairs=None):
    """Hindsight best feasible combination (one action per gate) by first-order cash: (value, [trade per gate])."""
    top = (0.0, [None, None])
    for t1, t2 in combos(day, b, gates) if pairs is None else pairs:
        v = cash(day, [t1, t2], b, cost)
        if v > top[0] + TOL:
            top = (v, [t1, t2])
    return top
