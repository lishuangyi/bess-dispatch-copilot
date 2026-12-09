"""Command line: `copilot replay` runs one delivery day from a scenario script."""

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


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="copilot", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="replay one delivery day (needs BESS_ARTIFACT_ROOT)")
    rp.add_argument("--day", required=True, help="delivery day, YYYY-MM-DD")
    rp.add_argument("--scenario", required=True, help="scenario YAML, e.g. evals/events/normal.yaml")
    rp.add_argument("--out", default=None, help="output directory (default runs/<day>_<scenario>)")
    rp.set_defaults(func=_replay)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
