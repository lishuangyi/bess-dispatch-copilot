"""Experiment 6: the gate-time context of every product-day (docs/research_agent_experiment.md).

    BESS_ARTIFACT_ROOT=... .venv/bin/python scripts/research_ctx.py --start 2024-01-01 --end 2026-11-22

Writes results/brain/research/ctx.parquet, one row per day x direction x block, all known by D-1 09:00:
  level_00..level_18  bess's 19 quantile quotes (EUR/MW/h); bess_level, bess_quote: its chosen level and quote
  p_acc_00..p_acc_18  the learner's P(accepted) at each level: walk-forward by month, a gradient-boosting classifier
                      of the highest accepted level (features of experiment 3's learner), trained on every product-day
                      from 2024-01-08 to two days before the month; NaN before 60 days of training
  marg_1..marg_7, avg_1, min_1   past auction results (D-1 first); da_*: DA prices of D-1; solar, wind and their
                      7-day bases (ICON lead 2); weekday (0 = Monday), holiday
and results/brain/research/auctions.parquet (day, dir, block, marginal, avg, min): settled results, for the brain's
history (clipped to each cutoff when a workspace is built).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).parent))
from bid_brain import _cap, features  # noqa: E402

from copilot.brain import bidding as bd  # noqa: E402
from copilot.settings import artifact_path  # noqa: E402

OUT = Path("results/brain/research")
FIRST = dt.date(2024, 1, 8)
NL = len(bd.TAUS)
MIN_ROWS = 60 * 12  # at least about 60 days of product-days before the first fit


def levels(row: dict) -> tuple[np.ndarray, int]:
    q = np.array([row[f"q{j:02d}"] for j in range(NL)])
    b = row["ref"] * np.exp(q + bd.OFFSET)
    return b, int(np.argmax(b * (1.0 - bd.TAUS)))


def main(argv: list[str] | None = None) -> None:
    from sklearn.ensemble import HistGradientBoostingClassifier

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    a = ap.parse_args(argv)
    root = artifact_path(".").resolve()
    inp, cap = bd.BidInputs(root), _cap(root)
    start, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)

    sits, d = {}, min(FIRST, start)
    while d <= end:
        if inp.available(d):
            sits[d] = inp.situation(d)
        d += dt.timedelta(days=1)
    print(f"{len(sits)} days with inputs", flush=True)

    def lev(d, i):
        return levels(inp.menu[(d, bd.DIRS[i // 6], i % 6)])

    def label(d, i):
        m = cap.get((d, bd.DIRS[i // 6], i % 6))
        if m is None:
            return None
        b, _ = lev(d, i)
        acc = np.nonzero(b <= m + 1e-9)[0]
        return int(acc.max()) + 1 if len(acc) else 0  # 0 = none accepted, j + 1 = up to level j

    feats = {d: features(s) for d, s in sits.items()}
    rows, month, clf = [], None, None
    for d in sorted(sits):
        if d < start:
            continue
        m0 = d.replace(day=1)
        if month != m0:
            X, y = [], []
            for t in sorted(sits):
                if t < FIRST or t > m0 - dt.timedelta(days=2):
                    continue
                for i, f in enumerate(feats[t]):
                    lab = label(t, i)
                    if lab is not None:
                        X.append(f)
                        y.append(lab)
            clf = None
            if len(y) >= MIN_ROWS and len(set(y)) >= 2:
                clf = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_depth=4, random_state=0)
                clf.fit(np.asarray(X, float), np.asarray(y))
            month = m0
            print(f"  {m0}: learner {'fitted on ' + str(len(y)) + ' product-days' if clf else 'none'}", flush=True)
        s = sits[d]
        P = clf.predict_proba(np.asarray(feats[d], float)) if clf is not None else None
        for i, p in enumerate(s.products):
            b, js = lev(d, i)
            r = {"day": d, "dir": bd.DIRS[i // 6], "block": i % 6, "bess_level": js, "bess_quote": float(b[js])}
            r |= {f"level_{j:02d}": float(b[j]) for j in range(NL)}
            if P is not None:
                cls = list(clf.classes_)
                pc = np.array([P[i, cls.index(c)] if c in cls else 0.0 for c in range(NL + 1)])
                pa = [float(pc[j + 1 :].sum()) for j in range(NL)]
            else:
                pa = [float("nan")] * NL
            r |= {f"p_acc_{j:02d}": pa[j] for j in range(NL)}
            r |= {f"marg_{k + 1}": p.marginals[k] for k in range(bd.HISTORY)}
            r |= {"avg_1": p.avg_1, "min_1": p.min_1}
            r |= {
                "da_mean": s.da_1["mean"],
                "da_min": s.da_1["min"],
                "da_max": s.da_1["max"],
                "da_neg_hours": s.da_1["neg_hours"],
                "solar": s.solar[0],
                "solar_base": s.solar[1],
                "wind": s.wind[0],
                "wind_base": s.wind[1],
                "weekday": d.weekday(),
                "holiday": s.holiday is not None,
            }
            rows.append(r)
    OUT.mkdir(parents=True, exist_ok=True)
    pl.DataFrame(rows, infer_schema_length=None).write_parquet(OUT / "ctx.parquet")
    c = pl.read_parquet(root / "data/afrr/afrr_capacity_de.parquet").select(
        "day", pl.col("direction").alias("dir"), pl.col("block").cast(pl.Int64), "marginal", "avg", "min"
    )
    c.filter(pl.col("day") <= end).sort("day", "dir", "block").write_parquet(OUT / "auctions.parquet")
    print(f"ctx: {len(rows)} rows -> {OUT / 'ctx.parquet'}")


if __name__ == "__main__":
    main()
