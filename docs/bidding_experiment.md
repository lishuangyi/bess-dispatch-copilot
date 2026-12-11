# Experiment 3: the brain prices the aFRR capacity offers

Status: **stopped at step 2 (2026-12-11): the model does not pass.** Step 1 passed. Protocol committed (2527af6) before the gated
replays of step 1. The test period 2026-07-01 to 2026-11-22 stays sealed.

Disclosure: before this protocol, per-MW capacity revenue (no plan, no replay) was computed for 2025, 2026 Q1 and the
development period: bess 572 EUR/day per MW in every product on the development days, hindsight best of bess's 19
quantile levels 919, of the five-shift menu below about +92, static shifts −2 to +7 (2025 and development). Those
numbers chose the menu; the gates below were set after seeing them.

## Why this decision

Experiment 2 showed that `fcr_share` sells nearly the whole battery as aFRR capacity in the day blocks; aFRR capacity
is 430 of its 569 EUR/day on the development days ([intraday_experiment.md](intraday_experiment.md)). The capacity is
paid as bid (D-1 09:00, 2 directions x 6 four-hour blocks): accepted if the quote is at most the marginal price of
the product, paid the quote. bess quotes from walk-forward XGB quantiles of log(marginal / lag-1 average) at 19
levels (bess/bidding/capacity.py). Its quotes are accepted 92 % of the time and earn about half of what quoting the
marginal would. The headroom sits in a few products (negative direction 08-16, positive 12-16), where the marginal
often jumps to 1.5 times bess's quote, and is weakly persistent from day to day.

The decision is a closed loop across days: each gate the brain sees how yesterday's quotes fared.

## The decision

