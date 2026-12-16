"""Experiment 6: bess's fcr_share planner with a candidate `decide` at the aFRR gate (bess's interpreter).

Per delivery day: stage 1 is bess's own (FCR share and offered aFRR MW on bess's quotes), and its FCR share is kept. If
the candidate's `value` differs from bess's quote anywhere, stage 1b re-sizes the aFRR offers with that value and the
FCR share fixed. The candidate's `quote` decides acceptance (quote <= marginal x (1 - fill)) and the pay; stage 2
re-solves DA with the accepted MW, as bess does. With bess's own decide (no candidate) this is fcr_share exactly.

The candidate runs in the sandbox (scripts/research/sandbox.py) and sees only the gate-time context of the day
(results/brain/research/ctx.parquet): bess's 19 quantile quotes, the learner's P(accepted), past auctions, DA prices of
D-1, weather forecasts, weekday, month, holiday. Writes <out>/<name>_<period>{,_daily,_products}.parquet.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
CTX = HERE.parents[1] / "results/brain/research/ctx.parquet"
WARMUP = 7
DIRS = ("POS", "NEG")
NL = 19


# information time of the stage-1 forecast, D-1 local (bess: 12:00; the aFRR gate is 09:00): a check, not a knob
INFO_TIME = os.environ.get("RESEARCH_INFO_TIME", "12:00")


def period_days(name: str) -> tuple[dt.date, dt.date]:
    """'2025Q3' -> (start, end); '2026H1'; '2025' (a year); '2025-03' (a month); 'a..b' (ISO dates)."""
    if ".." in name:
        a, b = name.split("..")
        return dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    y = int(name[:4])
    if len(name) == 4:
        return dt.date(y, 1, 1), dt.date(y, 12, 31)
    if name[4] == "-":
        m = int(name[5:7])
        return dt.date(y, m, 1), dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    if name[4] == "Q":
        q = int(name[5])
        s = dt.date(y, 3 * q - 2, 1)
        e = dt.date(y + (q == 4), (3 * q) % 12 + 1, 1) - dt.timedelta(days=1)
        return s, e
    if name[4] == "H":
        h = int(name[5])
        return (dt.date(y, 1, 1), dt.date(y, 6, 30)) if h == 1 else (dt.date(y, 7, 1), dt.date(y, 12, 31))
    raise ValueError(name)


def contexts(start: dt.date, end: dt.date) -> dict:
    """day -> the JSON-ready gate-time context."""
    c = pl.read_parquet(CTX).filter(pl.col("day").is_between(start, end)).sort("day", "dir", "block")
    out = {}
    for (d,), g in c.group_by(["day"], maintain_order=True):
        rows = {(r["dir"], r["block"]): r for r in g.iter_rows(named=True)}
        if len(rows) != 12:
            continue
        r0 = next(iter(rows.values()))
        products = []
        for di in DIRS:
            for b in range(6):
                r = rows[(di, b)]
                pa = [r[f"p_acc_{j:02d}"] for j in range(NL)]
                products.append(
                    {
                        "dir": di,
                        "block": b,
                        "levels": [r[f"level_{j:02d}"] for j in range(NL)],
                        "bess_level": r["bess_level"],
                        "bess_quote": r["bess_quote"],
                        "p_acc": None if any(x is None or x != x for x in pa) else pa,
                        "marg": [r[f"marg_{k}"] for k in range(1, 8)],
                        "avg_1": r["avg_1"],
                        "min_1": r["min_1"],
                    }
                )
        out[d] = {
            "weekday": r0["weekday"],
            "month": d.month,
            "holiday": r0["holiday"],
            "da_prev": {k: r0[f"da_{k}"] for k in ("mean", "min", "max", "neg_hours")},
            "weather": {k: r0[k] for k in ("solar", "solar_base", "wind", "wind_base")},
            "products": products,
        }
    return out


class Scheduled:
    """A schedule of candidates, {"schedule": {"2025-01": "/abs/decide.py", ...}}: each delivery month uses its own
    decide (a fresh worker and state at each switch); months not in the schedule use bess's (rolling brain, 6B/E)."""

    def __init__(self, path: str):
        self.sched = json.loads(Path(path).read_text())["schedule"]
        self.month, self.w, self.errors = None, Worker(None), []

    def __call__(self, d: dt.date, ctx: dict | None) -> dict | None:
        m = f"{d.year}-{d.month:02d}"
        if m != self.month:
            self.w.close()
            self.errors += self.w.errors
            self.w, self.month = Worker(self.sched.get(m)), m
        return self.w(d, ctx)

    def close(self):
        self.w.close()
        self.errors += self.w.errors


