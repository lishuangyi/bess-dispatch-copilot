"""Phase 8: the plant, the deterministic tool server of the LLM-brain system (bess's interpreter).

The orchestrator (copilot.agent, the copilot interpreter) drives one chain of delivery days through this worker, one
JSON request per line on stdin, one JSON answer per line on stdout:

    {"op": "open_day", "day": "2025-01-08"}            -> the situation at D-1 08:30 (gate-time information only)
    {"op": "capacity_state"}                            -> energy, power, SoC band, FCR share, bess's offers
    {"op": "candidates", "ids": ["S2"], "constraint": "normal"} -> per strategy: offers, quotes, P(accepted), plan value
    {"op": "shadow_history", "policies": [...]}         -> settled shadow-chain statistics (days <= D - 3)
    {"op": "submit_reserve", "sid": "S2", "constraint": "normal"} -> the offers sent at the 09:00 gate
    {"op": "auction"}                                   -> the exchange: accepted MW (simulated 10:00)
    {"op": "plan_da", "posture": "as_planned"}          -> the DA draft (stage 2) for the validator
    {"op": "close_day"}                                 -> books the day, carries the end energy
    {"op": "finish", "out": "/dir", "name": "x", "keep_from": "2025-01-01"} -> run_chain-format parquet files

Power limits (docs/text_events_experiment.md, stage 1), all of them optional; without a limit a day runs as before:

    {"op": "set_limits", "snapshot_id": "...", "windows": [{"start_ms": .., "end_ms": .., "available_mw": 0.6}]}
    {"op": "cap_fcr"}                                   -> the FCR share, cut if the limits leave it no schedule
    {"op": "offer", "sid": "S2", "constraint": "normal"} -> the offers in full precision and their planned schedule
    {"op": "submit_none"}                               -> no aFRR offer at all
    {"op": "commitments"}                               -> FCR share, sent and accepted MW in full precision

An error answer carries kind "infeasible" (the solver proved that no schedule exists) or "error" (anything else). Every
answer repeats the "id" of its request.

Each day mirrors scripts/research/plans.run_chain step for step (stage 1 bess, stage 1b re-sizing with the strategy's
sizing value and terminal value, acceptance quote <= marginal x (1 - fill), stage 2 DA re-solve), so a fixed strategy
reproduces the research chains exactly. The planner never sees the day's marginal prices or realised DA prices: they
are held by the exchange and the books and leave this process only after the auction and in the finished files.

Strategies (docs/brain_system.md): S1 bess/bess, S2 carry_A/bess, S3 carry_concave/bess, S4 carry_backed/bess,
S5 bess/learner_ev, S6 carry_A/learner_ev; operating constraint normal, buffered (SoC 10-90 %) or conserve (<= 1 cycle).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import importlib.util
import json
import os
import sys
import traceback
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parent / "research"
sys.path.insert(0, str(RESEARCH))
import plans  # noqa: E402  (the research planner: contexts, parse, terminal_of, terminal_value)

POL = RESEARCH / "policies"
SHADOW = HERE.parents[1] / "results/brain/research/audit/net.parquet"
DIRS = ("POS", "NEG")
VERSION = "plant/3"

NO_AFRR = "S0"  # the last rung of the offer ladder; not a strategy a brain can choose
REGISTRY = {  # id -> (sizing policy or None for bess, quote rule)
    "S1": (None, "bess"),
    "S2": ("carry_A", "bess"),
    "S3": ("carry_concave", "bess"),
    "S4": ("carry_backed", "bess"),
    "S5": (None, "learner_ev"),
    "S6": ("carry_A", "learner_ev"),
    NO_AFRR: (None, "bess"),
}
CONSTRAINTS = {"normal": {}, "buffered": {"soc_min": 0.1, "soc_max": 0.9}, "conserve": {"max_cycles_per_day": 1.0}}
POSTURES = ("as_planned", "free_end", "concave_end")
SHADOW_POLICIES = {"S1": "bess", "S2": "carry_A", "S3": "carry_concave", "S4": "carry_backed", "S5": "quotes_B"}


class SolverFault(Exception):
    """Under a limit: the solver neither succeeded nor proved infeasibility. Not a RuntimeError, so nothing takes it for
    "no schedule exists"."""


class SlotCaps:
    """Available power per slot as rows of the MILP (a pseudo-market, like plans._CappedTerminal): in every slot t of
    block b with C[t] < P, p_dis[t] + c_pos[b] + P y_fcr[b] <= C[t] and p_ch[t] + c_neg[b] + P y_fcr[b] <= C[t]."""

    name = "slot_caps"

    def __init__(self, caps, block_of_step, p_max: float):
        self.caps, self.blk, self.p_max = caps, block_of_step, p_max

    def gate_closure_utc(self, delivery_day):
        return None

    def add_variables(self, lp, ctx) -> None:
        pass

    def add_occupancy_constraints(self, lp, ctx) -> None:
        for t in np.flatnonzero(self.caps < self.p_max):
            b = int(self.blk[t])
            fcr = [(lp.idx("y_fcr", b), self.p_max)] if "y_fcr" in lp.blocks else []
            for power, reserve in (("p_dis", "c_pos"), ("p_ch", "c_neg")):
                lp.add_row([(lp.idx(power, t), 1.0), (lp.idx(reserve, b), 1.0), *fcr], -np.inf, float(self.caps[t]))

    def add_revenue(self, lp, ctx) -> None:
        pass

    def settle(self, schedule, realised_prices):
        return np.zeros(len(realised_prices))


class ShareCap:
    """An upper bound of the FCR share per block as rows of the MILP: y_fcr[b] <= y_max[b]."""

    name = "share_cap"

    def __init__(self, y_max):
        self.y_max = y_max

    def gate_closure_utc(self, delivery_day):
        return None

    def add_variables(self, lp, ctx) -> None:
        pass

    def add_occupancy_constraints(self, lp, ctx) -> None:
        for b, y in enumerate(self.y_max):
            lp.add_row([(lp.idx("y_fcr", b), 1.0)], -np.inf, float(y))

    def add_revenue(self, lp, ctx) -> None:
        pass

    def settle(self, schedule, realised_prices):
        return np.zeros(len(realised_prices))


def _policy(name: str):
    spec = importlib.util.spec_from_file_location(f"pol_{name}", POL / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.decide


def proven_infeasible(e: Exception) -> bool:
    """solve_schedule's message for scipy's status 2, "infeasible"."""
    return str(e).startswith("MILP failed: status=2 ")


def _rt(x):
    """The JSON round trip the sandboxed worker applies to contexts and answers."""
    return json.loads(json.dumps(x, default=float))


def _f(x) -> float | None:
    return None if x is None or x != x else round(float(x), 4)


class Plant:
    def __init__(self, start: str, end: str, fill: float = 0.0, info_time: str = "12:00", warmup: int = plans.WARMUP):
        plans.INFO_TIME = info_time
        from bess.core.config import REPO_ROOT as ROOT
        from bess.core.config import profile_battery, profile_config
        from bess.core.markets.fcr import P_FACTOR
        from bess.forecasting.train import gate_forecaster
        from bess.input.afrr import AFRRPrices
        from bess.input.fcr import FCRPrices
        from bess.input.markets import resolve_market
        from bess.input.prices import load_market_data
        from bess.planning import learned_bids, plan_days

        self.info_time, self.fill = info_time, fill
        p0, p1 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        self.days = dict(plan_days("isea.yaml", p0 - dt.timedelta(days=warmup), p1))
        self.ctxs = plans.contexts(min(self.days), p1)
        v2, base = profile_config("isea.yaml")
        self.mspec = resolve_market(base)
        self.data = load_market_data(base)
        self.battery = profile_battery(v2)
        self.fcr, self.afrr = FCRPrices.load(None), AFRRPrices.load()
        self.fc = gate_forecaster(v2, qh_start=self.mspec.qh_start_date)
        self.market, self.pub = self.mspec.day_ahead_market(), self.mspec.publication_local
        self.p_vl = self.battery.p_max_mw / P_FACTOR
        self.avg = {d: v["avg"] for (d, di), v in self.afrr.table.items() if di == "POS"}
        self.avg_neg = {d: v["avg"] for (d, di), v in self.afrr.table.items() if di == "NEG"}
        kr = pl.read_parquet(Path(ROOT) / "results/three_market/fcr_k.parquet")
        self.k_day = dict(zip(kr["day"].to_list(), kr["k"].to_list(), strict=True))
        self.learned = learned_bids(Path(ROOT) / "results/bidding/afrr_capacity_bids.parquet")
        self.pol = {n: _policy(n) for n in ("carry_A", "carry_concave", "carry_backed", "quotes_B")}
        self.state = {n: {} for n in self.pol}  # each policy's own `state`, as the sandboxed worker keeps it
        self.sched, self.rows, self.prods = [], [], []
        self.e, self.prev, self.today = self.battery.e_init, None, None
        self._shadow = None

    # ------------------------------------------------------------------ the day
    def open_day(self, day: str) -> dict:
        from bess.core import calendar as cal
        from bess.core.markets.afrr import N_BLOCKS
        from bess.core.markets.fcr import band_hours
        from bess.input.fcr import block_of_steps
        from bess.planning import lag_prices

        d = dt.date.fromisoformat(day)
        res = self.days[d]
        dt_h = cal.RESOLUTION_HOURS[res]
        if self.prev != d - dt.timedelta(days=1):
            self.e = self.battery.e_init
        info = self.data.known_at(cal.gate_closure_utc(d, self.info_time), self.pub)
        f = self.fc.predict(d, info, res)
        blk = block_of_steps(d, dt_h)
        band_h = band_hours(d) + 0.125
        past = self.fcr.known_for(d, 7)
        prv = d - dt.timedelta(days=1)
        fp = past[prv] if prv in past else (np.mean(np.stack(list(past.values())), axis=0) if past else None)
        lp_, ln_ = lag_prices(self.avg, d), lag_prices(self.avg_neg, d)
        bp = np.zeros(N_BLOCKS) if lp_ is None else 0.8 * lp_
        bn = np.zeros(N_BLOCKS) if ln_ is None else 0.8 * ln_
        (lbp, _), (lbn, _) = [self.learned.get((d, di), (np.full(N_BLOCKS, np.nan),) * 2) for di in DIRS]
        bp, bn = np.where(np.isfinite(lbp), lbp, bp), np.where(np.isfinite(lbn), lbn, bn)
        t = dict(
            d=d,
            res=res,
            dt_h=dt_h,
            f=f,
            blk=blk,
            band_h=band_h,
            fp=fp,
            has_fcr=fp is not None,
            k_fcr=self.k_day.get(d, 0.0),
            bq={"POS": bp, "NEG": bn},
            ctx=self.ctxs.get(d),
            cand={},
            chosen=None,
            caps=None,  # per-slot available power while a limit is active; set after stage 1 (FCR: see cap_fcr)
            fcr_cut=False,
            snapshot_id=None,
            statuses=[],
        )
        self.today = t
        r1 = self._solve(f, dt_h, self.battery, self._markets(vals=(bp, bn)), e_init=self.e, e_final=None)
        mv = r1.market_vars or {}
        if "y_fcr" in mv:
            y = self._floor_share(mv["y_fcr"])
        else:
            y = np.zeros(N_BLOCKS, int)
        t.update(
            r1=r1,
            y=y,
            floored0=bool("y_fcr" in mv and not np.allclose(y, mv["y_fcr"], atol=1e-6)),
            cp1=np.asarray(mv.get("c_pos", np.zeros(N_BLOCKS))),
            cn1=np.asarray(mv.get("c_neg", np.zeros(N_BLOCKS))),
        )
        return self.situation()

    def _floor_share(self, y) -> np.ndarray:
        """The share rounded down to whole 0.1 MW."""
        return np.floor(np.clip(np.asarray(y, float), 0.0, 1.0) * self.p_vl / 0.1 + 1e-6) * 0.1 / self.p_vl

    def cap_fcr(self) -> dict:
        """M9 of phase 3D, at the FCR gate: the frozen share stays if it has a schedule without aFRR under the active
        limits. If not, stage 1 is solved again under them with the frozen share as upper bound. Never raised."""
        from bess.core.markets.afrr import N_BLOCKS

        t = self.today
        y0, vals, zero = t["y"], (t["bq"]["POS"], t["bq"]["NEG"]), (np.zeros(N_BLOCKS), np.zeros(N_BLOCKS))
        if t["caps"] is not None and t["has_fcr"] and np.any(y0 > 0):
            kw = dict(e_init=self.e, e_final=None)
            try:
                self._solve(t["f"], t["dt_h"], self.battery, self._markets(y0, zero, vals), **kw)
            except RuntimeError:  # proven: no schedule (anything else is a SolverFault)
                ms = [*self._markets(vals=vals), ShareCap(y0)]
                r1 = self._solve(t["f"], t["dt_h"], self.battery, ms, **kw)
                mv = r1.market_vars
                y = np.minimum(self._floor_share(mv["y_fcr"]), y0)
                cp1, cn1 = np.asarray(mv["c_pos"]), np.asarray(mv["c_neg"])
                t.update(y=y, r1=r1, cp1=cp1, cn1=cn1, floored0=True, fcr_cut=True, cand={})
        return {
            "fcr_share_before": [float(x) for x in y0],
            "fcr_share": [float(x) for x in t["y"]],
            "cut": t["fcr_cut"],
        }

    def _markets(self, y_fixed=None, c_fixed=None, vals=None) -> list:
        from bess.core.markets.afrr import AFRRMarket
        from bess.core.markets.fcr import FCRMarket

        t = self.today
        vp, vn = vals
        ms = [self.market]
        if t["has_fcr"]:
            fp1 = t["fp"] if y_fixed is not None else t["fp"] - t["k_fcr"] / self.p_vl
            ms.append(FCRMarket(t["blk"], fp1, self.p_vl, y_fixed, band_h=t["band_h"], split=True))
        ms.append(
            AFRRMarket(
                t["blk"],
                vp,
                vn,
                fixed_pos=None if c_fixed is None else c_fixed[0],
                fixed_neg=None if c_fixed is None else c_fixed[1],
            )
        )
        if t["caps"] is not None:
            ms.append(SlotCaps(t["caps"], t["blk"], self.battery.p_max_mw))
        return ms

    def _solve(self, *args, **kw):
        """solve_schedule, which raises RuntimeError without a solution vector. Under a limit only status 0 is a success
        and only status 2 counts as infeasible; anything else is a SolverFault."""
        from bess.milp.model import solve_schedule

        limited = self.today["caps"] is not None
        try:
            r = solve_schedule(*args, **kw)
        except RuntimeError as e:
            if limited and not proven_infeasible(e):
                raise SolverFault(str(e)) from e
            raise
        self.today["statuses"].append(r.status)
        if limited and r.status != 0:
            raise SolverFault(f"status={r.status} {r.message}")
        return r

    def _starts_ms(self) -> np.ndarray:
        """UTC start of every slot of the day."""
        from bess.core import calendar as cal

        return cal.day_index(self.today["d"], self.today["dt_h"]).astype("int64")

    def set_limits(self, snapshot_id: str, windows: list[dict]) -> dict:
        """Replace the active limits of the day. Every option evaluated under the old ones is dropped; offers already
        sent are not. A window limits every slot it overlaps; no window below rated power means no limit."""
        t, p_max = self.today, self.battery.p_max_mw
        a = self._starts_ms()
        b = a + round(t["dt_h"] * 3_600_000)
        caps = np.full(len(a), float(p_max))
        for w in windows:
            hit = (a < w["end_ms"]) & (b > w["start_ms"])
            caps[hit] = np.minimum(caps[hit], w["available_mw"])
        t.update(caps=caps if (caps < p_max).any() else None, snapshot_id=snapshot_id, cand={})
        return {
            "snapshot_id": snapshot_id,
            "dt_h": t["dt_h"],
            "limited_slots": int((caps < p_max).sum()),
            "caps_mw": [float(x) for x in caps] if t["caps"] is not None else None,
        }

    def situation(self) -> dict:
        t, c = self.today, self.today["ctx"] or {}
        f = np.asarray(t["f"], float)
        hours = np.arange(len(f)) * t["dt_h"]
        eve = f[(hours >= 17) & (hours < 21)]
        return {
            "day": t["d"].isoformat(),
            "weekday": c.get("weekday"),
            "month": t["d"].month,
            "holiday": c.get("holiday"),
            "da_prev": {k: _f(v) for k, v in (c.get("da_prev") or {}).items()},
            "weather": {k: _f(v) for k, v in (c.get("weather") or {}).items()},
            "forecast": {
                "mean": _f(f.mean()),
                "min": _f(f.min()),
                "max": _f(f.max()),
                "evening_17_21": _f(eve.mean()) if eve.size else None,
                "spread_max_mean": _f(f.max() - f.mean()),
            },
            "e_start_mwh": _f(self.e),
            "context_complete": t["ctx"] is not None,
        }

    def capacity_state(self) -> dict:
        t, b = self.today, self.battery
        return {
            "e_start_mwh": _f(self.e),
            "p_max_mw": b.p_max_mw,
            "e_max_mwh": b.e_max_mwh,
            "soc_band": [b.soc_min, b.soc_max],
            "max_cycles_per_day": b.max_cycles_per_day,
            "fcr_share": [_f(v) for v in t["y"]],
            "fcr_mw": [_f(v * self.p_vl) for v in t["y"]],
            "bess_offer_pos_mw": [_f(v) for v in t["cp1"]],
            "bess_offer_neg_mw": [_f(v) for v in t["cn1"]],
            "bess_quote_pos": [_f(v) for v in t["bq"]["POS"]],
            "bess_quote_neg": [_f(v) for v in t["bq"]["NEG"]],
        }

    # ------------------------------------------------------------------ strategies
    def _decide(self, name: str, ctx: dict):
        return _rt(self.pol[name](_rt(ctx), self.state[name]))

    def strategy_out(self, sid: str):
        """The strategy's decide answer for today, as the research chains see it (None = bess's own)."""
        sizing, quotes = REGISTRY[sid]
        ctx = self.today["ctx"]
        if ctx is None:
            return None
        out = self._decide(sizing, ctx) if sizing else None
        if quotes == "bess":
            return out
        qo = self._decide("quotes_B", ctx)
        if out is None:
            return qo
        for di in DIRS:
            if isinstance(out.get(di), dict) and isinstance(qo.get(di), dict):
                out[di]["quote"] = qo[di]["quote"]
        return out

    def _evaluate(self, sid: str, constraint: str) -> dict:
        from bess.core.markets.afrr import N_BLOCKS

        key = (sid, constraint)
        t = self.today
        if key in t["cand"]:
            return t["cand"][key]
        # each policy keeps its state across days in the research chains; evaluate a strategy once per day
        out = self.strategy_out(sid)
        bq = t["bq"]
        q, v, valid = (bq, bq, True) if out is None else plans.parse(out, bq)
        t1b, t2, tok = plans.terminal_of(out)
        bat = self._constrained(constraint)
        (tv1b, xm1b) = plans.terminal_value(t1b, bat)
        cp, cn, floored, r = t["cp1"], t["cn1"], t["floored0"], t["r1"]
        zero = (np.zeros(N_BLOCKS), np.zeros(N_BLOCKS)) if sid == NO_AFRR else None
        same_v = np.allclose(v["POS"], bq["POS"], atol=1e-9) and np.allclose(v["NEG"], bq["NEG"], atol=1e-9)
        resized = not same_v or t1b is not None or constraint != "normal" or t["caps"] is not None or zero is not None
        resized = resized or t["fcr_cut"]  # stage 1's schedule belongs to another share
        if resized:
            yf = t["y"] if t["has_fcr"] else None
            r = self._solve(
                t["f"],
                t["dt_h"],
                bat,
                self._markets(yf, zero, (v["POS"], v["NEG"])) + xm1b,
                e_init=self.e,
                e_final=None,
                terminal=tv1b,
            )
            mv1 = r.market_vars or {}
            cp = np.asarray(mv1.get("c_pos", np.zeros(N_BLOCKS)))
            cn = np.asarray(mv1.get("c_neg", np.zeros(N_BLOCKS)))
            floored = True
        cp, cn = np.where(cp > 1e-6, cp, 0.0), np.where(cn > 1e-6, cn, 0.0)
        c = dict(
            sid=sid,
            constraint=constraint,
            out=out,
            q=q,
            v=v,
            valid=valid and tok,
            t2=t2,
            bat=bat,
            cp=cp,
            cn=cn,
            floored=floored,
            r=r,
            resized=resized,
        )
        t["cand"][key] = c
        return c

    def _constrained(self, constraint: str):
        """The battery under an operating constraint. A SoC band the day starts outside of is widened to the start
        level for that day (the battery cannot be inside it at 00:00), so it never moves further out."""
        kw = dict(CONSTRAINTS[constraint])
        if "soc_min" in kw:
            soc0 = self.e / self.battery.e_max_mwh
            kw["soc_min"] = min(kw["soc_min"], max(self.battery.soc_min, soc0))
            kw["soc_max"] = max(kw["soc_max"], min(self.battery.soc_max, soc0))
        return dataclasses.replace(self.battery, **kw)

    def candidates(self, ids: list[str], constraint: str = "normal") -> dict:
        t = self.today
        f = np.asarray(t["f"], float)
        res = {}
        for sid in ids:
            try:
                c = self._evaluate(sid, constraint)
            except RuntimeError:  # the planner has no schedule under this constraint today: not an option
                res[sid] = {"strategy": sid, "constraint": constraint, "feasible": False}
                continue
            s = c["r"].schedule
            pa = {di: self._p_acc(di, c["q"][di]) for di in DIRS}
            exp_pay = float(
                sum(
                    4.0 * c[k][b] * c["q"][di][b] * (pa[di][b] if pa[di][b] is not None else 1.0)
                    for di, k in (("POS", "cp"), ("NEG", "cn"))
                    for b in range(6)
                )
            )
            res[sid] = {
                "strategy": sid,
                "constraint": constraint,
                "feasible": True,
                "valid": c["valid"],
                "resized": c["resized"],
                "offer_pos_mw": [_f(x) for x in c["cp"]],
                "offer_neg_mw": [_f(x) for x in c["cn"]],
                "quote_pos": [_f(x) for x in c["q"]["POS"]],
                "quote_neg": [_f(x) for x in c["q"]["NEG"]],
                "p_acc_pos": [_f(x) for x in pa["POS"]],
                "p_acc_neg": [_f(x) for x in pa["NEG"]],
                "expected_afrr_pay_eur": _f(exp_pay),
                "planned_da_eur_forecast": _f(np.sum(f * (s.p_dis - s.p_ch)) * t["dt_h"]),
                "planned_e_end_mwh": _f(s.e[-1]),
                "overnight_pos_mw": _f(c["cp"][5]),
                "terminal_s2": None if c["t2"] is None else list(c["t2"]),
            }
        return res

    def _p_acc(self, di: str, quotes) -> list:
        """The learner's P(accepted) at each quote (interpolated on the 19 quantile levels; None if unknown)."""
        c = self.today["ctx"]
        out = []
        for b in range(6):
            p = next((p for p in (c or {}).get("products", []) if p["dir"] == di and int(p["block"]) == b), None)
            if p is None or p["p_acc"] is None:
                out.append(None)
                continue
            out.append(float(np.interp(quotes[b], p["levels"], p["p_acc"])))
        return out

    def shadow_history(self, policies: list[str]) -> dict:
        """Settled shadow-chain results (fill 0, delivery replay) of days <= D - 3: the latest settled at D-1 08:30."""
        if self._shadow is None:
            self._shadow = (
                pl.read_parquet(SHADOW)
                .filter(pl.col("fill") == 0.0)
                .pivot(on="policy", index="day", values="net")
                .sort("day")
            )
        d = self.today["d"]
        w = self._shadow.filter(pl.col("day") <= d - dt.timedelta(days=3)).tail(56)
        out = {"settled_through": str(w["day"].max()) if w.height else None, "policies": {}}
        if w.height < 56:
            return out | {"note": "fewer than 56 settled days"}
        l28, p28 = w.tail(28), w.head(28)
        for sid in policies:
            name = SHADOW_POLICIES.get(sid)
            if name is None:
                out["policies"][sid] = None
                continue
            dl = (l28[name] - l28["bess"]).to_numpy()
            weeks = [float(dl[i * 7 : (i + 1) * 7].mean()) for i in range(4)]
            out["policies"][sid] = {
                "l28_net": _f(l28[name].mean()),
                "p28_net": _f(p28[name].mean()),
                "l28_vs_bess": _f(dl.mean()),
                "p28_vs_bess": _f((p28[name] - p28["bess"]).mean()),
                "weekly_vs_bess": [_f(x) for x in weeks],
                "l28_vs_bess_without_best_week": _f((sum(weeks) - max(weeks)) / 3),
            }
        return out

    # ------------------------------------------------------------------ gates
    def submit_reserve(self, sid: str, constraint: str = "normal") -> dict:
        c = self._evaluate(sid, constraint)
        self.today["chosen"] = c
        return {
            "strategy": sid,
            "constraint": constraint,
            "offer_pos_mw": [_f(x) for x in c["cp"]],
            "offer_neg_mw": [_f(x) for x in c["cn"]],
            "quote_pos": [_f(x) for x in c["q"]["POS"]],
            "quote_neg": [_f(x) for x in c["q"]["NEG"]],
        }

    def offer(self, sid: str, constraint: str = "normal") -> dict:
        """What would be sent for an option, in full precision, and the schedule that carries all of it: the offer
        check's input. Nothing is sent."""
        c = self._evaluate(sid, constraint)
        return {
            "snapshot_id": self.today["snapshot_id"],
            "fcr_share": [float(x) for x in self.today["y"]],
            "offer_pos_mw": [float(x) for x in c["cp"]],
            "offer_neg_mw": [float(x) for x in c["cn"]],
            "draft": self._draft(c["r"].schedule, c["cp"], c["cn"], c["bat"], "as_planned", False),
        }

    def submit_none(self) -> dict:
        """No aFRR offer. Needs no schedule: the frozen FCR share may be impossible to hold under the limit."""
        t = self.today
        z = np.zeros(len(t["cp1"]))
        t["chosen"] = dict(
            sid=NO_AFRR,
            constraint="normal",
            out=None,
            q=t["bq"],
            v=t["bq"],
            valid=True,
            t2=None,
            bat=self.battery,
            cp=z,
            cn=z,
            floored=True,  # stage 1's schedule holds reserves that are not offered: always re-solve
        )
        return {"strategy": NO_AFRR, "constraint": "normal", "offer_pos_mw": z.tolist(), "offer_neg_mw": z.tolist()}

    def commitments(self) -> dict:
        """The day's commitments as the gate and the exchange hold them, in full precision."""
        t, c = self.today, self.today["chosen"]
        return {
            "fcr_share": [float(x) for x in t["y"]],
            "offer_pos_mw": [float(x) for x in c["cp"]],
            "offer_neg_mw": [float(x) for x in c["cn"]],
            "accepted_pos_mw": [float(x) for x in t["ap"]] if "ap" in t else None,
            "accepted_neg_mw": [float(x) for x in t["an"]] if "an" in t else None,
            "solver_statuses": sorted(set(t["statuses"])),
        }

    def auction(self) -> dict:
        """The exchange (simulated 10:00): accepted if quote <= marginal x (1 - fill); pay as bid."""
        t, c = self.today, self.today["chosen"]
        d = t["d"]
        mp, mn = self.afrr.get(d, "POS", "marginal"), self.afrr.get(d, "NEG", "marginal")
        acc_p = c["q"]["POS"] <= mp * (1 - self.fill) + 1e-9
        acc_n = c["q"]["NEG"] <= mn * (1 - self.fill) + 1e-9
        t.update(mp=mp, mn=mn, ap=c["cp"] * acc_p, an=c["cn"] * acc_n)
        return {
            "accepted_pos_mw": [_f(x) for x in t["ap"]],
            "accepted_neg_mw": [_f(x) for x in t["an"]],
            "marginal_pos": [_f(x) for x in mp],
            "marginal_neg": [_f(x) for x in mn],
            "pay_eur": _f(4.0 * (np.sum(t["ap"] * c["q"]["POS"]) + np.sum(t["an"] * c["q"]["NEG"]))),
        }

    def plan_da(self, posture: str = "as_planned", p_max_mw: float | None = None) -> dict:
        """The DA draft with the committed reserves; p_max_mw: an asset derate known before the DA gate."""
        t, c = self.today, self.today["chosen"]
        bat = c["bat"] if p_max_mw is None else dataclasses.replace(c["bat"], p_max_mw=min(c["bat"].p_max_mw, p_max_mw))
        t2 = c["t2"]
        if posture == "free_end":
            t2 = None
        elif posture == "concave_end":
            t2, _, _ = plans.terminal_of(self._decide_concave())
        tv2, xm2 = plans.terminal_value(t2, bat)
        ap_, an_, cp, cn = t["ap"], t["an"], c["cp"], c["cn"]
        r2, relaxed = t["r1"], False  # as run_chain: stage 1's schedule unless stage 2 re-solves
        fresh = c["floored"] or t2 is not None or p_max_mw or t["caps"] is not None
        if not np.allclose(ap_, cp) or not np.allclose(an_, cn) or fresh:
            yf = t["y"] if t["has_fcr"] else None
            bp, bn = t["bq"]["POS"], t["bq"]["NEG"]
            try:
                r2 = self._solve(
                    t["f"],
                    t["dt_h"],
                    bat,
                    self._markets(yf, (ap_, an_), (bp, bn)) + xm2,
                    e_init=self.e,
                    e_final=None,
                    terminal=tv2,
                )
            except RuntimeError:
                fx = (ap_ * (1 - 1e-6), an_ * (1 - 1e-6))
                r2 = self._solve(
                    t["f"],
                    t["dt_h"],
                    bat,
                    self._markets(yf, fx, (bp, bn)) + xm2,
                    e_init=self.e,
                    e_final=None,
                    terminal=tv2,
                )
                relaxed = True
        t["r2"], t["posture"] = r2, posture
        return self._draft(r2.schedule, ap_, an_, bat, posture, relaxed)

    def _draft(self, s, pos, neg, bat, posture: str, relaxed: bool) -> dict:
        """A schedule with the reserve it carries, as the validator adapter reads it (copilot.agent.check)."""
        t = self.today
        return {
            "day": t["d"].isoformat(),
            "resolution": t["res"],
            "dt_h": t["dt_h"],
            "posture": posture,
            "starts_ms": [int(x) for x in self._starts_ms()],
            "forecast": [float(x) for x in t["f"]],
            "p_ch_mw": [float(x) for x in s.p_ch],
            "p_dis_mw": [float(x) for x in s.p_dis],
            "e_mwh": [float(x) for x in s.e],
            "e_start_mwh": float(self.e),
            "fcr_share": [float(x) for x in t["y"]],
            "afrr_pos_mw": [float(x) for x in pos],
            "afrr_neg_mw": [float(x) for x in neg],
            "band_h": float(t["band_h"]),
            "reserves_relaxed": relaxed,
            "planned_da_eur_forecast": float(np.sum(np.asarray(t["f"], float) * (s.p_dis - s.p_ch)) * t["dt_h"]),
            "planned_e_end_mwh": float(s.e[-1]),
            "battery": dataclasses.asdict(bat),
        }

    def _decide_concave(self) -> dict:
        ctx = self.today["ctx"]
        return {} if ctx is None else _rt(self.pol["carry_concave"](_rt(ctx), {}))

    def close_day(self) -> dict:
        """Books the day as plans.run_chain does and carries the end energy into the next day."""
        from bess.core.markets.afrr import BLOCK_HOURS, N_BLOCKS
        from bess.core.markets.fcr import fcr_revenue
        from bess.input.fcr import block_of_steps

        t, c = self.today, self.today["chosen"]
        d, s, y = t["d"], t["r2"].schedule, t["y"]
        real = self.data.series(t["res"]).day_prices(d)
        fr = self.fcr.realised(d)
        rep_ = 4 if t["res"] == "hour" else 1
        e_q = np.repeat(s.e[:-1], rep_)
        if rep_ == 4:
            e_q = e_q + np.tile(np.arange(4) * 0.25, s.n) * np.repeat(np.diff(s.e), 4)
        bq_ = block_of_steps(d, 0.25)
        fcr_q = (
            y[bq_] * np.asarray(fr, float)[bq_] * self.p_vl / np.bincount(bq_, minlength=N_BLOCKS)[bq_]
            if t["has_fcr"]
            else np.zeros(len(bq_))
        )
        ap_, an_, qp, qn = t["ap"], t["an"], c["q"]["POS"], c["q"]["NEG"]
        self.sched.append(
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
                    "e_start_day": self.e,
                }
            )
        )
        da = float(np.sum(self.market.settle(s, real)))
        fcr_eur = fcr_revenue(y, fr, self.p_vl) if t["has_fcr"] else 0.0
        afrr_eur = float(BLOCK_HOURS * (np.sum(ap_ * qp) + np.sum(an_ * qn)))
        cp, cn = c["cp"], c["cn"]
        self.rows.append(
            {
                "day": d,
                "chain_start": self.prev != d - dt.timedelta(days=1),
                "e_start_mwh": self.e,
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
                "decide_ok": c["valid"] and c["out"] is not None,
                "strategy": c["sid"],
                "constraint": c["constraint"],
                "posture": t["posture"],
            }
        )
        for di, qq, vv, cc, mm, bb in (
            ("POS", qp, c["v"]["POS"], cp, t["mp"], t["bq"]["POS"]),
            ("NEG", qn, c["v"]["NEG"], cn, t["mn"], t["bq"]["NEG"]),
        ):
            for b in range(N_BLOCKS):
                self.prods.append(
                    {
                        "day": d,
                        "dir": di,
                        "block": b,
                        "quote": float(qq[b]),
                        "value": float(vv[b]),
                        "bess_quote": float(bb[b]),
                        "offered_mw": float(cc[b]),
                        "accepted": bool(qq[b] <= mm[b] * (1 - self.fill) + 1e-9),
                        "marginal": float(mm[b]),
                    }
                )
        self.e, self.prev = float(np.clip(s.e[-1], self.battery.e_min, self.battery.e_upper)), d
        return {"day": d.isoformat(), "e_end_mwh": _f(self.e)}

    def finish(self, out: str, name: str, keep_from: str) -> dict:
        o = Path(out)
        o.mkdir(parents=True, exist_ok=True)
        keep = pl.col("day") >= dt.date.fromisoformat(keep_from)
        tag = f"{name}_plan"
        pl.concat(self.sched).filter(keep).with_columns(pl.lit(name).alias("plan")).write_parquet(o / f"{tag}.parquet")
        pl.DataFrame(self.rows).filter(keep).with_columns(pl.lit(name).alias("plan")).write_parquet(
            o / f"{tag}_daily.parquet"
        )
        pl.DataFrame(self.prods).filter(keep).write_parquet(o / f"{name}_products.parquet")
        return {"files": [str(o / f"{tag}.parquet"), str(o / f"{tag}_daily.parquet")]}


