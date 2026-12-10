"""Fast development score of a day-end path: the chained planned cash of bess's grid plans, realised prices.

Per day the grid plan from the previous level to the chosen one contributes its planned settlement (DA at the
realised price, FCR and aFRR capacity at their results: columns da_eur + fcr_eur + afrr_eur of the grid daily
files); the energy left at the end over the energy at the start is valued at the mean price x eta_dis. No delivery
replay: the confirmatory score is scripts/day_end_score.py. Used on development days only.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np
import polars as pl

from copilot.brain.valuation import LEVELS


class FastScore:
    def __init__(self, root: Path, eta_dis: float = 0.95):
        g = root / "results/three_market/rl/grid"
        self.v: dict = {}
        prices = []
        for i, a in enumerate(LEVELS):
            for j, b in enumerate(LEVELS):
                d = pl.read_parquet(g / f"g{i}_{j}_daily.parquet")
                for day, v, mp in d.select(
                    "day", pl.col("da_eur") + pl.col("fcr_eur") + pl.col("afrr_eur"), "mean_price"
                ).iter_rows():
                    self.v[(day, a, b)] = v
                    if i == j == 3:
                        prices.append((day, mp))
        self.mean_price = dict(prices)
        self.eta = eta_dis

    def daily(self, actions: pl.DataFrame) -> pl.DataFrame:
        """Planned cash per day; the last day also carries the inventory term (end level - 1.00 MWh) x the period's
        mean price x eta_dis, so that the mean of the column is the arm's score and paired differences agree."""
        prev, rows = 1.00, []
        for day, j in actions.sort("day").select("day", "end_level_mwh").iter_rows():
            v = self.v.get((day, prev, round(j, 2)))
            if v is not None:
                rows.append((day, v))
            prev = round(j, 2)
        if rows:
            mp = np.mean([self.mean_price[x] for x, _ in rows if x in self.mean_price])
            day, v = rows[-1]
            rows[-1] = (day, v + (prev - 1.00) * mp * self.eta)
        return pl.DataFrame(rows, schema=["day", "cash_eur"], orient="row")

    def score(self, actions: pl.DataFrame) -> dict:
        d = self.daily(actions)
        return {"days": d.height, "eur_day": float(d["cash_eur"].mean()) if d.height else 0.0}


def paired(a: pl.DataFrame, b: pl.DataFrame) -> dict:
    """Mean daily difference a - b over common days with a 7-day block-bootstrap 95 % interval."""
    j = a.join(b, on="day", suffix="_b").sort("day")
    x = (j["cash_eur"] - j["cash_eur_b"]).to_numpy()
    rng = np.random.default_rng(0)
    n, blk = len(x), 7
    means = []
    for _ in range(2000):
        starts = rng.integers(0, max(n - blk + 1, 1), size=int(np.ceil(n / blk)))
        idx = np.concatenate([np.arange(s, min(s + blk, n)) for s in starts])[:n]
        means.append(x[idx].mean())
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"days": n, "diff_eur_day": float(x.mean()), "ci95": (float(lo), float(hi))}


def days_between(start: dt.date, end: dt.date) -> list[dt.date]:
    return [start + dt.timedelta(days=k) for k in range((end - start).days + 1)]
