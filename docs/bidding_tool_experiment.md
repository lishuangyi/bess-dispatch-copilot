# Experiment 4: the brain prices the aFRR capacity offers with the learner as a tool

Status: **protocol (2026-12-11), not run.** The test period 2026-07-01 to 2026-11-22 stays sealed.

## Why

Experiment 3 (`docs/bidding_experiment.md`): on the 91 development days the model alone added +2.23 EUR/day over
bess's quotes, the walk-forward `learner` +15.76. The model moved too few quotes and its raises were not aimed at the
products where the marginal was high. The learner estimates, per product, the chance that each of the five quotes is
accepted. The question here: is the model, given those estimates as a tool, better than the learner alone? The
rules stay a floor (bess's settings), and the model makes the final choice of all 12 quotes.

Disclosure: this experiment was designed after seeing experiment 3's development results, including per-product
outcomes of the model and the learner. The development period is therefore not clean for this comparison, and a
second development period (2026 Q1) is a required check below. The prompt is written once before the first run;
it is not tuned on scored days.

## Arm and comparators

- `llm_think_tool_qwen_ls`: the same model, server and settings as experiment 3 (Qwen3.5-4B Q4_K_M on the pinned
  llama-server, `--cache-ram 0`, seed 0, temperature 0, thinking capped at 4,000 tokens, strict schema, fallback per
  product to the tool's pick). Prompt `brain_bids_tool/1`. The brief is experiment 3's (same allowlist, own
  feedback of D-1, no date, no realised marginal of D) plus, per product, the tool's estimate for each quote:
  P(accepted) and the expected pay (quote x P x 4 h), and the tool's pick (highest expected pay).
- The tool is exactly the `learner` comparator (walk-forward by month, trained to two days before the month), so its
  pick on a day equals `learner`'s quote.
- Comparators: `learner` (= the tool alone) and `shift0` (bess's quotes).

## Score

As in experiment 3: `scripts/bid_plans.py` (stage 1 on bess's quotes, the arm's quotes decide acceptance and pay,
stage 2 re-solves DA), then `scripts/day_end_score.py plan:` (tier `sv75_0.3`, path `mid_bid_rid`, k = 0), fill 0.
Net EUR/day, differences paired by day, 7-day block bootstrap (2000 draws, seed 0), 95 % interval; "without its best
week" drops the consecutive 7-day block (from the first scored day) with the largest mean difference.

## Gates

1. **Development, 2026-04-01 to 2026-06-30** (warm-up from 2026-03-25): `llm_think_tool` at least +5 EUR/day over
   `learner` and over `shift0`, and positive over `learner` without its best week. If this fails, stop.
2. **Second development period, 2026-01-01 to 2026-03-24** (warm-up from 2025-12-25; it ends where the first
   period's warm-up starts): `llm_think_tool` − `learner` > 0 and > 0 without its best week. `learner` − `shift0`
   on this period is reported.

Only if both pass is a sealed test of `llm_think_tool` against `learner` and `shift0` proposed (its own protocol).

## Results

Not run.
