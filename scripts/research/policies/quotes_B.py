"""Parametric policy (scripts/research/family.py)."""
import math

P = {'shift': {'POS': [0, 0, 0, 0, 0, 0], 'NEG': [0, 0, 0, 0, 0, 0]}, 'mode': 'ev', 'gamma': 2.0, 'band_lo': -2, 'band_hi': 0, 'anchor_w': 0.06, 'anchor_q': 0.0, 'value_mode': 'bess', 'delta': 1.0, 'value_mult': 1.0}


def _at(levels, x):
    x = min(max(x, 0.0), len(levels) - 1.0)
    i = int(math.floor(x))
    if i >= len(levels) - 1:
        return levels[-1]
    return levels[i] + (levels[i + 1] - levels[i]) * (x - i)


def _quantile(xs, q):
    xs = sorted(xs)
    k = q * (len(xs) - 1)
    i = int(math.floor(k))
    return xs[i] if i >= len(xs) - 1 else xs[i] + (xs[i + 1] - xs[i]) * (k - i)


def decide(ctx, state):
    out = {"POS": {"quote": [], "value": []}, "NEG": {"quote": [], "value": []}}
    for p in ctx["products"]:
        lv, b0 = p["levels"], p["bess_level"]
        s = P["shift"][p["dir"]][p["block"]]
        x = b0 + s
        if P["mode"] == "ev" and p["p_acc"] is not None:
            n = len(lv) - 1
            lo = int(min(n, max(0, b0 + s + P["band_lo"])))
            hi = int(max(lo, min(n, b0 + s + P["band_hi"])))
            best = max(range(lo, hi + 1), key=lambda j: (lv[j] * p["p_acc"][j] ** P["gamma"], -abs(j - b0)))
            x = best
        q = _at(lv, x)
        m = p["marg"]
        if P["anchor_w"] > 0 and all(v is not None for v in m):
            q = (1 - P["anchor_w"]) * q + P["anchor_w"] * _quantile(m, P["anchor_q"])
        if P["value_mode"] == "bess":
            v = p["bess_quote"]
        elif P["value_mode"] == "quote" or p["p_acc"] is None:
            v = q * P["value_mult"]
        else:
            j = min(range(len(lv)), key=lambda k: abs(lv[k] - q))
            v = q * p["p_acc"][j] ** P["delta"] * P["value_mult"]
        out[p["dir"]]["quote"].append(q)
        out[p["dir"]]["value"].append(v)
    return out
