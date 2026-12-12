"""Experiment 6: the researcher's evaluator (run with bess's interpreter through <run>/tools/eval).

    eval <candidate.py> [--periods 2024Q2,2024Q3] [--fill 0.02] [--note "what this tests"]

Reads <run>/config.json (allowed periods, default periods, budget, cutoff) and <run>/state.json (evaluations used). Each
call costs one evaluation, also when it fails. The candidate is copied to <run>/candidates/eNNN.py and planned in the
sandbox; the result (against bess's own fcr_share planned the same way, cached) goes to <workspace>/evals/eNNN/:
summary.md, daily.parquet (both arms per day), products.parquet (both arms per product-day). Prints the summary.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import shutil
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import plans  # noqa: E402

BASE = HERE.parents[1] / "results/brain/research/baseline"


def baseline(periods: list[str], fill: float) -> None:
    out = BASE / f"f{fill:g}"
    need = [p for p in periods if not (out / f"bess_{p}_daily.parquet").exists()]
    if need:
        plans.run([("bess", None)], need, out, fill, n_procs=3)


def load(d: Path, name: str, p: str, kind: str) -> pl.DataFrame:
    return pl.read_parquet(d / f"{name}_{p}_{kind}.parquet")


def summarise(run: Path, ws: Path, n: int, periods: list[str], fill: float, info: list[dict], note: str) -> str:
    cdir, bdir = run / "out" / f"e{n:03d}", BASE / f"f{fill:g}"
    lines = [f"# Evaluation e{n:03d}" + (f": {note}" if note else ""), "", f"fill {fill:g}; candidate e{n:03d}.py", ""]
    lines += [
        "| Period | Days | Candidate net | bess net | Delta | dDA | dFCR | dAFRR cap | offers c/b | accepted c/b |"
    ]
    lines += ["| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    dailies, prods, tot = [], [], []
    for p in periods:
        c, b = load(cdir, "cand", p, "daily"), load(bdir, "bess", p, "daily")
        j = c.join(b, on="day", suffix="_b")
        dd = (j["net_plan_eur"] - j["net_plan_eur_b"]).mean()
        tot.append(j.select("day", (pl.col("net_plan_eur") - pl.col("net_plan_eur_b")).alias("d")))
        lines.append(
            f"| {p} | {j.height} | {j['net_plan_eur'].mean():.2f} | {j['net_plan_eur_b'].mean():.2f} | {dd:+.2f} | "
            f"{(j['da_eur'] - j['da_eur_b']).mean():+.2f} | {(j['fcr_eur'] - j['fcr_eur_b']).mean():+.2f} | "
            f"{(j['afrr_eur'] - j['afrr_eur_b']).mean():+.2f} | {j['afrr_offers'].mean():.1f}/"
            f"{j['afrr_offers_b'].mean():.1f} | {j['afrr_accepted'].mean():.1f}/{j['afrr_accepted_b'].mean():.1f} |"
        )
        dailies.append(j.with_columns(pl.lit(p).alias("period")))
        cp, bp = load(cdir, "cand", p, "products"), load(bdir, "bess", p, "products")
        prods.append(
            cp.join(
                bp.select("day", "dir", "block", "quote", "offered_mw", "accepted"),
                on=["day", "dir", "block"],
                suffix="_b",
            ).with_columns(pl.lit(p).alias("period"))
        )
    t = pl.concat(tot)["d"]
    lines += [
        "",
        f"All periods: {t.len()} days, mean delta {t.mean():+.2f} EUR/day (plan level: DA + FCR + aFRR capacity).",
    ]
    bad = [i for i in info if i["invalid_days"] or i["n_errors"]]
    lines += [f"Days re-sized by `value`: {sum(i['resized_days'] for i in info)}."]
    for i in bad:
        lines.append(
            f"{i['period']}: invalid outputs on {i['invalid_days']} days, {i['n_errors']} errors {i['errors'][:2]}"
        )
    ed = ws / "evals" / f"e{n:03d}"
    ed.mkdir(parents=True, exist_ok=True)
    pl.concat(dailies).write_parquet(ed / "daily.parquet")
    pl.concat(prods).write_parquet(ed / "products.parquet")
    text = "\n".join(lines) + "\n"
    (ed / "summary.md").write_text(text)
    with open(ws / "evals" / "index.md", "a") as fh:
        tail = f": {note}" if note else ""
        fh.write(f"- e{n:03d} {t.mean():+.2f} EUR/day over {','.join(periods)} (fill {fill:g}){tail}\n")
    return text


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", required=True)
    ap.add_argument("candidate")
    ap.add_argument("--periods")
    ap.add_argument("--fill", type=float, default=0.0)
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    run = Path(a.run).resolve()
    cfg = json.loads((run / "config.json").read_text())
    ws = Path(cfg["workspace"])
    periods = a.periods.split(",") if a.periods else cfg["default_periods"]
    bad = [p for p in periods if p not in cfg["allowed_periods"]]
    if bad:
        raise SystemExit(f"not allowed: {bad}; allowed periods: {cfg['allowed_periods']} (no evaluation charged)")
    if a.fill not in cfg.get("fills", [0.0, 0.02]):
        raise SystemExit(f"fill must be one of {cfg.get('fills', [0.0, 0.02])} (no evaluation charged)")
    cand = (ws / a.candidate).resolve() if not Path(a.candidate).is_absolute() else Path(a.candidate)
    if ws not in cand.parents or not cand.is_file():
        raise SystemExit(f"candidate must be a file inside the workspace: {a.candidate} (no evaluation charged)")
    if cand.suffix == ".json":  # architecture B: parameters of scripts/research/family.py
        import family

        try:
            code = family.render(json.loads(cand.read_text()))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
            raise SystemExit(f"invalid parameters: {e} (no evaluation charged)") from e
    elif cfg.get("mode") == "params":
        raise SystemExit("this run evaluates parameter files (.json) only (no evaluation charged)")
    else:
        code = cand.read_text()
    with open(run / "state.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        st = json.loads((run / "state.json").read_text()) if (run / "state.json").exists() else {"used": 0}
        if st["used"] >= cfg["budget"]:
            raise SystemExit(f"budget exhausted: {st['used']} of {cfg['budget']} evaluations used")
        st["used"] += 1
        n = st["used"]
        (run / "state.json").write_text(json.dumps(st))
    cd = run / "candidates"
    cd.mkdir(exist_ok=True)
    snap = cd / f"e{n:03d}.py"
    snap.write_text(code)
    if cand.suffix == ".json":
        shutil.copy(cand, cd / f"e{n:03d}.json")
    print(f"evaluation {n} of {cfg['budget']}: {a.candidate} on {','.join(periods)}", flush=True)
    baseline(periods, a.fill)
    info = plans.run([("cand", str(snap))], periods, run / "out" / f"e{n:03d}", a.fill, n_procs=cfg.get("n_procs", 3))
    print(summarise(run, ws, n, periods, a.fill, info, a.note))
    with open(run / "log.jsonl", "a") as fh:
        fh.write(
            json.dumps({"e": n, "candidate": a.candidate, "periods": periods, "fill": a.fill, "info": info}) + "\n"
        )


if __name__ == "__main__":
    main()
