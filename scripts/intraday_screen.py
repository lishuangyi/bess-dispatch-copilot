"""Experiment 2, steps 0 and 1 (docs/intraday_experiment.md): the rule floor on fcr_share, and the hindsight value of
intraday trades above it.

Run with bess's interpreter (it reads bess's plans and data; nothing is written under $BESS_ARTIFACT_ROOT):

    PYTHONDONTWRITEBYTECODE=1 $BESS_ARTIFACT_ROOT/.venv/bin/python scripts/intraday_screen.py \
        --out results/brain/intraday

Writes <out>/floor_<period>.parquet (step 0: fcr_share's own quarters outside F1-F4), <out>/screen_<period>.parquet
(step 1: per day the best first-order cash of (G1, G2), G1 only and G2 only, by cost) and the oracle's plan
<out>/plans/oracle_<period>.parquet with <out>/plans/oracle_<period>_daily.parquet (column trade_eur: first-order cash
at the primary cost) for `scripts/day_end_score.py plan:<name>=<file>`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import zoneinfo
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import polars as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copilot.brain import intraday as ix  # noqa: E402

TZ = zoneinfo.ZoneInfo("Europe/Berlin")
PLAN = "fcr_share"
PERIODS = {
    "dev26q2": ("2026-04-01", "2026-06-30"),
    "y2025": ("2025-01-01", "2025-12-31"),
    "q1_26": ("2026-01-01", "2026-03-31"),
}
COSTS = (0.0, 5.0, 10.0, 20.0, 50.0)
QH_START = dt.date(2025, 10, 1)  # bess replay: quarter-hour DA prices from this day on, hourly before


def load(root: Path):
    from bess.core.config import profile_battery, profile_config

    v2, _ = profile_config("isea.yaml")
    bb = profile_battery(v2)
    bat = ix.Battery(bb.p_max_mw, bb.e_max_mwh, bb.eta_ch, bb.eta_dis, float(bb.max_cycles_per_day))
    plan = pl.read_parquet(root / f"results/three_market/plans/{PLAN}.parquet")
    daily = pl.read_parquet(root / f"results/three_market/plans/{PLAN}_daily.parquet")
    qh = pl.read_parquet(root / "data/prices_quarterhour.parquet")
    hr = pl.read_parquet(root / "data/prices_hour.parquet")
    ida = pl.read_parquet(root / "data/intraday/id_aep.parquet")
    as_map = lambda t, c: dict(zip(t["ts_utc"].dt.epoch("s").to_list(), t[c].to_list(), strict=True))  # noqa: E731
    return bat, plan, daily, as_map(qh, "price"), as_map(hr, "price"), as_map(ida, "id_aep")


def build_day(day: dt.date, g: pl.DataFrame, bat: ix.Battery, qh: dict, hr: dict, ida: dict) -> ix.Day | None:
    from bess.core.markets.fcr import P_FACTOR, band_hours

    g = g.sort("q")
    n = g.height
    t0 = int(dt.datetime.combine(day, dt.time(), TZ).timestamp())
    ts = [t0 + 900 * i for i in range(n)]
    if day >= QH_START:
        da = [qh.get(t) for t in ts]
    else:
        da = [hr.get(t - (t - t0) % 3600) for t in ts]
    if any(v is None for v in da):
        return None
    da = np.asarray(da, float)
    idx = np.array([ida.get(t, np.nan) for t in ts], float)
    idx = np.where(np.isnan(idx), da, idx)
    hours = np.array([dt.datetime.fromtimestamp(t, TZ).hour for t in ts])
    on = g["fcr_on"].to_numpy()
    fcr_mw = np.where(on, bat.p_max / P_FACTOR * g["fcr_share"].to_numpy(), 0.0)
    return ix.Day(
        p=g["p_plan_mw"].to_numpy().astype(float),
        e=np.r_[g["e_plan"].to_numpy(), g["e_end_day"][0]].astype(float),
        fcr_mw=fcr_mw,
        band_h=band_hours(day),
        cpos=g["afrr_pos_mw"].to_numpy().astype(float),
        cneg=g["afrr_neg_mw"].to_numpy().astype(float),
        block=hours // ix.BLOCK_H,
        da=da,
        idx=idx,
    )


def floor_counts(d: ix.Day, bat: ix.Battery) -> dict:
    """Quarters in which the plan itself is outside F1-F4 (step 0)."""
    lo, hi = ix.bounds(d, bat)
    e0, e1 = d.e[:-1], d.e[1:]
    f1 = (np.maximum(lo - np.minimum(e0, e1), 0) + np.maximum(np.maximum(e0, e1) - hi, 0)) > 1e-6
    head_dis, head_ch = bat.p_max - d.fcr_mw - d.cpos, bat.p_max - d.fcr_mw - d.cneg
    f2 = (d.p > head_dis + 1e-6) | (-d.p > head_ch + 1e-6)
    charge = float(np.sum(np.clip(ix.stored_rate(d.p, bat), 0, None)) * 0.25)
    f4 = ((d.p < -1e-6) & (d.da > ix.BUY_CAP)) | ((d.p > 1e-6) & (d.da < ix.SELL_FLOOR))
    return {
        "quarters": d.n,
        "f1_q": int(f1.sum()),
        "f2_q": int(f2.sum()),
        "f3_day": charge > bat.max_cycles * bat.e_max + 1e-6,
        "f4_q": int(f4.sum()),
        "stored_charge_mwh": charge,
    }


def screen_day(args) -> dict | None:
    day, g, bat, qh, hr, ida = args
    d = build_day(day, g, bat, qh, hr, ida)
    if d is None:
        return None
    pairs = ix.combos(d, bat)
    row = {"day": day, "n_pairs": len(pairs), **floor_counts(d, bat)}
    for c in COSTS:
        v, (t1, t2) = ix.best(d, bat, c, pairs=pairs)
        row[f"g12_c{c:g}"] = v
        if c == ix.COST:
            row["t1"], row["t2"] = (t1.label() if t1 else "hold"), (t2.label() if t2 else "hold")
            p1, e1 = ix.apply(d, ix.leg_rates(d, [t1, t2]), bat)
            row["_p"], row["_e"] = p1.tolist(), e1[:-1].tolist()
    g1 = [(a, b) for a, b in pairs if b is None]
    g2 = [(a, b) for a, b in pairs if a is None]
    row["g1_c10"] = ix.best(d, bat, ix.COST, pairs=g1)[0]
    row["g2_c10"] = ix.best(d, bat, ix.COST, pairs=g2)[0]
    return row


def main(argv: list[str] | None = None) -> None:
    from bess.core.config import REPO_ROOT as ROOT

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--periods", default=",".join(PERIODS))
    ap.add_argument("--n-procs", type=int, default=4)
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit("refusing to write under the bess checkout")
    (out / "plans").mkdir(parents=True, exist_ok=True)
    bat, plan, daily, qh, hr, ida = load(ROOT)
    by_day = {d: g for (d,), g in plan.group_by(["day"])}
    for name in a.periods.split(","):
        lo, hi = (dt.date.fromisoformat(x) for x in PERIODS[name])
        days = sorted(d for d in by_day if lo <= d <= hi)
        with get_context("spawn").Pool(a.n_procs) as pool:
            rows = [r for r in pool.map(screen_day, [(d, by_day[d], bat, qh, hr, ida) for d in days]) if r]
        res = pl.DataFrame([{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]).sort("day")
        res.write_parquet(out / f"screen_{name}.parquet")
        floor = res.select("day", "quarters", "f1_q", "f2_q", "f3_day", "f4_q", "stored_charge_mwh")
        floor.write_parquet(out / f"floor_{name}.parquet")
        # the oracle's plan: fcr_share with the chosen trades (primary cost), and its daily file with trade_eur
        mod = {r["day"]: (r["_p"], r["_e"]) for r in rows}
        p_new = plan.filter(pl.col("day").is_in(list(mod))).sort("day", "q")
        p_col, e_col = [], []
        for (d,), _g in p_new.group_by(["day"], maintain_order=True):
            p_col += mod[d][0]
            e_col += mod[d][1]
        p_new = p_new.with_columns(
            pl.Series("p_plan_mw", p_col), pl.Series("e_plan", e_col), pl.lit(f"oracle_{name}").alias("plan")
        )
        p_new.write_parquet(out / "plans" / f"oracle_{name}.parquet")
        cash = res.select("day", pl.col(f"g12_c{ix.COST:g}").alias("trade_eur"))
        daily.join(cash, on="day").with_columns(pl.lit(f"oracle_{name}").alias("plan")).write_parquet(
            out / "plans" / f"oracle_{name}_daily.parquet"
        )
        s = res.select(
            pl.len().alias("days"),
            *[pl.col(f"g12_c{c:g}").mean().alias(f"g12_c{c:g}") for c in COSTS],
            pl.col("g1_c10").mean(),
            pl.col("g2_c10").mean(),
            (pl.col("t1") != "hold").mean().alias("g1_trade_share"),
            (pl.col("t2") != "hold").mean().alias("g2_trade_share"),
            pl.col("f1_q").sum(),
            pl.col("f2_q").sum(),
            pl.col("f3_day").sum(),
            pl.col("f4_q").sum(),
            pl.col("quarters").sum(),
        )
        print(name)
        with pl.Config(tbl_cols=30, tbl_width_chars=250):
            print(s)


if __name__ == "__main__":
    main()
