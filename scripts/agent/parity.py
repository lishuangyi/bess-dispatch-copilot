"""Phase 8 acceptance check 1: fixed strategies through the plant reproduce the research chains (bess's interpreter).

    ~/code/BESS/.venv/bin/python scripts/agent/parity.py 2025-01-01 2025-01-31 S1 S2 S3 S5
"""

import sys
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plant import Plant  # noqa: E402

AUD = Path(__file__).resolve().parents[2] / "results/brain/research/audit/f0"
NAME = {"S1": "bess", "S2": "carry_A", "S3": "carry_concave", "S4": "carry_backed", "S5": "quotes_B"}
COLS = ["da_eur", "fcr_eur", "afrr_eur", "e_end_mwh"]


def main() -> None:
    start, end, *sids = sys.argv[1:]
    worst = 0.0
    for sid in sids:
        p = Plant(start, end)
        for d in sorted(p.days):
            p.open_day(str(d))
            p.submit_reserve(sid)
            p.auction()
            p.plan_da()
            p.close_day()
        mine = pl.DataFrame(p.rows).filter(pl.col("day") >= pl.lit(start).str.to_date())
        ref = pl.read_parquet(next(AUD.glob(f"{NAME[sid]}_2025-01-01..*_daily.parquet")))
        j = mine.join(ref, on="day", suffix="_ref")
        diff = max(float(np.abs(j[c] - j[c + "_ref"]).max()) for c in COLS)
        worst = max(worst, diff)
        print(f"{sid} ({NAME[sid]}): {j.height} days, max abs difference {diff:.3g}", flush=True)
    print("PASS" if worst < 1e-6 else "FAIL", worst)


if __name__ == "__main__":
    main()
