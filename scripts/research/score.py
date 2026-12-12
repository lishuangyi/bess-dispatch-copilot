"""Experiment 6: score finalists forward (experimenter only; run with bess's interpreter).

    ~/code/BESS/.venv/bin/python scripts/research/score.py --out results/brain/research/score/r1 \
        --periods 2025Q1,2025Q2 name=<decide.py | params.json | schedule.json> ...

Plans each arm on each period (quarter chains, fill 0 and 2 %), compares with bess planned the same way (cached
baselines) and prints per arm: mean plan-level delta per period and overall, without the best 7-day block, and at fill
2 %. Writes <out>/<name>_plan.parquet and <name>_plan_daily.parquet (all periods, fill 0) for a full replay with
scripts/day_end_score.py plan:<name>=<out>/<name>_plan.parquet.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import evaluate  # noqa: E402
import family  # noqa: E402
import plans  # noqa: E402


def wobw(x: np.ndarray) -> float:
    wk = np.arange(len(x)) // 7
    means = [x[wk == w].mean() for w in np.unique(wk)]
    return float(x[wk != int(np.argmax(means))].mean())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--periods", required=True)
    ap.add_argument("--n-procs", type=int, default=3)
    ap.add_argument("arms", nargs="+")
    a = ap.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    periods = a.periods.split(",")
    arms = []
    for x in a.arms:
        name, f = x.split("=", 1)
        f = Path(f).resolve()
        if f.suffix == ".json" and "schedule" not in json.loads(f.read_text()):
            g = out / f"{name}.py"
            g.write_text(family.render(json.loads(f.read_text())))
            f = g
        arms.append((name, str(f)))
    rows = []
    for fill in (0.0, 0.02):
        evaluate.baseline(periods, fill)
        d = out / f"f{fill:g}"
        plans.run(arms, periods, d, fill, a.n_procs)
        for name, _ in arms:
            parts = []
            for p in periods:
                c = pl.read_parquet(d / f"{name}_{p}_daily.parquet")
                b = pl.read_parquet(evaluate.BASE / f"f{fill:g}" / f"bess_{p}_daily.parquet")
                j = c.join(b, on="day", suffix="_b").sort("day")
                parts.append(j.with_columns(pl.lit(p).alias("period")))
            j = pl.concat(parts)
            x = (j["net_plan_eur"] - j["net_plan_eur_b"]).to_numpy()
            r = {"arm": name, "fill": fill, "days": len(x), "delta": float(x.mean()), "wobw": wobw(x)}
            for p in periods:
                jp = j.filter(pl.col("period") == p)
                r[p] = float((jp["net_plan_eur"] - jp["net_plan_eur_b"]).mean())
            r["d_afrr"] = float((j["afrr_eur"] - j["afrr_eur_b"]).mean())
            r["d_da"] = float((j["da_eur"] - j["da_eur_b"]).mean())
            rows.append(r)
            if fill == 0.0:
                pl.concat([pl.read_parquet(d / f"{name}_{p}.parquet") for p in periods]).with_columns(
                    pl.lit(name).alias("plan")
                ).write_parquet(out / f"{name}_plan.parquet")
                pl.concat([pl.read_parquet(d / f"{name}_{p}_daily.parquet") for p in periods]).with_columns(
                    pl.lit(name).alias("plan")
                ).write_parquet(out / f"{name}_plan_daily.parquet")
    df = pl.DataFrame(rows)
    df.write_parquet(out / "score.parquet")
    with pl.Config(tbl_rows=50, tbl_cols=20, float_precision=2):
        print(df)


if __name__ == "__main__":
    main()
