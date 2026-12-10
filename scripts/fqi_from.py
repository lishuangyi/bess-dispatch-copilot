"""bess's frozen FQI value layer, re-run from 1.00 MWh at the start of a period (run with bess's interpreter).

bess's own actions.parquet is one continuous path from its first day; a period cut out of it starts from whatever
level FQI held the day before. Every arm of the brain experiment starts its period at 1.00 MWh, so FQI is re-run here
with its saved per-year models (fqi_<year>.joblib) from that opening state. Writes day, end_level_mwh.
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import joblib
import polars as pl


def main(argv: list[str] | None = None) -> None:
    from bess.core.config import REPO_ROOT as ROOT
    from bess.rl import value_layer as vl

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if out.is_relative_to(ROOT.resolve()):
        raise SystemExit("refusing to write under the bess checkout")
    start, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    rd = ROOT / "results/three_market/rl"
    F = pl.read_parquet(rd / "features.parquet").filter(pl.col("day").is_between(start, end))
    models = {y: joblib.load(rd / f"fqi_{y}.joblib") for y in range(start.year, end.year + 1)}
    path, fb = vl.policy_path(models, F, rd / "grid")
    levels = [float(x) for x in vl.LEVELS]
    acts = pl.DataFrame([(d, levels[j]) for d, j in path], schema=["day", "end_level_mwh"], orient="row")
    out.parent.mkdir(parents=True, exist_ok=True)
    acts.write_parquet(out)
    print(f"{acts.height} days from 1.00 MWh, fallbacks {fb} -> {out}")


if __name__ == "__main__":
    main()
