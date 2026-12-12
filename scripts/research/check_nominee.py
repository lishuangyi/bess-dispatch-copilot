"""Experiment 6: integrity checks of a nominee before its validation period is opened (run with bess's interpreter).

    ~/code/BESS/.venv/bin/python scripts/research/check_nominee.py --out results/brain/research/check/r1_A \
        --cand results/brain/research/runs/r1_A/workspace/final/decide.py --start 2025-01-01 --end 2025-12-31

For each information time of the stage-1 forecast (12:00 as bess, 09:00 = the aFRR gate) and fill (0, 2 %): the
nominee and bess planned as ONE continuous chain over the period (same warm-up and opening energy), then the
delivery replay of both (tier sv75_0.3, path mid_bid_rid). Reports per setting the paired difference (7-day block
bootstrap, 2000 draws, seed 0) under k = 0 (primary), k = 1 (availability penalty) and with the stored-energy mark
set to zero, plus the nominee's reserve shortfalls. Writes <out>/check.parquet and <out>/hashes.json (sha256 of the
nominee, its inputs and the scoring code).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BESS = Path.home() / "code/BESS"
sys.path.insert(0, str(BESS / "src"))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def boot(x: np.ndarray) -> tuple[float, float, float, float]:
    rng = np.random.default_rng(0)
    wk = np.arange(len(x)) // 7
    w = wk.max() + 1
    groups = [x[wk == i] for i in range(w)]
    bs = [np.concatenate([groups[i] for i in rng.integers(0, w, w)]).mean() for _ in range(2000)]
    means = [g.mean() for g in groups]
    wobw = x[wk != int(np.argmax(means))].mean()
    return float(x.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)), float(wobw)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--cand", required=True, type=Path)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--n-procs", type=int, default=2)
    ap.add_argument("--infos", default="12:00,09:00", help="stage-1 information times to run")
    a = ap.parse_args()
    out, cand = a.out.resolve(), a.cand.resolve()
    out.mkdir(parents=True, exist_ok=True)
    hashes = {"nominee": sha(cand)}
    for f in ("plans.py", "decide_worker.py", "sandbox.py", "check_nominee.py", "score.py"):
        hashes[f] = sha(HERE / f)
    for f in ("ctx.parquet", "auctions.parquet"):
        hashes[f] = sha(REPO / "results/brain/research" / f)
    hashes["day_end_score.py"] = sha(REPO / "scripts/day_end_score.py")
    (out / "hashes.json").write_text(json.dumps(hashes, indent=1))
    period = f"{a.start}..{a.end}"
    rows = []
    for info in a.infos.split(","):
        for fill in (0.0, 0.02):
            d = out / f"i{info.replace(':', '')}_f{fill:g}"
            if not (d / "replay/replay.parquet").exists():
                env = dict(os.environ, RESEARCH_INFO_TIME=info, PYTHONDONTWRITEBYTECODE="1")
                code = (
                    "import plans\nfrom pathlib import Path\n"
                    f"plans.run([('nominee', {str(cand)!r}), ('bess', None)], [{period!r}], Path({str(d)!r}), "
                    f"{fill}, 2)\n"
                )
                subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, check=True)
                arms = []
                for n in ("nominee", "bess"):
                    for suf in ("", "_daily"):
                        x = pl.read_parquet(d / f"{n}_{period}{suf}.parquet").with_columns(pl.lit(n).alias("plan"))
                        x.write_parquet(d / f"{n}_plan{suf}.parquet")
                    arms.append(f"plan:{n}={d / f'{n}_plan.parquet'}")
                cmd = [sys.executable, str(REPO / "scripts/day_end_score.py"), "--out", str(d / "replay")]
                cmd += ["--start", a.start, "--end", a.end, "--paths", "mid_bid_rid", "--tier", "sv75_0.3"]
                cmd += ["--n-procs", str(a.n_procs), *arms]
                subprocess.run(cmd, cwd=REPO, env=env, check=True)
            from bess.delivery.ledger import ledger, mark_of, net

            rep = pl.read_parquet(d / "replay/replay.parquet")
            mark = mark_of(pl.read_parquet(BESS / "results/three_market/replay.parquet", columns=["day", "mean_price"]))
            L = ledger(rep, d / "replay/plans", mark)
            res = {"info": info, "fill": fill}
            for tag, frame in (
                ("k0", net(L, k=0.0)),
                ("k1", net(L, k=1.0) if "fcr_exit_eur" in L.columns else None),
                ("mark0", net(L.with_columns((pl.col("base_eur") - pl.col("inv_eur")).alias("base_eur")), k=0.0)),
            ):
                if frame is None:
                    continue
                piv = frame.select("day", "plan", "net_eur").pivot(on="plan", index="day", values="net_eur").sort("day")
                x = (piv["nominee"] - piv["bess"]).to_numpy()
                m, lo, hi, wo = boot(x)
                res |= {f"{tag}": m, f"{tag}_lo": lo, f"{tag}_hi": hi, f"{tag}_wobw": wo}
                if tag == "k0":
                    res["bess_net"] = float(piv["bess"].mean())
                    res["days"] = len(x)
            for c in ("afrr_unbacked_pos_mwh", "afrr_unbacked_neg_mwh", "da_short_mwh"):
                if c in L.columns:
                    g = L.group_by("plan").agg(pl.col(c).mean())
                    res |= {f"{c}_{p}": float(v) for p, v in g.iter_rows()}
            rows.append(res)
            print(json.dumps(res), flush=True)
    pl.DataFrame(rows).write_parquet(out / "check.parquet")


if __name__ == "__main__":
    main()
