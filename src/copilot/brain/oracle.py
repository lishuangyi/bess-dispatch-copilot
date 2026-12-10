"""Hindsight upper bound: the best day-end path over the grid plans, knowing every realised price and award.

Dynamic programme over (day, level) on the planned settlement of the grid plans (the fast-score cash), starting at
1.00 MWh; the energy left at the end over 1.00 MWh is valued at the period's mean price x eta_dis. Not a competitor:
it shows how much the day-end decision could have earned.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl

from copilot.brain.fast_score import FastScore
from copilot.brain.valuation import LEVELS


def oracle(fs: FastScore, start: dt.date, end: dt.date, eta_dis: float = 0.95) -> pl.DataFrame:
    n = len(LEVELS)
    days = sorted({k[0] for k in fs.v if start <= k[0] <= end})
    neg = -1e18
    best = np.full(n, neg)
    best[LEVELS.index(1.00)] = 0.0
    back = []
    for day in days:
        nb, arg = np.full(n, neg), np.zeros(n, int)
        for j, b in enumerate(LEVELS):
            for i, a in enumerate(LEVELS):
                v = fs.v.get((day, a, b))
                if best[i] > neg / 2 and v is not None and best[i] + v > nb[j]:
                    nb[j], arg[j] = best[i] + v, i
        back.append(arg)
        best = nb
    mark = float(np.mean([fs.mean_price[d] for d in days if d in fs.mean_price])) * eta_dis
    j = int(np.argmax(best + (np.array(LEVELS) - 1.00) * mark))
    path = []
    for k in range(len(days) - 1, -1, -1):
        path.append((days[k], LEVELS[j]))
        j = int(back[k][j])
    path.reverse()
    return pl.DataFrame(path, schema=["day", "end_level_mwh"], orient="row")
