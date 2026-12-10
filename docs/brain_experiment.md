# Experiment 1: an LLM brain chooses the day-end energy level

Status: **stopped at the development gate; the test period (2026-07-01 to 2026-11-22) was not scored and stays
sealed.** No candidate met the screen agreed before the last development run (at least +5 EUR/day on the delivery
replay against both `fcr_share` and the deterministic control, still positive without its best week). The protocol
below is what the test would have used; the development record and the screens of other decisions follow it.

## Question

Does a local language model that reads the situation (calendar, recent prices, price forecasts, weather, reserve
prices, two tool tables) choose bess's day-end stored energy better than bess's own choices and than simple rules on
the same tools, measured in euros on real prices?

The aim of the project is trading performance, not reproducing bess. The model is the "brain"; bess's MILP is the
low-level controller that executes the choice; bess's delivery replay and ledger settle it.

## The decision

Every day D, at the first gate (D-1 08:00 local), choose the stored energy at the end of D from
LEVELS = 0.15, 0.30, 0.60, 1.00, 1.40, 1.70, 1.85 MWh. This is the action of bess's RL value layer (FQI). bess's grid
plan from yesterday's level to the chosen one is executed (`results/three_market/rl/grid`), so the decision is the
only thing that differs between arms.

## Information at the decision (no future information)

| Input | Source | Cut |
| :--- | :--- | :--- |
| prices of D-1 and the 7 days before | bess `MarketData.known_at(gate_closure_utc(D, "08:00"))` | published by D-1 08:00 |
| price forecasts of D (horizon 1) and D+1 (horizon 2) | bess `ForwardFoldXGB` on that information set | `scripts/brain_forecasts.py` asserts no price of D is in it |
| weather of D and D+1 | ICON previous runs, leads 2 and 3 | issued by D-2 |
| reserve prices, 7-day means | bess FQI state features | as bess's value layer |
| option table | energy-only DP on the forecasts (`valuation.py`) | from the forecasts |
| experience table | planned settlement of the grid plans that stay at each level, days D-2 to D-29 | settled by D-2 13:00 |
| calendar | weekday, German national holiday names, month | — |

No date or year reaches the model (`tests/test_brain.py`). The model can still know the history of the German market
in general, but not which day it is.

Known weakness of the option table: it ignores the reserve commitments, so on its own it prefers the lowest level too
often (rule "lookahead": −25 €/day against fixed 1.00 MWh in 2025). The prompt says so.

## Arms

