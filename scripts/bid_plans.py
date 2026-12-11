"""Experiment 3: fcr_share with other aFRR capacity quotes (docs/bidding_experiment.md).

bess's planner (bess.planning.run_plan, v0.5.0) with one change: stage 1 (08:00 FCR share, 09:00 offered aFRR MW) runs
exactly as in fcr_share, on bess's own quotes; the arm's quotes decide acceptance (quote <= marginal x (1 - fill))
and the aFRR settlement; stage 2 re-solves DA with the accepted MW as in bess. So an arm differs from fcr_share only
in the price of its capacity offers. Each arm is one chain from --start (its own carried stored energy).

Run with bess's interpreter (nothing is written under $BESS_ARTIFACT_ROOT):

    PYTHONDONTWRITEBYTECODE=1 $BESS_ARTIFACT_ROOT/.venv/bin/python scripts/bid_plans.py \
        --out results/brain/bids/plans --start 2026-03-25 --end 2026-06-30 [--fill 0.02] name=quotes.parquet ...

A quotes file has columns day, dir (1 = POS, 0 = NEG), block, quote (EUR/MW/h); products it lacks keep bess's quote.
`bess` alone plans with bess's quotes. Writes <out>/<name>.parquet and <out>/<name>_daily.parquet as bess does.
"""

from __future__ import annotations

import argparse
import datetime as dt
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import polars as pl


def spec(root: Path) -> dict:
    """fcr_share's spec in bess's three-market run (bess.models.three_market, configs/three_market.yaml)."""
    return dict(
        fcr="split",
        bid="learned",
        bids_file=str(root / "results/bidding/afrr_capacity_bids.parquet"),
        fcr_margin_h=0.125,
        fcr_k=str(root / "results/three_market/fcr_k.parquet"),
    )


def load_quotes(path: str | None) -> dict:
    """(day, "POS" / "NEG") -> quote per block (nan where the file has none)."""
    if path is None:
        return {}
    out = {}
    for (d, di), g in pl.read_parquet(path).group_by("day", "dir"):
        q = np.full(6, np.nan)
        q[g["block"].to_numpy()] = g["quote"].to_numpy()
        out[(d, "POS" if di == 1 else "NEG")] = q
    return out


