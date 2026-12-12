"""Experiment 6: the texts a researcher's workspace starts with (no results of the project's earlier experiments)."""

BRIEF = """# Brief: improve a battery's aFRR capacity bidding

## The asset and the markets

A 1 MW / 2 MWh battery in Germany (round-trip efficiency 0.95 x 0.95, at most 2 cycles a day). Every day it is planned
by **bess**, an existing optimiser, across three markets:

1. **FCR** (D-1 08:00): a share of the battery for each 4-hour block.
2. **aFRR capacity** (D-1 09:00): 12 products, POS (upward reserve) and NEG (downward reserve) for each 4-hour block of
   the delivery day D. **Pay-as-bid**: an offer is accepted if its price is at most the product's marginal price (the
   highest accepted price of the auction) and is then paid its own price x 4 h per MW. A rejected offer earns nothing.
   Accepted aFRR capacity reserves power and stored energy (60 minutes of delivery in each direction), so it limits
   what the battery can do on the day-ahead market.
3. **Day-ahead** (D-1 12:00): energy arbitrage with what is left.

bess plans each day in two stages. Stage 1 chooses the FCR share and the MW offered in each aFRR product with a
mixed-integer optimiser, valuing an aFRR offer at its quote (as if it were sure to be accepted). Its quote for each
product is one of 19 levels from a quantile model of the marginal price (walk-forward), the level that maximises
price x (1 - quantile). After the auction, stage 2 re-solves the day-ahead schedule with the accepted MW. Capacity pay
is most of the battery's income.

## What you can change

One Python function, `decide(ctx, state)`, called once per delivery day at the aFRR gate (see INTERFACE.md). It returns
for each product a **quote** (the price offered: it decides acceptance and pay) and optionally a **value** (what bess's
stage 1 uses to size the offer instead of the quote: e.g. an expected value if acceptance is uncertain). bess's FCR
share, the day-ahead planning and the battery limits stay as they are.

Your goal: **more money than bess** (DA + FCR + aFRR capacity, EUR/day), robustly. After you finish, your final
`decide` is tested by others on later periods you will never see, against bess, with a bar of +5 EUR/day and
consistency across quarters, also when offers need to be 2 % below the marginal to clear (`--fill 0.02`). A policy
that is fitted to the particular days you can evaluate will fail there.

## Tools

- `{eval} <file> [--periods ...] [--fill 0.02] [--note "..."]` plans a candidate over the evaluation periods and
  compares it with bess planned the same way. Costs one evaluation of your budget (**{budget}**), also when it
  fails. Results:
  `evals/eNNN/summary.md` (per period: net, delta and its parts, offers, acceptance), `evals/eNNN/daily.parquet`,
  `evals/eNNN/products.parquet` (per product-day: quote, value, offered MW, accepted, marginal; `_b` columns = bess).
  Allowed periods: {periods}; default: {default}.
- `{pyrun} <script.py> [args]` runs your own Python (numpy, polars, scikit-learn, scipy) in a sandbox that sees only
  this workspace (no network, 10 minutes). Use it to analyse `data/` and your evaluations.
- Read, write and edit files in this workspace. No web access.

## Data (all up to {cutoff})

- `data/ctx.parquet`: the gate-time context of every product-day (what `decide` receives), see INTERFACE.md.
- `data/auctions.parquet`: settled auction results (day, dir, block, marginal, avg, min).
- `data/bess/<period>_daily.parquet`, `data/bess/<period>_products.parquet`: bess's own plan-level results on the
  evaluation periods (the comparator of every evaluation).

## How to work

Keep `journal.md` up to date: for each step the hypothesis, what you changed, the evaluation and what you conclude.
Prefer a few well-reasoned changes with an economic reason over many small tweaks. When done, put your final policy
in `final/decide.py` and a short `final/RATIONALE.md` (what it does, why it should hold on unseen periods, the
evidence). {task_tail}
"""