def answer_channel():
    """The stream of the answers. Native code (HiGHS) may print to file descriptor 1, so the answers get a private copy
    of it, and descriptor 1 is pointed at stderr."""
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    return out


def main() -> None:
    channel = answer_channel()

    def answer(**kw) -> None:
        channel.write(json.dumps(kw, default=float) + "\n")
        channel.flush()

    init = json.loads(sys.stdin.readline())
    try:
        p = Plant(init["start"], init["end"], init.get("fill", 0.0), init.get("info_time", "12:00"))
        answer(id=init.get("id"), ok=True, version=VERSION, days=sorted(str(d) for d in p.days))
    except Exception:
        answer(id=init.get("id"), ok=False, error=traceback.format_exc(limit=4))
        return
    for line in sys.stdin:
        req = json.loads(line)
        op, n = req.pop("op"), req.pop("id", None)
        try:
            fn = {
                "open_day": p.open_day,
                "capacity_state": p.capacity_state,
                "candidates": p.candidates,
                "shadow_history": p.shadow_history,
                "set_limits": p.set_limits,
                "cap_fcr": p.cap_fcr,
                "offer": p.offer,
                "submit_reserve": p.submit_reserve,
                "submit_none": p.submit_none,
                "auction": p.auction,
                "commitments": p.commitments,
                "plan_da": p.plan_da,
                "close_day": p.close_day,
                "finish": p.finish,
            }[op]
            answer(id=n, ok=True, out=fn(**req))
        except Exception as e:
            kind = "infeasible" if isinstance(e, RuntimeError) and proven_infeasible(e) else "error"
            answer(id=n, ok=False, kind=kind, error=traceback.format_exc(limit=4))


if __name__ == "__main__":
    main()