For each of the 12 products of D, at D-1 09:00: one of five quotes, bess's own quantile quote shifted by k levels,
k in {−4, −2, 0, +2, +4} (clipped to the 19 levels; 0 = bess's quote). Rule floor: the quote is one of the menu's
(between bess's 5 % and 95 % quantile quotes); offered MW and the FCR share stay bess's stage-1 decision.

## Execution and settlement

`scripts/bid_plans.py`: bess's planner for `fcr_share`'s exact spec, with one change. Stage 1 (FCR share, offered aFRR
MW) runs on bess's quotes as in `fcr_share`; the arm's quote decides acceptance (quote <= marginal x (1 − fill)) and
the aFRR pay; stage 2 re-solves DA with the accepted MW, so rejected capacity returns to DA. Every arm is one chain
from 2026-03-25 (warm-up; scored from 2026-04-01) and carries its own stored energy. Then bess's delivery replay and
ledger (`scripts/day_end_score.py plan:`, tier `sv75_0.3`, path `mid_bid_rid`, k = 0). Price taker: a 1 MW quote
does not move the marginal (German allocation about 2 GW per product). Fill: primary 0; sensitivity 2 % (a quote is
accepted only 2 % below the marginal, for ties and near-cutoff quotes).

## Step 0: reproduction

`shift0` (bess's quotes through this planner) must reproduce `fcr_share`'s plan on every development day.

## Step 1: is the menu's headroom real in the full P&L? (CPU, hindsight)

Arms on the development period 2026-04-01 to 2026-06-30: `shift0` (= bess), `static<k>` (the best static shift on 2025
at per-MW revenue, frozen), `oracle` (hindsight: per product the highest menu quote accepted, else the lowest).

**Pass: replay net of `oracle` at least +15 EUR/day over the stronger of `shift0` and `static<k>`, and at least +5
without its best week, at fill 0 and at fill 2 %.** Otherwise the menu cannot pay for a brain and the experiment
stops before the model runs.

## Step 2: the brain (only if step 1 passes; details fixed before it runs)

One call per day (thinking), 12 choices. Inputs from an explicit allowlist, all published by D-1 09:00: per product
the marginal, average and minimum prices of the last auctions, the brain's own last quotes, acceptance and margin,
bess's menu, DA prices of D-1, weather forecasts of D (solar, wind) and the calendar; the realised marginal of D never.
Comparators with the same information: `shift0`, the static rule, and a walk-forward learner of the shift on the
same inputs (weather included). **Pass: at least +5 EUR/day over `shift0` and over the best comparator, positive
without its best week** (paired 7-day block bootstrap, 95 % interval reported).

## Step 2 settings (fixed 2026-12-11 before the model's development run was scored)

- Model arm `llm_think_qwen_ls`: Qwen3.5-4B Q4_K_M on the pinned llama-server (build b1-1579b02, one slot, seed 0,
  temperature 0, `--reasoning auto`, context 12,288), prompt `brain_bids/2` (`src/copilot/brain/bidding.py`), thinking
  capped at 4,000 tokens per day (`thinking_budget_tokens`; at the cap the message "Time is up: decide now with what
  you have." ends it), strict JSON schema with the five shifts per product; a product with no valid shift keeps bess's
  quote. One call per day, chained: the brief shows its own quotes of D-1 and whether they were accepted.
  Development notes: prompt v1 and an uncapped v2 exhausted 6,000 / 9,000 tokens of thinking without an answer on the
  first three days; the cap was added after that, before any day was scored.
- Comparator `learner` (`scripts/bid_brain.py`): walk-forward by month, per product a gradient-boosting classifier of
  the highest accepted shift on the same gate-time inputs (bess's quote history instead of its own), trained on every
  product-day from 2024-01-08 to two days before the month; quote = argmax quote x P(accepted).
- Comparators `shift0` and `static-2` as in step 1. Development period scored from 2026-04-01 (warm-up from 03-25).

## Results

**Step 0: passes.** `shift0` reproduces `fcr_share`'s plan on all 91 development days (grid power, stored energy,
accepted aFRR MW, FCR share and pay identical), and its replay net is `fcr_share`'s 569.07 EUR/day.

**Step 1: passes.** Replay net, EUR/day, development days (91), paired 7-day block bootstrap, 95 %:

| Fill | `shift0` | `static-2` | `oracle` | `oracle` − stronger control | without its best week |
| :--- | ---: | ---: | ---: | ---: | ---: |
| 0 (primary) | 569.07 | 572.32 | 631.61 | +59.29 [+46.56, +77.67] | +52.85 |
| 2 % | 562.39 | 565.97 | 623.74 | +57.77 [+45.19, +75.91] | +51.37 |

The static rule (shift −2 on every product, best on 2025) adds +3.26 [−7.89, +15.25] over bess's quotes. At plan
level the oracle's aFRR pay is +74 EUR/day and its DA −5 (rejected capacity returns to DA, accepted capacity
displaces some arbitrage).

**Step 2: the model fails; the learner is the better rule.** Replay net, EUR/day, development days (91), fill 0,
paired 7-day block bootstrap, 95 %:

| Arm | Net | aFRR capacity | DA | − `shift0` | without its best week |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `shift0` (bess) | 569.07 | 429.57 | 162.53 | | |
| `learner` | 584.83 | 448.47 | 162.13 | +15.76 [−1.38, +30.48] | +11.50 |
| `llm_think_qwen_ls` | 571.29 | 430.03 | 163.66 | +2.23 [−11.07, +18.55] | −3.79 |

`llm_think_qwen_ls` − `learner`: −13.53 [−24.99, +0.77], −17.12 without its best week. The pass needed +5 over both.

The run: 98 days (warm-up from 03-25), every product parsed on every day (no fallback), median 78 s per day, about
11,800 characters of thinking. The first attempt was stopped after 13 days for low memory (the server's RAM prompt
cache, now `--cache-ram 0`, `docs/models.md`); recorded replies were reused, so no day was asked twice.

Why it fails (per-MW capacity revenue against bess's quotes, EUR/day per MW in every product): the model moves 37 %
of the quotes, the learner 61 %. Raises that stay accepted earn the model +13.6, raises that lose the auction cost
−16.3 (16 cases); the learner +32.8 and −22.3. 80 of the model's 90 cuts were not needed (bess's quote was accepted
anyway, −3.5). In total +0.1 per MW for the model, +22.9 for the learner. The model hedges both ways without an edge:
its raises are not aimed at the products and days where the marginal is high.

The learner was not in the gate as a candidate, but it is the stronger result here: +15.8 EUR/day, +11.5 without its
best week, with an interval that touches zero on 91 days. It would need its own pre-registered confirmation (2025
and Q1-26 as further development periods) before it goes near the sealed test.

