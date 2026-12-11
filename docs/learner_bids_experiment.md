# Experiment 5: confirm the learner's aFRR capacity quotes on new periods

Status: **fails on both periods (2026-12-11); the learner is not taken to the test.** The test period 2026-07-01 to 2026-11-22 stays sealed.

## Why

In experiments 3 and 4 (`docs/bidding_experiment.md`, `docs/bidding_tool_experiment.md`) the walk-forward `learner`
was a comparator. On the 91 development days (2026-04-01 to 06-30) it beat bess's quotes by +15.76 EUR/day
[−1.38, +30.48] (+11.50 without its best week), and the model did not beat it, with or without it as a tool. Before
a sealed test, the learner is checked as the candidate on periods it was not chosen on.

## The candidate, frozen

`learner` exactly as committed in `scripts/bid_brain.py` (7fd6e1e), unchanged since experiment 3 (49aae9b; the
refactor in 7fd6e1e reproduces its quotes): per product a `HistGradientBoostingClassifier` (300 iterations, learning
rate 0.05, depth 4, seed 0) of the highest accepted shift on gate-time inputs (bess's five-quote menu, 7 days of past
marginals, D-1 average and lowest accepted price, DA prices of D-1, ICON lead-2 solar and wind against their 7-day
mean, weekday, holiday), refitted at each month start on every product-day from 2024-01-08 to two days before the
month; quote = argmax quote x P(accepted). Nothing is tuned here.

## Periods

- **P1: 2025-01-01 to 2025-12-31** (the learner's first month trains on 2024 only).
- **P2: 2026-01-01 to 2026-03-24** (ends where the development period's warm-up starts).

One chain per arm from 2024-12-25 (warm-up) to 2026-03-24, then split by period.

Disclosure: on 2025, per-MW capacity revenue of bess's quotes and the five-shift menu was computed before
experiment 3, and `static-2` was chosen on it (so `static-2` is in-sample on P1, which favours the comparator). The
learner's quotes have never been scored on P1 or P2.

## Arms and score

`learner`, `shift0` (bess's quotes; must reproduce `fcr_share`'s plan on every day of P1 and P2, as in experiment 3
step 0), `static-2`. As in experiment 3: `scripts/bid_plans.py` (stage 1 on bess's quotes, the arm's quotes decide
acceptance and pay, stage 2 re-solves DA), then `scripts/day_end_score.py plan:` (tier `sv75_0.3`, path
`mid_bid_rid`, k = 0), one continuous replay per arm. Net EUR/day, differences paired by day, 7-day block bootstrap
(2000 draws, seed 0), 95 % interval; "without its best week" drops the consecutive 7-day block (from the period's
first day) with the largest mean difference. Fill 0 primary; fill 2 % (accepted only if quote <= marginal x 0.98)
as sensitivity.

## Gates (each period separately)

1. Fill 0: `learner` − the stronger of `shift0` and `static-2` at least **+5 EUR/day**, and **> 0 without its best
   week**.
2. Fill 2 %: `learner` − `shift0` > 0.

If both periods pass, a sealed test of `learner` against `shift0` on 2026-07-01 to 2026-11-22 is proposed in its own
protocol, committed before the test is scored. If either fails, the learner is not taken to the test.

## Results

**Step 0: passes.** `shift0`'s plan equals `fcr_share`'s on all 448 days of P1 and P2 (grid power, stored energy,
FCR share and pay, accepted aFRR MW: every difference 0).

**Gates: both periods fail.** Replay net, EUR/day, paired 7-day block bootstrap, 95 %:

| Period | `shift0` | `static-2` | `learner` | `learner` − `shift0` | `learner` − `static-2` | without its best week | fill 2 %: − `shift0` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| P1 2025 (365 d) | 534.76 | 544.49 | 537.62 | +2.86 [−6.03, +13.53] | −6.87 [−21.00, +5.51] | −8.45 | −2.87 [−13.01, +9.07] |
| P2 2026 Q1 (83 d) | 234.77 | 237.24 | 238.35 | +3.57 [−1.53, +8.31] | +1.11 [−7.60, +10.88] | −2.68 | +1.07 [−3.09, +4.87] |

Gate 1 needed +5 over the stronger control and > 0 without the best week; gate 2 > 0 at fill 2 %. P1 fails both
(`static-2` is in-sample on P1), P2 fails gate 1. The learner's +15.76 on the development days does not carry to
the other periods: there it is +3 over bess's quotes, inside the noise, and no better than shifting every quote two
levels down.
