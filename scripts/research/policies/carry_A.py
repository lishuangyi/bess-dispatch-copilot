"""Final policy: bess's quotes unchanged; the sizing value of POS block 5 (20-24 h) gets the terminal value bess misses.

bess plans each day on its own and gives no value to energy left in the battery at midnight. A POS offer in block 5
needs 1 MW x 1 h / 0.95 = 1.0526 MWh stored up to 24:00, so bess treats it as wasted energy and almost never offers
POS5 (nor POS0, which is infeasible from an empty battery). The energy is not lost: it is carried into the next day,
where it makes POS0 feasible and saves buying it back (with round-trip losses) to hold reserve again.

Added to POS5's sizing value (EUR/MW/h):
    0.5 * max(D-1 mean DA price, 0)   ~ 1 MWh carried, spread over the 4 h block, at about twice the average price
                                        (replacement cost incl. round trip; holding it beats sell-and-rebuy)
  + POS0 quote                        the reserve the carried energy makes feasible the next morning
Quotes (acceptance, pay) stay bess's quotes. All other products keep value = quote.
Evidence: evals e008 (fill 0, +37.9 EUR/day) and e009 (fill 0.02, +37.3 EUR/day); see RATIONALE.md and journal.md.
"""


def decide(ctx, state):
    q = {}
    for p in ctx["products"]:
        v = p.get("bess_quote")
        if v is None or v != v:
            return {}  # incomplete context: fall back to bess entirely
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
    return out
