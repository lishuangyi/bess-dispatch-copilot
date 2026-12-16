"""Operator audit policy: a concave terminal value instead of the fixed POS5 bump (interday energy value).

Energy left at 24:00 is worth, for each MWh up to the 1.0526 MWh that back 1 MW of overnight POS (1 MW x 1 h / 0.95):
    4 h x POS0 quote / 1.0526      the next morning's POS reserve it makes feasible
  + 0.95 x max(D-1 mean DA, 0)     selling it the next day at an average price, after discharge losses
and nothing beyond (more stored energy only uses up downward room; a linear value filled the battery, round 3).
It is given to the solver in stage 1b (sizing) and stage 2 (the DA re-solve), so the solver weighs it against the
day's forecast evening prices instead of adding a fixed bump to POS5. Quotes and sizing values are bess's own.
"""

E_POS = 1.0 / 0.95  # MWh that back 1 MW of POS for 60 min
ETA_DIS = 0.95
BLOCK_H = 4.0


def _f(x, default=0.0):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return x if x == x and abs(x) != float("inf") else default


def decide(ctx, state):
    out = {"POS": {"quote": [0.0] * 6}, "NEG": {"quote": [0.0] * 6}}
    for p in ctx["products"]:
        q = p.get("bess_quote")
        if q is None or q != q:
            return {}  # incomplete context: bess entirely
        out[p["dir"]]["quote"][int(p["block"])] = float(q)
    da = max(0.0, _f((ctx.get("da_prev") or {}).get("mean")))
    v = BLOCK_H * max(0.0, out["POS"]["quote"][0]) / E_POS + ETA_DIS * da
    out["terminal"] = {"cap_mwh": E_POS, "eur_per_mwh": v}
    return out