def run_plan_quotes(job) -> pl.DataFrame:
    """bess.planning.run_plan for fcr_share's spec (fcr split, learned bids, no day-end rule), with the arm's quotes
    at acceptance and settlement. Lines differing from bess are marked QUOTES."""
    from bess.core import calendar as cal
    from bess.core.config import profile_battery, profile_config
    from bess.core.files import atomic_write
    from bess.core.markets.afrr import BLOCK_HOURS, N_BLOCKS, AFRRMarket
    from bess.core.markets.fcr import P_FACTOR, FCRMarket, band_hours, fcr_revenue
    from bess.forecasting.train import gate_forecaster
    from bess.input.afrr import AFRRPrices
    from bess.input.fcr import FCRPrices, block_of_steps
    from bess.input.markets import resolve_market
    from bess.input.prices import load_market_data
    from bess.milp.model import solve_schedule
    from bess.planning import lag_prices, learned_bids

    name, sp, profile, days_res, out_dir, quotes_file, fill = job
    quotes = load_quotes(quotes_file)  # QUOTES
    fcr_k, margin_h = sp["fcr_k"], float(sp["fcr_margin_h"])
    v2, base = profile_config(profile)
    mspec = resolve_market(base)
    data = load_market_data(base)
    battery = profile_battery(v2)
    fcr, afrr = FCRPrices.load(None), AFRRPrices.load()
    fc = gate_forecaster(v2, qh_start=mspec.qh_start_date)
    market, pub = mspec.day_ahead_market(), mspec.publication_local
    p_vl = battery.p_max_mw / P_FACTOR
    avg = {d: (v["avg"]) for (d, di), v in afrr.table.items() if di == "POS"}
    avg_neg = {d: (v["avg"]) for (d, di), v in afrr.table.items() if di == "NEG"}
    kr = pl.read_parquet(fcr_k)
    k_day = dict(zip(kr["day"].to_list(), kr["k"].to_list(), strict=True))
    learned = learned_bids(Path(sp["bids_file"]))

    sched, rows, e, prev = [], [], battery.e_init, None
    stage2_relaxed = 0
    for d, res in days_res:
        dt_h = cal.RESOLUTION_HOURS[res]
        real = data.series(res).day_prices(d)
        if prev != d - dt.timedelta(days=1):
            e = battery.e_init
        chain_start = prev != d - dt.timedelta(days=1)
        info = data.known_at(cal.gate_closure_utc(d, "12:00"), pub)
        f = fc.predict(d, info, res)
        blk = block_of_steps(d, dt_h)
        band_h = band_hours(d) + margin_h
        fr = fcr.realised(d)
        past = fcr.known_for(d, 7)
        prv = d - dt.timedelta(days=1)
        fp = past[prv] if prv in past else (np.mean(np.stack(list(past.values())), axis=0) if past else None)
        mp, mn = afrr.get(d, "POS", "marginal"), afrr.get(d, "NEG", "marginal")
        lp_, ln_ = lag_prices(avg, d), lag_prices(avg_neg, d)
        bp = np.zeros(N_BLOCKS) if lp_ is None else 0.8 * lp_
        bn = np.zeros(N_BLOCKS) if ln_ is None else 0.8 * ln_
        (lbp, _), (lbn, _) = [learned.get((d, di_), (np.full(N_BLOCKS, np.nan),) * 2) for di_ in ("POS", "NEG")]
        bp = np.where(np.isfinite(lbp), lbp, bp)
        bn = np.where(np.isfinite(lbn), lbn, bn)
        qp_, qn_ = quotes.get((d, "POS")), quotes.get((d, "NEG"))  # QUOTES: the arm's quotes, bess's where none
        qp = bp if qp_ is None else np.where(np.isfinite(qp_), qp_, bp)
        qn = bn if qn_ is None else np.where(np.isfinite(qn_), qn_, bn)
        k_fcr = k_day.get(d, 0.0)
        has_fcr = fp is not None

        def markets(
            y_fixed=None, c_fixed=None, fp=fp, blk=blk, band_h=band_h, bp=bp, bn=bn, k_fcr=k_fcr, has_fcr=has_fcr
        ):
            ms = [market]
            if has_fcr:
                fp1 = fp if y_fixed is not None else fp - k_fcr / p_vl
                ms.append(FCRMarket(blk, fp1, p_vl, y_fixed, band_h=band_h, split=True))
            ms.append(
                AFRRMarket(
                    blk,
                    bp,
                    bn,
                    fixed_pos=None if c_fixed is None else c_fixed[0],
                    fixed_neg=None if c_fixed is None else c_fixed[1],
                )
            )
            return ms

        r1 = solve_schedule(f, dt_h, battery, markets(), e_init=e, e_final=None)
        mv = r1.market_vars or {}
        if "y_fcr" in mv:
            y = np.floor(np.clip(np.asarray(mv["y_fcr"], float), 0.0, 1.0) * p_vl / 0.1 + 1e-6) * 0.1 / p_vl
        else:
            y = np.zeros(N_BLOCKS, int)
        cp, cn = np.asarray(mv.get("c_pos", np.zeros(N_BLOCKS))), np.asarray(mv.get("c_neg", np.zeros(N_BLOCKS)))
        cp, cn = np.where(cp > 1e-6, cp, 0.0), np.where(cn > 1e-6, cn, 0.0)
        acc_p, acc_n = (qp <= mp * (1 - fill) + 1e-9), (qn <= mn * (1 - fill) + 1e-9)  # QUOTES
        ap_, an_ = cp * acc_p, cn * acc_n
        r2 = r1
        floored = bool("y_fcr" in mv and not np.allclose(y, mv["y_fcr"], atol=1e-6))
        if not np.allclose(ap_, cp) or not np.allclose(an_, cn) or floored:
            yf = y if has_fcr else None
            try:
                r2 = solve_schedule(f, dt_h, battery, markets(yf, (ap_, an_)), e_init=e, e_final=None)
            except RuntimeError:
                r2 = solve_schedule(
                    f, dt_h, battery, markets(yf, (ap_ * (1 - 1e-6), an_ * (1 - 1e-6))), e_init=e, e_final=None
                )
                stage2_relaxed += 1
        s = r2.schedule
        rep_ = 4 if res == "hour" else 1
        e_q = np.repeat(s.e[:-1], rep_)
        if rep_ == 4:
            e_q = e_q + np.tile(np.arange(4) * 0.25, s.n) * np.repeat(np.diff(s.e), 4)
        bq = block_of_steps(d, 0.25)
        fcr_q = (
            y[bq] * np.asarray(fr, float)[bq] * p_vl / np.bincount(bq, minlength=N_BLOCKS)[bq]
            if has_fcr
            else np.zeros(len(bq))
        )
        sched.append(
            pl.DataFrame(
                {
                    "day": d,
                    "q": np.arange(len(e_q)),
                    "p_plan_mw": np.repeat(s.p_dis - s.p_ch, rep_),
                    "e_plan": e_q,
                    "fcr_on": y[bq] > 0,
                    "fcr_share": y[bq].astype(float),
                    "fcr_eur_q": fcr_q.astype(float),
                    "afrr_pos_mw": ap_[bq],
                    "afrr_neg_mw": an_[bq],
                    "e_end_day": float(s.e[-1]),
                    "e_start_day": e,
                }
            )
        )
        rows.append(
            {
                "day": d,
                "chain_start": chain_start,
                "e_start_mwh": e,
                "e_end_mwh": float(s.e[-1]),
                "da_eur": float(np.sum(market.settle(s, real))),
                "fcr_eur": fcr_revenue(y, fr, p_vl) if has_fcr else 0.0,
                "afrr_eur": float(BLOCK_HOURS * (np.sum(ap_ * qp) + np.sum(an_ * qn))),  # QUOTES: paid as quoted
                "fcr_blocks": float(y.sum()),
                "afrr_pos_mw": float(cp.sum()),
                "afrr_neg_mw": float(cn.sum()),
                "afrr_offers": float(np.sum(cp > 0) + np.sum(cn > 0)),
                "afrr_accepted": float(np.sum(ap_ > 0) + np.sum(an_ > 0)),
                "mean_price": float(np.mean(real)),
            }
        )
        e, prev = float(np.clip(s.e[-1], battery.e_min, battery.e_upper)), d
    if stage2_relaxed:
        print(f"  {name}: stage 2 solved with MW x (1 - 1e-6) on {stage2_relaxed} days", flush=True)
    df = pl.DataFrame(rows).with_columns(pl.lit(name).alias("plan"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    atomic_write(out_dir / f"{name}.parquet", pl.concat(sched).with_columns(pl.lit(name).alias("plan")).write_parquet)
    atomic_write(out_dir / f"{name}_daily.parquet", df.write_parquet)
    return df


def main(argv: list[str] | None = None) -> None:
    from bess.core.config import REPO_ROOT as ROOT
    from bess.planning import plan_days

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--fill", type=float, default=0.0, help="accepted iff quote <= marginal x (1 - fill)")
    ap.add_argument("--n-procs", type=int, default=3)
    ap.add_argument("arms", nargs="+", help="name=quotes.parquet, or bess")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit("refusing to write under the bess checkout")
    days = plan_days("isea.yaml", dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end))
    jobs = []
    for arm in a.arms:
        name, f = ("bess", None) if arm == "bess" else arm.split("=", 1)
        jobs.append((name, spec(ROOT), "isea.yaml", days, out, None if f is None else str(Path(f).resolve()), a.fill))
    print(f"{len(days)} days {days[0][0]}..{days[-1][0]}: {', '.join(j[0] for j in jobs)}", flush=True)
    with get_context("spawn").Pool(max(1, min(a.n_procs, len(jobs)))) as pool:
        pool.map(run_plan_quotes, jobs)


if __name__ == "__main__":
    main()
