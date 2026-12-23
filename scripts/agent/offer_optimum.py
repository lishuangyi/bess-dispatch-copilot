"""Phase 3B, check P8: the offers under an early limit are not needlessly small (bess's interpreter).

    ~/code/BESS/.venv/bin/python scripts/agent/offer_optimum.py DIR

Solves the offer problem of every E branch in DIR (copilot.agent.episodes) again with a formulation of its own: scipy's
MILP written from the rules in copilot.validator's docstring, the stored energy as cumulative sums instead of variables.
From the plant it takes only the inputs of the problem: forecast, the option's sizing values and its value of the
midnight energy. Then it values the submitted offers and their schedule with the same objective and compares.
"""

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

sys.path.insert(0, str(Path(__file__).resolve().parent))
import plant as pt  # noqa: E402  (inputs only)

GAP, TOL_EUR = 1e-4, 0.01  # relative gap of each of the two solvers, absolute tolerance


def optimum(f, dt_h, blk, caps, bat, y, e0, values, terminal, band_mwh):
    """max DA revenue - degradation + 4 h x value x reserve + value of the midnight energy.

    -> (EUR or None if infeasible, objective coefficients)."""
    n, p_max = len(f), bat.p_max_mw
    ch, dis, u, cp, cn, s = (slice(a, b) for a, b in _layout(n))
    m = s.stop
    val_e, cap_e = (0.0, 0.0) if terminal is None else (terminal[-1], bat.e_upper)
    if terminal is not None and terminal[0] != "lin":
        cap_e = min(terminal[1], bat.e_upper)
    gain = np.zeros(m)
    gain[ch], gain[dis] = -f * dt_h, (f - bat.c_deg_eur_per_mwh) * dt_h
    gain[cp], gain[cn], gain[s] = 4.0 * values["POS"], 4.0 * values["NEG"], val_e

    unit = np.eye(m)
    onto = np.zeros((n, 6))
    onto[np.arange(n), blk] = 1.0  # slot -> block
    level = np.zeros((n + 1, m))  # stored energy at every point, minus e0
    level[1:, ch] = np.tril(np.full((n, n), bat.eta_ch * dt_h))
    level[1:, dis] = -np.tril(np.full((n, n), dt_h / bat.eta_dis))
    fcr = y[blk] * p_max
    lo_gap, hi_gap = max(0.0, band_mwh - bat.e_min), max(0.0, bat.e_upper - (bat.e_max_mwh - band_mwh))

    rows = [  # (matrix, upper bound)
        (unit[ch] - p_max * unit[u], np.zeros(n)),
        (unit[dis] + p_max * unit[u], np.full(n, p_max)),
        (unit[dis] + onto @ unit[cp], caps - fcr),
        (unit[ch] + onto @ unit[cn], caps - fcr),
        (level, np.full(n + 1, bat.e_upper - e0)),
        (-level, np.full(n + 1, e0 - bat.e_min)),
        (unit[s] - level[-1:], np.array([e0])),
    ]
    for end in (level[:-1], level[1:]):  # an hour of full activation behind the reserve, at both ends of a slot
        rows.append((onto @ unit[cp] / bat.eta_dis - end, e0 - bat.e_min - y[blk] * lo_gap))
        rows.append((onto @ unit[cn] * bat.eta_ch + end, bat.e_upper - e0 - y[blk] * hi_gap))
    if bat.max_cycles_per_day is not None:
        through = np.zeros((1, m))
        if bat.cycle_basis == "discharge":
            through[0, dis] = dt_h
        else:
            through[0, ch] = bat.eta_ch * dt_h
        rows.append((through, np.array([bat.max_cycles_per_day * bat.e_max_mwh])))
    whole = np.zeros(m)
    whole[u] = 1
    top = np.full(m, p_max)
    top[u], top[s] = 1.0, cap_e
    con = LinearConstraint(np.vstack([a for a, _ in rows]), -np.inf, np.concatenate([b for _, b in rows]))
    r = milp(-gain, constraints=con, integrality=whole, bounds=Bounds(0.0, top), options={"mip_rel_gap": GAP})
    if r.status == 2:
        return None, gain
    if r.status != 0:
        raise RuntimeError(f"status {r.status}: {r.message}")
    return float(-r.fun), gain


