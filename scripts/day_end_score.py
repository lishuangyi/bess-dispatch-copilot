"""Score day-end policies with bess's own three-market pipeline (grid plans, delivery replay, cash ledger).

Run with bess's interpreter (the installed copy in this project's venv cannot find bess's data directories):

    PYTHONDONTWRITEBYTECODE=1 $BESS_ARTIFACT_ROOT/.venv/bin/python scripts/day_end_score.py \
        --out results/brain/<run> --start 2026-01-01 --end 2026-11-22 name=actions.parquet ...

Each actions file has columns day (date) and end_level_mwh (one of the seven grid levels). Its path is assembled from
the grid plans of bess's step `rl` (start level = the previous day's choice, 1.00 MWh on the first day), written to
<out>/plans/<name>.parquet, replayed second by second (energy bid tier sv75_0.3, recovery paths mid_bid_rid and
mid_bid, lead 2) and settled by bess's ledger with the stored-energy mark of bess's own three-market replay, so the
net is comparable to bess's arms. `bess:<plan>` replays one of bess's plans (e.g. bess:fcr_share) as it stands;
`plan:<name>=<file>.parquet` a prepared plan (with <file>_daily.parquet next to it, its plan column equal to <name>);
`mix:<name>=choices.parquet` takes each day (columns day, plan) from the named bess plan; `tiers:<name>=<plan>:
schedule.parquet` replays a bess plan with the aFRR energy-bid rule of each day from the schedule (columns day,
tier; days not in it use --tier), in one continuous replay (stored energy and recovery orders carried).
Nothing is written under $BESS_ARTIFACT_ROOT.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
from pathlib import Path

import polars as pl

TIER, LEAD, PROFILE = "sv75_0.3", 2, "isea.yaml"
SCHED = "sched:"


def _scheduled(tier: str, path: str, eta: float):
    """bess's Activation whose energy-bid rule changes per day (the rule's parameters are read only within a day)."""
    from bess.delivery.activation import BASE_MARKUP, Activation

    file, default = tier.removeprefix(SCHED).rsplit("|", 1)
    sched = dict(pl.read_parquet(file).select("day", "tier").iter_rows())

    def params(t: str) -> tuple:
        if t.startswith("sv"):
            x = t[2:].split("_")
            return (float(x[0]), float(x[1])), int(x[2][1:]) if len(x) > 2 else 8, BASE_MARKUP
        if t.startswith("m"):
            return None, 8, float(t[1:])
        raise ValueError(t)

    class Scheduled(Activation):
        def __call__(self, day, g, price):
            self.sv, self.sv_w, self.m = params(sched.get(day, default))
            return super().__call__(day, g, price)

    return Scheduled(default, path, eta)


def replay_arm(job) -> pl.DataFrame:
    """bess.delivery.replay.replay_arm, with a per-day energy-bid rule when the tier is sched:<file>|<default>."""
    from bess.delivery import replay as R

    if not job[2].startswith(SCHED):
        return R.replay_arm(job)
    from bess.core.config import profile_battery, profile_config
    from bess.input.prices import load_market_data

    name, plan_file, tier, path, lead, days, profile = job
    v2, base = profile_config(profile)
    battery = profile_battery(v2)
    act = _scheduled(tier, path, battery.eta_ch * battery.eta_dis)
    rows = R.replay_chain(name, lead, days, pl.read_parquet(plan_file), load_market_data(base), battery, afrr=act)
    return pl.DataFrame(rows).with_columns(
        pl.lit(tier).alias("tier"), pl.lit(path).alias("path"), pl.lit(act.no_data_q).alias("no_data_quarters_total")
    )


def main(argv: list[str] | None = None) -> None:
    from multiprocessing import get_context

    from bess.core.config import REPO_ROOT as ROOT  # bess's own checkout when run with its interpreter
    from bess.delivery.ledger import ledger, mark_of, net
    from bess.delivery.replay import replay_days
    from bess.rl import value_layer as vl

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--paths", default="mid_bid_rid,mid_bid")
    ap.add_argument("--n-procs", type=int, default=2)
    ap.add_argument(
        "--tier", default=TIER, help="aFRR energy-bid rule of the replay (bess: m<markup> or sv<add>_<delta>)"
    )
    ap.add_argument(
        "arms", nargs="+", help="name=actions.parquet, bess:<plan> or mix:<name>=choices.parquet (day, plan)"
    )
    a = ap.parse_args(argv)
    start, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    out = Path(a.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit("refusing to write under the bess checkout")
    plans = out / "plans"
    plans.mkdir(parents=True, exist_ok=True)
    gdir = ROOT / "results/three_market/rl/grid"
    bess_plans = ROOT / "results/three_market/plans"
    eta = vl._eta_dis({"profile": PROFILE})
    names, tiers = [], {}
    for spec in a.arms:
        if spec.startswith("tiers:"):
            name, rest = spec.removeprefix("tiers:").split("=", 1)
            src, f = rest.split(":", 1)
            for suffix in ("", "_daily"):
                x = pl.read_parquet(bess_plans / f"{src}{suffix}.parquet")
                if "plan" in x.columns:
                    x = x.with_columns(pl.lit(name).alias("plan"))
                x.write_parquet(plans / f"{name}{suffix}.parquet")
            tiers[name] = f"{SCHED}{Path(f).resolve()}|{a.tier}"
        elif spec.startswith("mix:"):
            # mix:<name>=choices.parquet (day, plan): each day taken from the named bess plan
            name, f = spec.removeprefix("mix:").split("=", 1)
            ch = pl.read_parquet(f).filter(pl.col("day").is_between(start, end)).select("day", "plan")
            for suffix in ("", "_daily"):
                parts = []
                for (src,), days in ch.group_by(["plan"]):
                    x = pl.read_parquet(bess_plans / f"{src}{suffix}.parquet").filter(pl.col("day").is_in(days["day"]))
                    if "plan" in x.columns:
                        x = x.with_columns(pl.lit(name).alias("plan"))
                    parts.append(x)
                pl.concat(parts, how="diagonal").sort("day", *(["q"] if suffix == "" else [])).write_parquet(
                    plans / f"{name}{suffix}.parquet"
                )
        elif spec.startswith("plan:"):
            # plan:<name>=<file>.parquet: a prepared plan with its <file>_daily.parquet (e.g. scripts/bid_plans.py)
            name, f = spec.removeprefix("plan:").split("=", 1)
            src = Path(f).resolve()
            for suffix in ("", "_daily"):
                shutil.copyfile(src.with_name(f"{src.stem}{suffix}.parquet"), plans / f"{name}{suffix}.parquet")
        elif spec.startswith("bess:"):
            name = spec.split(":", 1)[1]
            for suffix in ("", "_daily"):
                shutil.copyfile(bess_plans / f"{name}{suffix}.parquet", plans / f"{name}{suffix}.parquet")
        else:
            name, f = spec.split("=", 1)
            acts = pl.read_parquet(f).filter(pl.col("day").is_between(start, end)).sort("day")
            levels = [float(x) for x in vl.LEVELS]
            path = [(d, levels.index(round(x, 2))) for d, x in acts.select("day", "end_level_mwh").iter_rows()]
            vl.assemble(path, gdir, plans, name=name, eta_dis=eta)
        names.append(name)
    files = [plans / f"{n}.parquet" for n in names]
    days = replay_days(files, start, end)
    paths = a.paths.split(",")
    print(f"replay {len(days)} days {days[0]}..{days[-1]}: {len(names)} arms x {len(paths)} paths", flush=True)
    jobs = [(n, plans / f"{n}.parquet", tiers.get(n, a.tier), p, LEAD, days, PROFILE) for n in names for p in paths]
    with get_context("spawn").Pool(max(1, min(a.n_procs, len(jobs)))) as pool:
        rep = pl.concat(pool.map(replay_arm, jobs), how="diagonal").sort("plan", "path", "day")
    rep.write_parquet(out / "replay.parquet")
    mark = mark_of(pl.read_parquet(ROOT / "results/three_market/replay.parquet", columns=["day", "mean_price"]))
    L = net(ledger(rep, plans, mark), k=0.0)
    daily = L.select(
        "day",
        "plan",
        "path",
        "net_eur",
        "da_eur",
        "fcr_eur",
        "afrr_eur",
        "afrr_energy_eur",
        "c0_eur",
        "inv_eur",
        "turnover_mwh",
        "da_short_mwh",
        "e_start_mwh",
        "e_end_mwh",
    ).sort("plan", "path", "day")
    daily.write_parquet(out / "daily.parquet")
    summ = daily.group_by("plan", "path").agg(pl.len().alias("days"), pl.col("net_eur").mean().alias("eur_day"))
    (out / "summary.json").write_text(
        json.dumps({"mark": mark, "days": len(days), "rows": summ.sort("path", "plan").to_dicts()}, indent=1) + "\n"
    )
    with pl.Config(tbl_rows=40):
        print(summ.sort("path", "plan"))


if __name__ == "__main__":
    main()