INTERFACE = """# Interface

```python
def decide(ctx: dict, state: dict) -> dict:
    ...
    return {"POS": {"quote": [6 floats], "value": [6 floats]}, "NEG": {"quote": [6 floats], "value": [6 floats]}}
```

- Index = 4-hour block (0 = 00-04, ..., 5 = 20-24). `quote` in EUR/MW/h, clipped to [0, 1000]. Omit the `"value"` key to
  size offers as bess does; a given `value` (clipped to [0, 1000]) replaces bess's quote in stage 1 sizing.
- An invalid or missing entry falls back to bess's quote for that product; an exception falls back for the whole day.
- Optional `"terminal"`: a value of the energy left in the battery at 24:00, EUR/MWh, clipped to [0, 500]; one number
  for both re-solves or `{"s1b": x, "s2": y}`. It enters only the solver's objective (never cash): in stage 1b (the
  offers are re-sized with the FCR share fixed) and in stage 2 (the day-ahead schedule re-solved with the accepted
  aFRR MW). bess plans each day with no such value. Omit it to keep bess's behaviour. The energy kept is the next
  day's opening energy.
- `state` is a dict kept between the days of one evaluation chain (each period is its own chain starting 7 days before
  the period). Use it e.g. to remember your own quotes.
- The module may use the standard library, numpy, polars, scikit-learn and scipy; it runs in a sandbox with no files
  and no network. Keep it fast (it is called once per day).

`ctx` (all known at D-1 09:00):

```
weekday 0..6 (0 = Monday), month 1..12, holiday bool
da_prev     {mean, min, max, neg_hours}: day-ahead prices of D-1 (EUR/MWh)
weather     {solar, solar_base, wind, wind_base}: ICON forecast for D (lead 2), mean irradiance W/m2 and wind at 100 m
            m/s over German sites; *_base = mean of the same forecasts over the 7 previous days
products    12 dicts, POS blocks 0..5 then NEG blocks 0..5:
  dir, block
  levels      19 prices (EUR/MW/h), bess's quantile model at taus 0.05, 0.10, ..., 0.95 (ascending)
  bess_level  index of bess's chosen level; bess_quote = levels[bess_level]
  p_acc       19 probabilities or None: a walk-forward learner's P(accepted) at each level (gradient boosting on past
              product-days, refitted monthly; None in its first months)
  marg        7 past marginal prices of this product, D-1 first (None where missing)
  avg_1, min_1  average and lowest accepted price of D-1
```

`data/ctx.parquet` holds the same per product-day (columns level_00..18, bess_level, bess_quote, p_acc_00..18,
marg_1..7, avg_1, min_1, da_*, solar, solar_base, wind, wind_base, weekday, holiday) with day, dir, block.
"""

TASKS = {
    "A": (
        "## Your task (architecture A: researcher)\n\nYou are a quantitative researcher. Find out where bess's bids "
        "leave money and design `decide` (quotes, sizing values or both) to earn more, robustly. You decide what to "
        "analyse and what to evaluate. Write `final/decide.py` before your budget is used up.",
        "",
    ),
    "B": (
        "## Your task (architecture B: optimiser over a parameter family)\n\nYou tune a fixed policy family "
        "(`family.md`): each candidate is a JSON file of its parameters, evaluated with the tool (only .json files "
        "are accepted in this run). Work in batches: study the results so far (and the data), propose the next "
        "parameters with a reason, evaluate, repeat. Your final candidate is `final/params.json` (the tool's "
        "rendering of it is the policy).",
        "Put your final parameters in `final/params.json` instead of `final/decide.py`.",
    ),
    "E": (
        "## Your task (architecture E: monthly bidding brain)\n\nIt is the start of {month}. You run the battery's "
        "capacity bidding month by month: each month you review what happened, adjust the policy where the evidence "
        "justifies it, and commit the policy for the coming month; you will be called again next month with this "
        "workspace's journal, lessons and policy.\n\n- `decide_current.py`: the policy in force last month (bess's "
        "own at the start).\n- `record.md`: the settled month-by-month result of the policies you committed, "
        "against bess.\n- `journal.md`, `lessons.md`: your notes and validated lessons from earlier months.\n\n"
        "Commit `final/decide.py` (copy `decide_current.py` if no change is justified). Update `journal.md` (what you "
        "saw, did and decided this month) and `lessons.md`: keep a lesson only if the evidence holds on at least two "
        "settled months, remove lessons later evidence contradicts, keep it under 15 lines.",
        "",
    ),
    "A_inc": (
        "## Your task (architecture A: researcher, with an incumbent)\n\nYou are a quantitative researcher. The "
        "policy in `incumbent/decide.py` (rationale in `incumbent/RATIONALE.md`) is the current best: it beats bess "
        "on the earlier periods. Find where it and bess still leave money and design `decide` to earn more than the "
        "incumbent, robustly; if nothing beats it robustly, submit the incumbent. You decide what to analyse and what "
        "to evaluate (the evaluator reports deltas against bess; evaluate the incumbent to get its reference). Write "
        "`final/decide.py` before your budget is used up.",
        "",
    ),
    "C": (
        "## Your task (critic)\n\nYou are a risk analyst. The policy in `incumbent/decide.py` (rationale in "
        "`incumbent/RATIONALE.md`) has been nominated to replace bess's bidding. Your job is to break it: find the "
        "conditions under which it loses money against bess, quantify them (EUR/day and how often), and judge whether "
        "they could dominate in another year. Look at e.g. high evening day-ahead spreads, weak POS capacity prices, "
        "price regime changes, the day after a chain start, and any bias in how the evaluation counts carried energy. "
        "Every claim needs a reproducible case (dates, numbers, a script or an evaluation). Write `final/CRITIQUE.md`: "
        "the failure modes ranked by expected EUR/day impact, the evidence, and what would mitigate each. Do not "
        "write a new policy; you may evaluate the incumbent and small variants of it to measure a failure.",
        "",
    ),
}
