"""Command line: `copilot replay` runs one delivery day from a scenario script; `copilot golden` checks the draft
solver and the validator against bess's candidate plan."""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

from copilot.settings import SiteSettings


def _replay(args) -> None:
    from copilot.adapters.bess import load_sources, settings_sha256
    from copilot.replay import replay_day
    from copilot.scenario import Scenario

    settings = SiteSettings.load()
    day = dt.date.fromisoformat(args.day)
    scenario = Scenario.load(Path(args.scenario))
    out = Path(args.out) if args.out else Path("runs") / f"{day}_{scenario.name}"
    res = replay_day(
        day,
        settings,
        load_sources(settings),
        scenario.build_events(day, settings.release),
        settings_sha256(settings),
        out_dir=out,
    )
    print(f"{day} {scenario.name}: {len(res.records)} decisions, {len(res.trace)} trace rows -> {out}")
    for r in res.records:
        print(f"  {r.as_of:%Y-%m-%d %H:%M}Z  {r.node.value:20s} {r.choice:15s} {','.join(r.reason_codes)}")


def _golden(args) -> None:
    import json

    import polars as pl

    from copilot.adapters.bess import load_sources, settings_sha256
    from copilot.golden import golden_day
    from copilot.settings import artifact_path

    settings = SiteSettings.load()
    src, sha = load_sources(settings), settings_sha256(settings)
    rows = pl.read_parquet(artifact_path(settings.artifacts.plan))  # the full plan: never given to a snapshot
    start, end = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
    days = [d for d in sorted(set(rows["day"].to_list())) if start <= d <= end]
    out = Path(args.out) if args.out else Path("results") / "golden" / f"{start}_{end}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with open(out, "w", encoding="utf-8") as f:
        for d in days:
            g = golden_day(settings, src, rows, d, sha)
            results.append(g)
            f.write(json.dumps(g.row()) + "\n")
    same = sum(bool(g.same_schedule) for g in results)
    agree = sum(g.agrees for g in results)
    print(f"{len(results)} days {start}..{end}: {agree} agree, {same} identical schedules -> {out}")
    for g in results:
        if not g.agrees or not g.same_schedule:
            print(
                f"  {g.day} {g.status} same={g.same_schedule} ours={g.objective_ours_eur} "
                f"bess={g.objective_bess_eur} failed={g.ours_failed}/{g.bess_failed} {g.detail}"
            )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="copilot", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="replay one delivery day (needs BESS_ARTIFACT_ROOT)")
    rp.add_argument("--day", required=True, help="delivery day, YYYY-MM-DD")
    rp.add_argument("--scenario", required=True, help="scenario YAML, e.g. evals/events/normal.yaml")
    rp.add_argument("--out", default=None, help="output directory (default runs/<day>_<scenario>)")
    rp.set_defaults(func=_replay)
    gp = sub.add_parser("golden", help="solver and validator vs bess's candidate plan (needs BESS_ARTIFACT_ROOT)")
    gp.add_argument("--start", required=True, help="first delivery day, YYYY-MM-DD")
    gp.add_argument("--end", required=True, help="last delivery day, YYYY-MM-DD")
    gp.add_argument("--out", default=None, help="JSON lines output (default results/golden/<start>_<end>.jsonl)")
    gp.set_defaults(func=_golden)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
