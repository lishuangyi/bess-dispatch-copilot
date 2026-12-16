"""Operator audit policy: experiment 6's carry policy (r1_A) with a backing margin on the overnight NEG offers.

r1_A keeps about 1 MWh in the battery over midnight, which leaves less room to absorb energy: its NEG offers that the
stored energy cannot back for 60 min were 1.94 MWh/day vs bess's 0.68 (2025 chain). This policy keeps r1_A's quotes
and POS5 sizing bump and halves the sizing value of NEG blocks 5 (20-24 h) and 0 (00-04 h), so stage 1b offers less
downward reserve around the carried energy (delivery risk). Quotes (acceptance, pay) stay bess's own.
"""

NEG_SCALE = 0.5


def decide(ctx, state):
    q = {}
    for p in ctx["products"]:
        v = p.get("bess_quote")
        if v is None or v != v:
            return {}  # incomplete context: bess entirely
        q[(p["dir"], int(p["block"]))] = float(v)
    out = {"POS": {"quote": [0.0] * 6, "value": [0.0] * 6}, "NEG": {"quote": [0.0] * 6, "value": [0.0] * 6}}
    for (d, b), v in q.items():
        out[d]["quote"][b] = v
        out[d]["value"][b] = v
    da_mean = (ctx.get("da_prev") or {}).get("mean")
    if da_mean is None or da_mean != da_mean:
        da_mean = 0.0
    bump = 0.5 * max(float(da_mean), 0.0) + q.get(("POS", 0), 0.0)
    out["POS"]["value"][5] = min(q[("POS", 5)] + bump, 1000.0)
    for b in (5, 0):
        out["NEG"]["value"][b] = NEG_SCALE * q[("NEG", b)]
    return out
