"""Experiment 6: a parametric quote-and-sizing policy (architecture B and the random-search control).

A candidate is a JSON object of the parameters below; `render(params)` returns a self-contained `decide` module.

  shift        {"POS": [6], "NEG": [6]}  levels added to bess's chosen level (fractional = interpolated), -6..6
  mode         "shift": quote at bess's level + shift
               "ev":    the level in bess's level + [band_lo, band_hi] (+ shift) maximising level price x P(acc)^gamma
                        (the learner's estimate); falls back to "shift" where it has no estimate
  gamma        0.25..4      band_lo, band_hi  -8..8 (band_lo <= band_hi)
  anchor_w     0..1         quote = (1 - w) quote + w x the anchor_q quantile of the past 7 marginals (if all known)
  anchor_q     0..1
  value_mode   "bess": size offers as bess does; "quote": value = quote; "ev": value = quote x P(acc at quote)^delta
  delta        0..4         value_mult 0.3..1.5 (multiplies value in "quote" and "ev" modes)
"""

from __future__ import annotations

import json
import random

BOUNDS = {
    "gamma": (0.25, 4.0),
    "band_lo": (-8, 8),
    "band_hi": (-8, 8),
    "anchor_w": (0.0, 1.0),
    "anchor_q": (0.0, 1.0),
    "delta": (0.0, 4.0),
    "value_mult": (0.3, 1.5),
}
DEFAULT = {
    "shift": {"POS": [0] * 6, "NEG": [0] * 6},
    "mode": "shift",
    "gamma": 1.0,
    "band_lo": -4,
    "band_hi": 4,
    "anchor_w": 0.0,
    "anchor_q": 0.5,
    "value_mode": "bess",
    "delta": 1.0,
    "value_mult": 1.0,
}

TEMPLATE = '''"""Parametric policy (scripts/research/family.py)."""
import math

P = {params}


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
    out = {{"POS": {{"quote": [], "value": []}}, "NEG": {{"quote": [], "value": []}}}}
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
'''


def validate(params: dict) -> dict:
    """Fill defaults, check types and bounds; raises ValueError."""
    p = json.loads(json.dumps(DEFAULT))
    unknown = set(params) - set(DEFAULT)
    if unknown:
        raise ValueError(f"unknown parameters: {sorted(unknown)}")
    p.update(params)
    sh = p["shift"]
    if set(sh) != {"POS", "NEG"} or any(len(sh[d]) != 6 for d in sh):
        raise ValueError("shift must be {'POS': [6 numbers], 'NEG': [6 numbers]}")
    if any(not -6 <= float(x) <= 6 for d in sh for x in sh[d]):
        raise ValueError("shift values must lie in [-6, 6]")
    if p["mode"] not in ("shift", "ev") or p["value_mode"] not in ("bess", "quote", "ev"):
        raise ValueError("mode must be shift|ev, value_mode bess|quote|ev")
    for k, (lo, hi) in BOUNDS.items():
        if not lo <= float(p[k]) <= hi:
            raise ValueError(f"{k} must lie in [{lo}, {hi}]")
    if p["band_lo"] > p["band_hi"]:
        raise ValueError("band_lo must be <= band_hi")
    return p


def render(params: dict) -> str:
    return TEMPLATE.format(params=repr(validate(params)))


def sample(rng: random.Random) -> dict:
    """One draw of the random-search control (uniform over the family)."""
    lo = rng.randint(-8, 4)
    return {
        "shift": {d: [round(rng.uniform(-4, 4), 1) for _ in range(6)] for d in ("POS", "NEG")},
        "mode": rng.choice(["shift", "ev"]),
        "gamma": round(rng.uniform(0.25, 4), 2),
        "band_lo": lo,
        "band_hi": rng.randint(lo, 8),
        "anchor_w": round(rng.choice([0.0, rng.uniform(0, 1)]), 2),
        "anchor_q": round(rng.uniform(0, 1), 2),
        "value_mode": rng.choice(["bess", "quote", "ev"]),
        "delta": round(rng.uniform(0, 4), 2),
        "value_mult": round(rng.uniform(0.3, 1.5), 2),
    }
