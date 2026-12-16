"""Final policy: bess's quotes, plus a terminal-energy correction to bess's stage-1 sizing of POS block 5.

Why: bess plans each day on its own and gives no value to energy left in the battery at 24:00. Offering POS
reserve in block 5 (20-24) requires ~1 MWh stored through midnight, so stage 1 sees it as throwing that energy
away and almost never offers POS5 (nor, consequently, POS0 the next morning). In reality the energy is carried
to the next day (the chain keeps the state of charge), where it saves the night charge and enables POS0.

What: quotes are bess's own (no change in acceptance or pay per MW). The stage-1 sizing value of POS5 is raised
by the value of the carried MWh, per MW per hour of the 4-hour block:
    value_POS5 = q_POS5 + q_POS0 + max(da_mean_prev, 0) / (eta * 4)
  q_POS0              : POS0 pay the carried energy enables next morning (today's bess quote as proxy)
  da_mean_prev / eta  : cost of re-buying the MWh (+ charging loss) that the carried energy avoids
Stage 1 still compares this against its own day-ahead forecast, so it can still choose to sell on days when the
evening price beats reserve pay plus carry value. All other products: bess's quote and sizing.
"""

ETA = 0.95          # one-way efficiency
BLOCK_H = 4.0       # hours per product block
DA_FALLBACK = 80.0  # EUR/MWh, used only if the previous day's mean DA price is missing


def _num(x, default):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return x if x == x and abs(x) != float("inf") else default


def decide(ctx, state):
    out = {d: {"quote": [0.0] * 6, "value": [0.0] * 6} for d in ("POS", "NEG")}
    q = {}
    for p in ctx["products"]:
        qq = float(p["bess_quote"])
        q[(p["dir"], int(p["block"]))] = qq
        out[p["dir"]]["quote"][int(p["block"])] = qq
        out[p["dir"]]["value"][int(p["block"])] = qq

    da = _num((ctx.get("da_prev") or {}).get("mean"), DA_FALLBACK)
    carry = q.get(("POS", 0), 0.0) + max(da, 0.0) / (ETA * BLOCK_H)
    out["POS"]["value"][5] = min(1000.0, q[("POS", 5)] + carry)
    return out