def _layout(n):
    at = np.cumsum([0, n, n, n, 6, 6, 1])
    return zip(at[:-1], at[1:], strict=True)


def tool(tr, op):
    return [r["payload"] for r in tr if r["kind"] == "tool" and r["payload"]["op"] == op]


def main() -> None:
    out = Path(sys.argv[1])
    paths = sorted(out.glob("**/branches/*_E.jsonl"))
    traces = {p.stem: [json.loads(x) for x in p.read_text().splitlines()] for p in paths}
    days = sorted({k.split("_")[0] for k in traces})
    pl = pt.Plant(days[0], days[-1], 0.0, "08:30")
    res, opened = [], None
    for key, tr in traces.items():
        day, limit, _ = key.split("_")
        d = dt.date.fromisoformat(day)
        base = [json.loads(x) for x in next(out.glob(f"**/branches/{day}_N.jsonl")).read_text().splitlines()]
        if opened != day:  # the chain's start level, from the branch without a limit
            pl.e, pl.prev = tool(base, "offer")[0]["result"]["draft"]["e_start_mwh"], d - dt.timedelta(days=1)
            pl.open_day(day)
            opened = day
        t, bat = pl.today, pl.battery
        sid = next(r for r in base if r["kind"] == "submit_reserve")["payload"]["choice"]["strategy"]
        ans = pl.strategy_out(sid)
        _, values, _ = (None, t["bq"], True) if ans is None else pt.plans.parse(ans, t["bq"])
        terminal, _, _ = pt.plans.terminal_of(ans)
        y = np.asarray(t["y"], float)
        y = y if t["has_fcr"] else np.zeros(6)
        draft = tool(base, "offer")[0]["result"]["draft"]
        start = np.asarray(draft["starts_ms"], float)
        caps = np.full(len(start), bat.p_max_mw)
        for w in tool(tr, "set_limits")[0]["args"]["windows"]:
            hit = (start < w["end_ms"]) & (start + t["dt_h"] * 3.6e6 > w["start_ms"])
            caps[hit] = np.minimum(caps[hit], w["available_mw"])
        f = np.asarray(t["f"], float)
        best, gain = optimum(f, t["dt_h"], t["blk"], caps, bat, y, pl.e, values, terminal, pl.p_vl * t["band_h"])
        conflict = next(r for r in tr if r["kind"] in ("freeze", "escalate"))["payload"]["reason"] == "fcr_conflict"
        row = {"day": day, "limit": limit, "option": sid, "optimum": best, "plant_feasible": not conflict}
        row["ok"] = (best is None) == conflict and y.tolist() == tool(tr, "commitments")[0]["result"]["fcr_share"]
        if best is not None and not conflict:
            o = tool(tr, "offer")[-1]["result"]
            g = o["draft"]
            x = np.zeros(len(gain))
            parts = [slice(a, b) for a, b in _layout(len(f))]
            for sl, v in zip(
                parts, (g["p_ch_mw"], g["p_dis_mw"], 0, o["offer_pos_mw"], o["offer_neg_mw"]), strict=False
            ):
                x[sl] = v
            x[parts[5]] = 0.0 if terminal is None else g["e_mwh"][-1]
            if terminal is not None and terminal[0] != "lin":
                x[parts[5]] = min(g["e_mwh"][-1], terminal[1], bat.e_upper)
            row["submitted"] = float(gain @ x)
            row["difference"] = row["submitted"] - best
            row["ok"] &= abs(row["difference"]) <= 2 * GAP * abs(best) + TOL_EUR
        res.append(row)
    bad = [r for r in res if not r["ok"]]
    diffs = [abs(r["difference"]) for r in res if "difference" in r]
    rep = {
        "pass": not bad and bool(res),
        "branches": len(res),
        "infeasible_in_both": sum(r["optimum"] is None and not r["plant_feasible"] for r in res),
        "compared": len(diffs),
        "max_abs_difference_eur": max(diffs, default=None),
        "bad": bad,
    }
    (out / "p8.json").write_text(json.dumps(rep | {"rows": res}, indent=1))
    print("P8", json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
