"""python -m copilot.brain: run a day-end policy over a period and score it fast (development).

  run   --policy fixed|lookahead|llm-full|llm-table [--model qwen_ls] [--mode replay|record|live]
        --start --end --tag    -> results/brain/runs/<tag>/<policy>.parquet (+ .jsonl decision log)
  fast  actions.parquet ...    -> chained planned cash of each path and the difference to the first one

The confirmatory score is the delivery replay (scripts/day_end_score.py).
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
from pathlib import Path

import polars as pl

from copilot.brain import policy as pol
from copilot.brain.fast_score import FastScore, paired
from copilot.brain.situation import Inputs
from copilot.classifiers import OllamaClient, Recording
from copilot.settings import SiteSettings, artifact_path
from copilot.solver import load_battery

OUT = Path("results/brain")


def _root() -> Path:
    return artifact_path(".").resolve()


def _policy(a, s: SiteSettings):
    if a.policy == "fixed":
        return pol.Fixed(a.level)
    if a.policy == "lookahead":
        return pol.Lookahead()
    if a.policy == "anchor-carry":
        return pol.AnchorCarry()
    if a.policy.startswith("adaptive-"):
        return pol.Adaptive(a.policy.removeprefix("adaptive-"))
    m = s.notices.models[a.model]
    client = OllamaClient(a.model, m, Recording(OUT / "recordings" / f"dayend_{a.model}.jsonl"), a.mode)
    kind = a.policy.removeprefix("llm-").removesuffix("-think")
    return pol.Model(client, kind, think=a.policy.endswith("-think"))


def _compare(daily: Path, path: str, arms: list[str]) -> None:
    """Paired differences of the replay's daily nets (scripts/day_end_score.py) against the first arm."""
    d = pl.read_parquet(daily).filter(pl.col("path") == path)
    rename = {"net_eur": "cash_eur"}
    base = d.filter(pl.col("plan") == arms[0]).select("day", "net_eur").rename(rename)
    for name in arms:
        x = d.filter(pl.col("plan") == name).select("day", "net_eur").rename(rename)
        line = f"{name:28s} {x.height:4d} days  {x['cash_eur'].mean():8.2f} EUR/day"
        if name != arms[0]:
            p = paired(x, base)
            line += f"   vs {arms[0]}: {p['diff_eur_day']:+.2f} [{p['ci95'][0]:+.2f}, {p['ci95'][1]:+.2f}]"
        print(line)


def _fast(files: list[Path]) -> None:
    fs = FastScore(_root())
    base = None
    for f in files:
        acts = pl.read_parquet(f)
        r = fs.score(acts)
        line = f"{f.stem:28s} {r['days']:4d} days  {r['eur_day']:8.2f} EUR/day"
        if base is None:
            base = fs.daily(acts)
        else:
            p = paired(fs.daily(acts), base)
            line += f"   vs {files[0].stem}: {p['diff_eur_day']:+.2f} [{p['ci95'][0]:+.2f}, {p['ci95'][1]:+.2f}]"
        print(line)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m copilot.brain", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("oracle", help="hindsight best path (upper bound) for a period")
    o.add_argument("--start", required=True)
    o.add_argument("--end", required=True)
    o.add_argument("--out", required=True)
    c = sub.add_parser("compare", help="paired differences of the delivery replay's daily nets")
    c.add_argument("daily")
    c.add_argument("--path", default="mid_bid_rid")
    c.add_argument("arms", nargs="+")
    r = sub.add_parser("run")
    r.add_argument(
        "--policy",
        required=True,
        choices=[
            "fixed",
            "lookahead",
            "adaptive-d7",
            "adaptive-d28",
            "anchor-carry",
            "llm-full",
            "llm-table",
            "llm-full-think",
            "llm-table-think",
        ],
    )
    r.add_argument("--level", type=float, default=1.00)
    r.add_argument("--model", default="qwen_ls")
    r.add_argument("--mode", default="replay", choices=["replay", "record", "live"])
    r.add_argument("--start", required=True)
    r.add_argument("--end", required=True)
    r.add_argument("--tag", required=True)
    r.add_argument("--forecasts", default=str(OUT / "inputs/forecasts.parquet"))
    f = sub.add_parser("fast")
    f.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "fast":
        _fast([Path(x) for x in a.files])
        return
    if a.cmd == "compare":
        _compare(Path(a.daily), a.path, a.arms)
        return
    if a.cmd == "oracle":
        from copilot.brain.oracle import oracle

        oracle(FastScore(_root()), dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)).write_parquet(a.out)
        return
    s = SiteSettings.load()
    root = _root()
    inputs = Inputs(root, Path(a.forecasts), load_battery(s.battery_file))
    p = _policy(a, s)
    out = OUT / "runs" / a.tag
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    acts = pol.run(
        p,
        inputs,
        dt.date.fromisoformat(a.start),
        dt.date.fromisoformat(a.end),
        pol.grid_days(root),
        out / f"{p.name}.jsonl",
    )
    acts.write_parquet(out / f"{p.name}.parquet")
    fb = acts.filter(pl.col("fallback").is_not_null()).group_by("fallback").len().to_dicts()
    print(f"{p.name}: {acts.height} days in {time.perf_counter() - t0:.0f} s, fallbacks {fb}")
    print(acts["end_level_mwh"].value_counts().sort("end_level_mwh").to_dicts())


if __name__ == "__main__":
    main()
