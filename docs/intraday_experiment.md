# Experiment 2: a closed-loop brain that trades intraday above a rule floor

Status: **stopped at step 1 (2026-12-11): there is no room for intraday trades above the floor.** The protocol
below was committed (d605cce) before any result was computed; the results follow it. The language model was not run.
The test period 2026-07-01 to 2026-11-22 stays sealed.

## Why a closed loop

Experiment 1 asked the model for one number per day at D-1 08:00 (the day-end stored energy). The screens showed the
day-specific value of such early choices comes from what is unknown at that time (awards, activations, realised
prices), so no gate-time selector captured it ([brain_experiment.md](brain_experiment.md)). A brain that acts again
when information arrives may: after the DA and reserve results, and on the delivery day once the first fills, the
stored energy and fresh prices are seen.

## Roles

- **Rule floor** (operator limits; bess's current settings as the user chose on 2026-12-11): what a trade may never
  do. Not a strategy.
- **Brain** (the language model, in step 2): reads the situation and decides whether and how to trade.
- **Controller**: turns the decision into grid power per quarter on top of bess's plan.
- **Validator**: checks the floor; a trade that breaks it is not executed (the day holds).

## The decision

The DA position and the reserve awards of `fcr_share` (bess's best plan in the 2026 replays) stay fixed. At each gate
the brain chooses **hold** or **one trade**: move S MWh of stored energy from one 4-hour block of the local day to
another (charge in the buy block, discharge in the sell block, in either order), S in {0.25, 0.5, 1.0}. A leg changes
the stored-energy rate evenly over its block, so the day ends at the planned stored energy; the grid power follows
from the plan's power and the efficiencies (`src/copilot/brain/intraday.py`).

| Gate | Time | Blocks | Menu |
| :--- | :--- | :--- | :--- |
| G1 | D-1 before IDA1 (15:00), after the DA and reserve results | all six of D | hold + 90 trades |
| G2 | D 10:00, before IDA3 | 12-16, 16-20, 20-24 | hold + 18 trades, after G1's trade |

## Rule floor v1 (bess's settings)

| Rule | Limit |
| :--- | :--- |
| F1 reserve band | stored energy within the FCR energy band of offered blocks and the 60 min aFRR reservation of the accepted capacity, at the start and end of every quarter |
| F2 power | grid power within P minus the FCR and accepted aFRR power of each direction |
| F3 cycles | stored charge of the day at most 2 x 2 MWh (bess `max_cycles_per_day`, basis stored charge) |
| F4 price sanity | no buy leg in a block with a DA price above 500 EUR/MWh, no sell leg in a block with a DA price below 0 |

Where bess's own plan is already outside F1-F3 in a quarter, a trade must not move it further out. Operator margin
above the reserve band: 0.

## Settlement

- First order: the change of grid energy per quarter at the intraday index ID-AEP (DA where missing), less a cost of
  **10 EUR per MWh of grid energy traded** (primary; sensitivity 0, 5, 20, 50). ID-AEP is the volume-weighted price of
  continuous trades in the quarter, not an auction price or a fill: results at it are optimistic.
- Full: bess's delivery replay of the changed plan (second by second, aFRR tier `sv75_0.3`, path `mid_bid_rid`,
  lead 2, ledger k = 0, the stored-energy mark of bess's three-market replay) plus the trade's first-order cash. The
  replay counts the side effects: recovery orders and their 50 EUR/MWh spread, aFRR energy bids withdrawn, shortfalls.

## Step 0: the floor costs `fcr_share` nothing

Count the quarters in which `fcr_share` itself is outside F1-F4 on the development period. The floor binds only
discretionary trades, so its cost to `fcr_share` is zero by construction; the counts show how often the plan is
already at a limit.

## Step 1: is there anything to capture? (CPU, hindsight)

Development period 2026-04-01 to 2026-06-30 (gate); 2025 and 2026-01-01 to 03-31 reported for context.

- Oracle: per day the feasible (G1, G2) pair with the highest first-order cash in hindsight. Also G1 only and G2 only.
- The oracle's trades are replayed in full against `fcr_share` on the same days and opening state.
- **Pass: the replayed oracle earns at least +10 EUR/day over `fcr_share`** (mean over the development days, cost
  10 EUR/MWh). Below that the design has nothing worth learning and is dropped, whatever the model might do.

## Step 2: the brain (only if step 1 passes)

The model decides at G1 and G2 from information published by each gate; two calls per day. Arms: `fcr_share`
(hold), the model, and same-information comparators (rolling best action of the last settled days; a walk-forward
learner on gate features). Ablation: the model at G2 without the morning's market updates. **Pass: the model earns at
least +5 EUR/day over `fcr_share` and over the best comparator, still positive without its best week** (paired 7-day
block bootstrap, 95 % interval reported). Publication times of every input (ID-AEP, activations, awards) are
established before step 2 so that no value is shown before it was public.

## What this cannot show

ID-AEP is not a fill. A pass in step 2 says the brain picks better intraday trades than rules on the same information
at index prices; real auction prices and fills must be checked before any money is at stake.

## Results (2026-12-11, `scripts/intraday_screen.py`)

**Step 0.** `fcr_share` itself is never outside F1-F3 on the development days; 28 of 8,736 quarters are outside F4
(charging above 500 EUR/MWh or discharging below 0; 2025: 24 of 35,040). The floor costs it nothing.

**Step 1: fails.** Hindsight first-order value of the best (G1, G2) pair per day, EUR/day:

| Period | Days | cost 0 | 5 | 10 (primary) | 20 | 50 | G1 only | G2 only | days with any feasible trade |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-04-01..06-30 (gate) | 91 | 0.00 | 0.00 | **0.00** | 0.00 | 0.00 | 0.00 | 0.00 | 3 |
| 2025 | 365 | 0.17 | 0.12 | 0.08 | 0.02 | 0.00 | 0.08 | 0.00 | 1 % |
| 2026-01-01..03-31 | 90 | 0.14 | 0.08 | 0.02 | 0.00 | 0.00 | 0.02 | 0.00 | 1 % |

Since the oracle is zero, the full replay was not needed. Why: `fcr_share` sells nearly the whole battery as aFRR
capacity during the day (on the development days the 4-hour blocks 08-12 and 12-16 are pinned, i.e. without 0.25 MWh
of free band, on 79 % and 82 % of days; 04-08 49 %; 16-20 25 %). With 1 MW accepted in both directions the 60 min
reservation leaves a band of zero width (stored energy exactly 1.05 MWh), and in the free blocks the MILP's plan
already sits on a band edge or at full power. Every trade has to pass through a pinned quarter or push past an edge.
The plan has used all of the battery's flexibility; an intraday trade could only displace aFRR capacity (75 % of
`fcr_share`'s development net: 430 of 569 EUR/day) or the DA arbitrage the plan already holds.

Conclusion for the brain: on this plan the money is in what is sold at D-1 (aFRR capacity bids, 09:00), not in
trading the remaining energy on D.
