"""Approximate value of the day-end options on a price forecast: energy arbitrage only, hourly, dynamic programming.

value(prices, e0, e1): the best cash of one day that starts with e0 MWh stored and ends with e1 MWh, trading at most
p_max MW per hour with the charge and discharge efficiencies (grid buy g: +g x eta_ch stored; grid sale g: -g / eta_dis
stored), on a 0.05 MWh grid. Reserve commitments are ignored: it is a tool for comparing options, not a plan.
"""

from __future__ import annotations

import numpy as np

LEVELS = (0.15, 0.30, 0.60, 1.00, 1.40, 1.70, 1.85)
STEP = 0.05


class Valuer:
    def __init__(self, p_max: float, e_max: float, eta_ch: float, eta_dis: float):
        self.E = np.round(np.arange(0.0, e_max + 1e-9, STEP), 6)
        d = self.E[None, :] - self.E[:, None]  # stored-energy change from state s to s'
        grid = np.where(d > 0, d / eta_ch, d * eta_dis)  # grid energy, buy > 0
        self.ok = (grid <= p_max + 1e-9) & (grid >= -p_max - 1e-9)
        self.grid = grid

    def idx(self, e: float) -> int:
        return int(np.argmin(np.abs(self.E - e)))

    def values_to(self, prices: np.ndarray, e1: float | None, terminal: np.ndarray | None = None) -> np.ndarray:
        """Best cash from every start state to the end (at e1, or with `terminal` value per end state)."""
        n = len(self.E)
        if terminal is None:
            v = np.full(n, -np.inf)
            v[self.idx(e1)] = 0.0
        else:
            v = terminal.astype(float).copy()
        for p in prices[::-1]:
            cash = np.where(self.ok, -p * self.grid, -np.inf)
            v = np.max(cash + v[None, :], axis=1)
        return v

    def value(self, prices: np.ndarray, e0: float, e1: float) -> float:
        return float(self.values_to(prices, e1)[self.idx(e0)])

    def options(self, fc_d: np.ndarray, fc_d1: np.ndarray, e0: float, mark: float) -> list[dict]:
        """Per level L: cash of D from e0 to L, best cash of D+1 from L with the stored energy at its end worth
        `mark` EUR/MWh, and their sum."""
        term = self.E * mark
        nxt = self.values_to(fc_d1, None, term)
        out = []
        for L in LEVELS:
            vd = self.value(fc_d, e0, L)
            vn = float(nxt[self.idx(L)])
            out.append({"level": L, "d_eur": vd, "d1_eur": vn, "total_eur": vd + vn})
        return out