| Arm | What chooses the level |
| :--- | :--- |
| `rl_fqi` | bess's FQI value layer (bess `results/three_market/rl/actions.parquet`) |
| `fixed_1.00` | always 1.00 MWh (bess's best fixed level over 2023–2026) |
| `fcr_share` | bess plan without a day-end level (free-end MILP); replay only |
| `lookahead` | the highest total of the option table |
| `adaptive_d7`, `adaptive_d28` | the level with the highest mean in the experience table (7 or 28 days) |
| `llm_full` (primary) | Qwen3.5-4B Q4_K_M (llama.cpp, seed 0, temperature 0) reading the full brief; see "Primary LLM arm" |
| `llm_table` | the same model reading only the start level and the two tool tables (ablation: no situation) |
| `oracle` | best path in hindsight over the grid plans (upper bound, not a competitor) |

Prompt: `brain_dayend/2` (`src/copilot/brain/brief.py`). If the model's answer cannot be parsed or is not a level,
or the grid has no plan for the pair, the arm keeps 1.00 MWh and the day is logged with its fallback.

### Primary LLM arm

Not fixed: no candidate passed the development screen (see below).

## Periods

The day-end decision is worth little in 2025: the hindsight path beats fixed 1.00 MWh by about 5 €/day, and fixed
1.00 MWh is the best fixed level in every half-year. From April 2026 the market changed: low levels pay, and the
hindsight path beats fixed 1.00 MWh by 14–52 €/day per month. bess's FQI was fitted on data up to October 2025.

- Development: 2026-04-01 to 2026-06-30 (91 days). Prompts, tools and model settings were tuned here, scored with the
  fast score (`fast_score.py`, planned settlement of the grid plans, no delivery replay).
- Test: **2026-07-01 to 2026-11-22** (145 days), run once.

Disclosure: the split was chosen after looking at the monthly hindsight headroom of 2025–2026 (not at any arm's test
score). Test-period actions of the rule arms were generated (they need no tuning) but not scored before this commit.

## Metric and comparisons

Primary metric: bess's delivery replay (`scripts/day_end_score.py`, path `mid_bid_rid`, ledger `k = 0`), net €/day,
every arm starting the test at 1.00 MWh. Differences are paired by day with a 7-day block bootstrap (2000 draws, seed
0), 95 % interval.

1. Primary: `llm_full` − `rl_fqi`.
2. `llm_full` − `adaptive_d28` (the best simple rule on the same tools; if the model does not beat it, the model adds
   nothing a rule could not).
3. `llm_full` − `fixed_1.00` and − `fcr_share`.
4. Ablation: `llm_full` − `llm_table` (the value of reading the situation).
5. Share of the hindsight headroom captured: (`llm_full` − `fixed_1.00`) / (`oracle` − `fixed_1.00`).

A claim of "better than bess" needs the interval of comparison 1 to exclude 0. Everything is reported, including
losses. The fast score of the test period is reported as secondary.

## What is not claimed

One model, one seed, one prompt, one market and 145 test days. A win here says the brain helps on this decision in
this period; it does not say the model understands the market in general.

## Development record (2026-04-01 to 2026-06-30, delivery replay, net EUR/day, paired 7-day block bootstrap)

`fcr_share` 569.07. Against it:

| Arm | Difference | 95 % interval |
| :--- | ---: | :--- |
| `fixed_1.00` | −11.75 | [−29.00, +5.49] |
| `rl_fqi` (frozen FQI re-run from 1.00 MWh) | −15.20 | [−31.33, +0.12] |
| `adaptive_d28` | −1.51 | [−12.17, +5.87] |
| `anchor_carry` (deterministic control) | +2.13 | [−6.54, +8.17] |
| LLM full brief, thinking, prompt v2 | −6.27 | [−19.89, +6.02] |
| LLM full brief, thinking, prompt v3 | +4.70 | [−3.40, +11.65] |

v3 against `anchor_carry`: +2.57 [−3.24, +9.54]; without its best week +2.44 against `fcr_share` and −0.06 against
`anchor_carry`. Fails the screen. Without thinking the model was no better than fixed 1.00 MWh (fast score +0.21);
reading only the tool tables gave −0.11. Thinking (about 44 s a day on an RTX 2060) was worth +4.5 EUR/day; prompt
v3 (a 10 EUR/day noise band, a three-step procedure, a carry-over line) another +4.5 on the fast score.

## Why the day-end decision has little capturable headroom (CPU screens)

- **The level trades DA arbitrage against aFRR capacity.** Ending at 0.15 instead of 1.00 MWh: DA +40, FCR +9, aFRR
  −75 EUR/day in 2025; DA +77, FCR +12, aFRR −80 in 2026 Q2 (planned settlement). The option table sees only the DA
  side.
- **Perfect prices do not help.** `anchor_carry` with the realised D and D+1 prices instead of the forecasts: +0.45
  (2025), +0.43 (2026 Q1), −1.12 (2026 Q2) EUR/day. The energy-only optimiser on realised prices: −25.17 against fixed
  1.00 in 2025, the oracle's level on 18 % of days. Realised DA prices plus the 28-day reserve income of each level
  do not beat `anchor_carry` either (−9.5 in 2025, +0.8 in 2026 Q2). The hindsight path's day-specific value comes
  from what is not known at the gate (awards, activations), so the decision is mostly a regime decision, and a rule
  already tracks the regime. Forecast correction through this controller (the planned "Plan B") was dropped on this
  bound.
- **Choosing among bess's free-end plans** (`fcr_share`, `fcr_blocks`, `bid80`, all empty at midnight), 2026 H1,
  continuous replay: hindsight daily choice +12.48 [+7.77, +17.16] (+11.38 without its best week), weekly +3.83;
  but the best plan of the last 28 or 7 settled days −10.30 / −11.82, and a walk-forward gradient-boosting selector
  on gate-time features (reserve prices, forecast spread, weather, calendar) −9.9 to −12.3 EUR/day. Not predictable
  at the gate.
- **aFRR energy-bid rule of `fcr_share`**, chosen daily after the DA results of D (six rules: `sv75_0.3` default,
  `sv50_0.3`, `sv100_0.3`, `sv75_0.15`, `sv75_0.5`, `m50`; `scripts/tier_screen.py`, continuous replays with the
  rule switched per day, 2026 H1). The best static rule on 2025, `sv75_0.15`, earns +3.09 [−1.67, +9.93] EUR/day over
  the default (2025: +2.47). Against it, the hindsight daily choice +10.62 (+9.19 without its best week), weekly
  +5.25; but at the gate the best rule of the last 28 / 7 settled days −0.64 / −2.52 and gradient boosting on the
  gate features (DA prices of D, accepted aFRR capacity, recent activations, reserve prices, recent rule results,
  calendar, wind) −5.07 [−13.42, +0.95]. Not predictable beyond the static rule, so no model run.

Across the three decisions the pattern is the same: real hindsight headroom (12–27 EUR/day), none of it predictable
from the information at the decision with rules or a walk-forward learner. The one robust gain is a static parameter
(`sv75_0.15`), which is tuning bess, not a decision by the agent.

Also found: `fcr_share` ends nearly every day empty (mean 0.01 MWh), below the lowest grid level (0.15 MWh).
