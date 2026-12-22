"""Phase 8: delivery replay and ledger of plant plans (bess's interpreter), as experiment 7 replays its chains.

    ~/code/BESS/.venv/bin/python scripts/agent/replay.py <dir> <start> <end> name [name ...]

Reads <dir>/<name>_plan.parquet, runs scripts/day_end_score.py (tier sv75_0.3, path mid_bid_rid) into <dir>/replay and
writes <dir>/net.parquet (day, policy, net; k = 0).
"""

import os
import subprocess
import sys
from pathlib import Path

import polars as pl

REPO = Path(__file__).resolve().parents[2]
BESS = Path.home() / "code/BESS"


def main() -> None:
    d, start, end, *names = sys.argv[1:]
    d = Path(d)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    cmd = [
        sys.executable,
        str(REPO / "scripts/day_end_score.py"),
        "--out",
        str(d / "replay"),
        "--start",
        start,
        "--end",
        end,
        "--paths",
        "mid_bid_rid",
        "--tier",
        "sv75_0.3",
        "--n-procs",
        "3",
    ]
    cmd += [f"plan:{n}={d / f'{n}_plan.parquet'}" for n in names]
    subprocess.run(cmd, cwd=REPO, env=env, check=True, stdout=subprocess.DEVNULL)
    from bess.delivery.ledger import ledger, mark_of, net

    rep = pl.read_parquet(d / "replay/replay.parquet")
    mark = mark_of(pl.read_parquet(BESS / "results/three_market/replay.parquet", columns=["day", "mean_price"]))
    x = net(ledger(rep, d / "replay/plans", mark), k=0.0).select(
        "day", pl.col("plan").alias("policy"), pl.col("net_eur").alias("net")
    )
    x.write_parquet(d / "net.parquet")
    print(x.group_by("policy").agg(pl.col("net").mean(), pl.len()).sort("policy"))


if __name__ == "__main__":
    main()