class Worker:
    """The candidate's decide in the sandbox; None = bess's own decide."""

    def __init__(self, candidate: str | None):
        self.p, self.errors = None, []
        if candidate is None:
            return
        from sandbox import command

        cand = Path(candidate).resolve()
        argv = ["python", str(HERE / "decide_worker.py"), f"/work/{cand.name}"]
        cmd = command(cand.parent, argv, ro=[HERE], writable=False)
        self.p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )

    def __call__(self, d: dt.date, ctx: dict | None) -> dict | None:
        if self.p is None or ctx is None:
            return None
        if self.p.poll() is not None:
            self.errors.append((d, "worker exited"))
            return None
        self.p.stdin.write(json.dumps(ctx) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            self.errors.append((d, "no answer"))
            return None
        r = json.loads(line)
        if not r.get("ok"):
            self.errors.append((d, r.get("error", "")[-300:]))
            return None
        return r["out"]

    def close(self):
        if self.p is not None:
            self.p.stdin.close()
            self.p.wait(timeout=30)


def _vec(x, default: np.ndarray, lo: float, hi: float) -> tuple[np.ndarray, bool]:
    try:
        v = np.asarray(x, float).reshape(6)
    except (TypeError, ValueError):
        return default, False
    ok = np.isfinite(v)
    return np.clip(np.where(ok, v, default), lo, hi), bool(ok.all())


def parse(out, bq: dict) -> tuple[dict, dict, bool]:
    """(quote per dir, value per dir, valid). Missing value -> bess's quote (bess's sizing)."""
    q, v, valid = {}, {}, isinstance(out, dict)
    for di in DIRS:
        o = out.get(di, {}) if isinstance(out, dict) else {}
        o = o if isinstance(o, dict) else {}
        q[di], ok1 = _vec(o.get("quote"), bq[di], 0.0, 1000.0)
        v[di], ok2 = _vec(o.get("value"), bq[di], 0.0, 1000.0) if o.get("value") is not None else (bq[di], True)
        valid = valid and ok1 and ok2
    return q, v, valid


def _term1(x):
    """One stage's terminal spec: a number (linear EUR/MWh) or {"cap_mwh": c, "eur_per_mwh": v} (concave: v for each
    MWh up to c, nothing beyond). -> (spec or None, valid); spec = ("lin", v) or ("cap", c, v)."""
    if x is None:
        return None, True
    if isinstance(x, dict):
        try:
            c, v = float(x["cap_mwh"]), float(x["eur_per_mwh"])
        except (KeyError, TypeError, ValueError):
            return None, False
        if not (np.isfinite(c) and np.isfinite(v)):
            return None, False
        return ("cap", float(min(10.0, max(0.0, c))), float(min(500.0, max(0.0, v)))), True
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None, False
    if not np.isfinite(x):
        return None, False
    return ("lin", float(min(500.0, max(0.0, x)))), True


def terminal_of(out) -> tuple:
    """Optional "terminal": a value of the energy left at 24:00 (solver objective only, never cash), one spec for
    stage 1b and stage 2 or {"s1b": x, "s2": y}; a spec is EUR/MWh (linear, clipped to [0, 500]) or
    {"cap_mwh": c, "eur_per_mwh": v} (concave, see _term1). (s1b, s2, valid); None = off."""
    t = out.get("terminal") if isinstance(out, dict) else None
    if t is None:
        return None, None, True
    if isinstance(t, dict) and ("s1b" in t or "s2" in t):
        a, b = t.get("s1b"), t.get("s2")
    else:
        a = b = t
    (sa, oka), (sb, okb) = _term1(a), _term1(b)
    return sa, sb, oka and okb


def terminal_value(spec, battery):
    """A terminal spec -> (bess TerminalValue or None, extra markets). Linear: bess's TerminalValue. Concave: no
    TerminalValue; a pseudo-market adds s in [0, cap], s <= end energy and v x s to the objective (an LP, exact)."""
    from bess.milp.model import TerminalValue

    if spec is None:
        return None, []
    if spec[0] == "lin":
        return TerminalValue(eur_per_mwh=spec[1]), []
    _, c, v = spec
    return None, [_CappedTerminal(min(c, float(battery.e_upper)), v)]


class _CappedTerminal:
    """Concave value of the end energy e[n]: v per MWh up to `cap`, nothing beyond (solver objective only)."""

    name = "terminal_cap"

    def __init__(self, cap: float, v: float):
        self.cap, self.v = cap, v

    def gate_closure_utc(self, delivery_day):
        return None

    def add_variables(self, lp, ctx) -> None:
        lp.add_var("s_term", 1, 0.0, self.cap)

    def add_occupancy_constraints(self, lp, ctx) -> None:
        lp.add_row([(lp.idx("s_term", 0), 1.0), (lp.idx("e", ctx.n), -1.0)], -np.inf, 0.0)

    def add_revenue(self, lp, ctx) -> None:
        lp.add_objective("s_term", self.v)

    def settle(self, schedule, realised_prices):
        return np.zeros(len(realised_prices))


def run_chain(job) -> dict:
    """One chain (period with warm-up) of one arm. Mirrors scripts/bid_plans.run_plan_quotes (bess v0.5.0)."""
    import sys

    sys.path.insert(0, str(HERE))
    from bess.core import calendar as cal
    from bess.core.config import profile_battery, profile_config
    from bess.core.markets.afrr import BLOCK_HOURS, N_BLOCKS, AFRRMarket
    from bess.core.markets.fcr import P_FACTOR, FCRMarket, band_hours, fcr_revenue
    from bess.forecasting.train import gate_forecaster
    from bess.input.afrr import AFRRPrices
    from bess.input.fcr import FCRPrices, block_of_steps
    from bess.input.markets import resolve_market
    from bess.input.prices import load_market_data
    from bess.milp.model import solve_schedule
    from bess.planning import lag_prices, learned_bids, plan_days

    name, candidate, period, out_dir, fill, root = job
    p0, p1 = period_days(period)
    days_res = plan_days("isea.yaml", p0 - dt.timedelta(days=WARMUP), p1)
    ctxs = contexts(days_res[0][0], p1)
    worker = Scheduled(candidate) if candidate and candidate.endswith(".json") else Worker(candidate)
    margin_h = 0.125
    v2, base = profile_config("isea.yaml")
    mspec = resolve_market(base)
    data = load_market_data(base)
    battery = profile_battery(v2)
    fcr, afrr = FCRPrices.load(None), AFRRPrices.load()
    fc = gate_forecaster(v2, qh_start=mspec.qh_start_date)
    market, pub = mspec.day_ahead_market(), mspec.publication_local
    p_vl = battery.p_max_mw / P_FACTOR
    avg = {d: (v["avg"]) for (d, di), v in afrr.table.items() if di == "POS"}
    avg_neg = {d: (v["avg"]) for (d, di), v in afrr.table.items() if di == "NEG"}
    kr = pl.read_parquet(Path(root) / "results/three_market/fcr_k.parquet")
    k_day = dict(zip(kr["day"].to_list(), kr["k"].to_list(), strict=True))
    learned = learned_bids(Path(root) / "results/bidding/afrr_capacity_bids.parquet")

    sched, rows, prods, e, prev = [], [], [], battery.e_init, None
    n_invalid = n_resized = 0
    for d, res in days_res:
        dt_h = cal.RESOLUTION_HOURS[res]
        real = data.series(res).day_prices(d)
        if prev != d - dt.timedelta(days=1):
            e = battery.e_init
        info = data.known_at(cal.gate_closure_utc(d, INFO_TIME), pub)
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
        (lbp, _), (lbn, _) = [learned.get((d, di_), (np.full(N_BLOCKS, np.nan),) * 2) for di_ in DIRS]
        bp = np.where(np.isfinite(lbp), lbp, bp)
        bn = np.where(np.isfinite(lbn), lbn, bn)
        k_fcr = k_day.get(d, 0.0)
        has_fcr = fp is not None

        def markets(y_fixed=None, c_fixed=None, vals=None, fp=fp, blk=blk, band_h=band_h, k_fcr=k_fcr, has_fcr=has_fcr):
            vp, vn = vals
            ms = [market]
            if has_fcr:
                fp1 = fp if y_fixed is not None else fp - k_fcr / p_vl
                ms.append(FCRMarket(blk, fp1, p_vl, y_fixed, band_h=band_h, split=True))
            ms.append(
                AFRRMarket(
                    blk,
                    vp,
                    vn,
                    fixed_pos=None if c_fixed is None else c_fixed[0],
                    fixed_neg=None if c_fixed is None else c_fixed[1],
                )
            )
            return ms

        out = worker(d, ctxs.get(d))
        bq = {"POS": bp, "NEG": bn}
        if out is None:
            q, v, valid = bq, bq, True
        else:
            q, v, valid = parse(out, bq)
        t1b, t2, tok = terminal_of(out)
        valid = valid and tok
        n_invalid += not valid
        (tv1b, xm1b), (tv2, xm2) = terminal_value(t1b, battery), terminal_value(t2, battery)
        qp, qn = q["POS"], q["NEG"]

        r1 = solve_schedule(f, dt_h, battery, markets(vals=(bp, bn)), e_init=e, e_final=None)
        mv = r1.market_vars or {}
        if "y_fcr" in mv:
            y = np.floor(np.clip(np.asarray(mv["y_fcr"], float), 0.0, 1.0) * p_vl / 0.1 + 1e-6) * 0.1 / p_vl
        else:
            y = np.zeros(N_BLOCKS, int)
        cp, cn = np.asarray(mv.get("c_pos", np.zeros(N_BLOCKS))), np.asarray(mv.get("c_neg", np.zeros(N_BLOCKS)))
        floored = bool("y_fcr" in mv and not np.allclose(y, mv["y_fcr"], atol=1e-6))
        same_v = np.allclose(v["POS"], bp, atol=1e-9) and np.allclose(v["NEG"], bn, atol=1e-9)
        if not same_v or t1b is not None:
            yf = y if has_fcr else None
            ms1b = markets(yf, None, (v["POS"], v["NEG"])) + xm1b
            r1b = solve_schedule(f, dt_h, battery, ms1b, e_init=e, e_final=None, terminal=tv1b)
            mv1 = r1b.market_vars or {}
            cp = np.asarray(mv1.get("c_pos", np.zeros(N_BLOCKS)))
            cn = np.asarray(mv1.get("c_neg", np.zeros(N_BLOCKS)))
            n_resized += 1
            floored = True  # stage 2 always re-solves after a re-sizing
        cp, cn = np.where(cp > 1e-6, cp, 0.0), np.where(cn > 1e-6, cn, 0.0)
        acc_p, acc_n = (qp <= mp * (1 - fill) + 1e-9), (qn <= mn * (1 - fill) + 1e-9)
        ap_, an_ = cp * acc_p, cn * acc_n
        r2 = r1
        if not np.allclose(ap_, cp) or not np.allclose(an_, cn) or floored or t2 is not None:
            yf = y if has_fcr else None
            try:
                ms2 = markets(yf, (ap_, an_), (bp, bn)) + xm2
                r2 = solve_schedule(f, dt_h, battery, ms2, e_init=e, e_final=None, terminal=tv2)
            except RuntimeError:
                fx = (ap_ * (1 - 1e-6), an_ * (1 - 1e-6))
                ms2 = markets(yf, fx, (bp, bn)) + xm2
                r2 = solve_schedule(f, dt_h, battery, ms2, e_init=e, e_final=None, terminal=tv2)
        s = r2.schedule
        rep_ = 4 if res == "hour" else 1
        e_q = np.repeat(s.e[:-1], rep_)
        if rep_ == 4:
            e_q = e_q + np.tile(np.arange(4) * 0.25, s.n) * np.repeat(np.diff(s.e), 4)
        bq_ = block_of_steps(d, 0.25)
        fcr_q = (
            y[bq_] * np.asarray(fr, float)[bq_] * p_vl / np.bincount(bq_, minlength=N_BLOCKS)[bq_]
            if has_fcr
            else np.zeros(len(bq_))
        )
        sched.append(
            pl.DataFrame(
                {
                    "day": d,
                    "q": np.arange(len(e_q)),
                    "p_plan_mw": np.repeat(s.p_dis - s.p_ch, rep_),
                    "e_plan": e_q,
                    "fcr_on": y[bq_] > 0,
                    "fcr_share": y[bq_].astype(float),
                    "fcr_eur_q": fcr_q.astype(float),
                    "afrr_pos_mw": ap_[bq_],
                    "afrr_neg_mw": an_[bq_],
                    "e_end_day": float(s.e[-1]),
                    "e_start_day": e,
                }
            )
        )
        da = float(np.sum(market.settle(s, real)))
        fcr_eur = fcr_revenue(y, fr, p_vl) if has_fcr else 0.0
        afrr_eur = float(BLOCK_HOURS * (np.sum(ap_ * qp) + np.sum(an_ * qn)))
        rows.append(
            {
                "day": d,
                "chain_start": prev != d - dt.timedelta(days=1),
                "e_start_mwh": e,
                "e_end_mwh": float(s.e[-1]),
                "da_eur": da,
                "fcr_eur": fcr_eur,
                "afrr_eur": afrr_eur,
                "net_plan_eur": da + fcr_eur + afrr_eur,
                "fcr_blocks": float(y.sum()),
                "afrr_pos_mw": float(cp.sum()),
                "afrr_neg_mw": float(cn.sum()),
                "afrr_offers": float(np.sum(cp > 0) + np.sum(cn > 0)),
                "afrr_accepted": float(np.sum(ap_ > 0) + np.sum(an_ > 0)),
                "mean_price": float(np.mean(real)),
                "decide_ok": valid and out is not None,
            }
        )
        for di, qq, vv, cc, mm, bb in (("POS", qp, v["POS"], cp, mp, bp), ("NEG", qn, v["NEG"], cn, mn, bn)):
            for b in range(N_BLOCKS):
                prods.append(
                    {
                        "day": d,
                        "dir": di,
                        "block": b,
                        "quote": float(qq[b]),
                        "value": float(vv[b]),
                        "bess_quote": float(bb[b]),
                        "offered_mw": float(cc[b]),
                        "accepted": bool(qq[b] <= mm[b] * (1 - fill) + 1e-9),
                        "marginal": float(mm[b]),
                    }
                )
        e, prev = float(np.clip(s.e[-1], battery.e_min, battery.e_upper)), d
    worker.close()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{name}_{period}"
    keep = pl.col("day") >= p0
    pl.concat(sched).filter(keep).with_columns(pl.lit(name).alias("plan")).write_parquet(out_dir / f"{tag}.parquet")
    pl.DataFrame(rows).filter(keep).with_columns(pl.lit(name).alias("plan")).write_parquet(
        out_dir / f"{tag}_daily.parquet"
    )
    pl.DataFrame(prods).filter(keep).write_parquet(out_dir / f"{tag}_products.parquet")
    return {
        "name": name,
        "period": period,
        "invalid_days": n_invalid,
        "resized_days": n_resized,
        "errors": [(str(d), m) for d, m in worker.errors[:5]],
        "n_errors": len(worker.errors),
    }


def run(arms: list[tuple[str, str | None]], periods: list[str], out_dir: Path, fill: float = 0.0, n_procs: int = 3):
    """arms: (name, candidate .py or None for bess). One chain per arm x period, in parallel."""
    from bess.core.config import REPO_ROOT as ROOT

    jobs = [(n, c, p, str(out_dir), fill, str(ROOT)) for n, c in arms for p in periods]
    with get_context("spawn").Pool(max(1, min(n_procs, len(jobs)))) as pool:
        return pool.map(run_chain, jobs)


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--periods", required=True, help="comma-separated, e.g. 2024Q2,2024Q3")
    ap.add_argument("--fill", type=float, default=0.0)
    ap.add_argument("--n-procs", type=int, default=3)
    ap.add_argument("arms", nargs="+", help="name=candidate.py, or bess")
    a = ap.parse_args()
    arms = [("bess", None) if x == "bess" else tuple(x.split("=", 1)) for x in a.arms]
    for r in run(arms, a.periods.split(","), Path(a.out), a.fill, a.n_procs):
        print(r)
