"""Final policy: bess's quotes, plus a terminal-energy credit on the stage-1 sizing value of POS block 5.

Why: bess's stage 1 plans one day at a time and gives zero value to energy left in the battery at 24:00. A POS
offer in block 5 (20-24) needs about 1.05 MWh stored until midnight, so stage 1 almost never offers it and
empties the battery every evening. As a result POS block 0 of the next day (which needs the same stored energy at
00:00) is never offered either, and NEG block 0 is cut by the night recharge. Ending the day with 1.05 MWh is in
fact worth the next-day benefit:
  - POS0 can be offered (its quote),
  - NEG0 keeps the ~0.28 MW the night recharge would take (0.28 x its quote),
  - 1.05 MWh need not be bought again at night (1.05 / 0.95 x energy price / 4 h, in EUR/MW/h).
This credit is added to POS5's value, scaled by K = 1.5. K > 1 is a margin against the optimiser's curse: stage 1
decides to sell on forecast DA prices, so it should switch only when the gain is clearly bigger than the next-day
loss. Quotes (acceptance and pay) are bess's own on every product. Other products keep value = quote, which is the
right sizing value under the stage-2 day-ahead recourse.
"""

import math

K = 1.5            # margin on the next-day credit
E_POS = 1.05       # MWh that must be stored to back 1 MW of POS for 60 min (1 / 0.95)
ETA_CH = 0.95      # charging efficiency (energy bought per MWh stored = 1 / 0.95)
NEG0_SHARE = 0.28  # NEG0 MW lost to the night recharge when the day starts empty


def _f(x, default=0.0):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def decide(ctx, state):
    out = {"POS": {"quote": [0.0] * 6}, "NEG": {"quote": [0.0] * 6}}
    for p in ctx["products"]:
        out[p["dir"]]["quote"][int(p["block"])] = _f(p["bess_quote"])

    da = ctx.get("da_prev") or {}
    e_price = max(0.0, _f(da.get("mean"), 0.0))
    q_pos0 = max(0.0, out["POS"]["quote"][0])
    q_neg0 = max(0.0, out["NEG"]["quote"][0])
    credit = q_pos0 + NEG0_SHARE * q_neg0 + (E_POS / ETA_CH) * e_price / 4.0

    value = list(out["POS"]["quote"])
    value[5] = min(1000.0, max(0.0, value[5]) + K * credit)
    out["POS"]["value"] = value
    return out
