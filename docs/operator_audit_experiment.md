# Experiment 7: operator audit (is there room for an LLM operator over a fixed policy family?)

Status: **registered 2026-12-16, before any chain of this audit is run.** No LLM is used. The reserved window
2026-07-01 to 2026-11-22 stays closed.

## Owner decision (2026-12-16)

- No more Claude Opus 5.5 runs (too many tokens). The local Qwen3.5-4B is the main model; Claude Haiku 5.5 at effort
  xhigh may serve only as a comparison arm.
- A frozen formula is wrong (experiment 6: r1_A +39.4 EUR/day on 2025, -14.0 on 2026 H1): the strategy must adapt.
  The research and evaluation workflow, its code and the adjustment procedure are fixed and versioned; the LLM only
  calls this pipeline (chooses what to run, reads the results, decides) and never writes code.
- The agent stays the main plan; rules and learners are tools, comparators or the floor.

Discussed with Codex in two threads (01a2662e-e442-7fd0-bce3-623ddd29ac64, three rounds; 01a27e26-e448-7371-89f2-
f5cef2465177, GPT-6.3 Astra high, two rounds). The second thread found that a monthly on/off choice of the carry
policy leaves little room: an acceptance rule would have chosen it at 12 of 16 reviews (11 of the next 12 months
profitable), and a perfect veto adds about 1.08 EUR/day. With five archived alternatives (spliced, plan-level fill
sensitivity, March-December 2025) the monthly hindsight best was 4.19 EUR/day above a 28-day ranking rule, 1.38 above a
56-day rule and 0.98 above carry-first. This audit measures that headroom properly before anything LLM-based is built.

## Question and stop rule

Among a fixed family of 8 policies, chosen once a month on settled data, how much does the hindsight-best monthly
choice (an upper bound for any operator, LLM or not) beat the strongest deterministic operator?

- **H = oracle - strongest control**, EUR/day, delivery replay (k = 0, fill 0), March 2025 to June 2026 (16 monthly
  reviews, 487 days), from continuous scheduled chains (the confirmation step below).
- **H < 2 EUR/day: stop the LLM-operator line.** Report the fixed adaptive pipeline (policy family, replay,
  deterministic operator) as the contribution; the reserved window stays closed.
- **H >= 2:** at most one frozen Qwen development experiment, registered separately before it runs. It passes only
  with >= +1 EUR/day over the strongest control, positive without its best month, and positive at fill 2 %; otherwise
  stop as above.

## Policy family (`scripts/research/policies/`, sha256)

| Policy | Mechanism | Origin | sha256 (first 12) |
| :--- | :--- | :--- | :--- |
| bess | baseline (`fcr_share`, bess's own decide) | bess v0.5.0 | - |
| carry_A | interday value: POS5 sizing += 0.5 x max(D-1 mean DA, 0) + POS0 quote | exp 6 r1_A (locked nominee) | 97c33a0824fe |
| carry_A2 | interday value: POS5 sizing += POS0 quote + DA / (0.95 x 4) | exp 6 r2_A2 | 97bdca1c38fc |
| carry_A3 | interday value: 1.5 x (POS0 + 0.28 NEG0 quote + 1.05/0.95 x DA/4) | exp 6 r2_A3 | 592765cb724f |
| quotes_B | reserve economics: learner EV quotes, bess sizing | exp 6 r1_B (rendered params) | bcc95ee0ef0c |
| quotes_ctrl | reserve economics: EV quotes with shifts, EV sizing x 1.44 | exp 6 r1_ctrl c003 (rendered) | 01828723fa8e |
| carry_concave | interday value: concave terminal value (new) | this audit | ea5a9317e05d |
| carry_backed | delivery risk: carry_A with NEG5/NEG0 sizing x 0.5 (new) | this audit | 5ad7fe83d411 |

- carry_concave: energy left at 24:00 is worth 4 h x POS0 quote / 1.0526 + 0.95 x max(D-1 mean DA, 0) EUR per MWh up
  to 1.0526 MWh (backing for 1 MW of overnight POS) and nothing beyond, in stage 1b and stage 2; the solver weighs it
  against the day's forecast evening prices. The planner's terminal hook gained this concave form
  (`{"cap_mwh": c, "eur_per_mwh": v}`); linear and absent terminal values are unchanged (January 2025 smoke test:
  bess and carry_A identical to the earlier 2025 chain, max difference 0.0).
- Amendment (2026-12-16, before any result was read): the first form restricted the end energy to a 0.1 MWh grid
  (bess's discrete TerminalValue) and stage 2 became infeasible on a day where the reserve constraints left no grid
  point; carry_concave's 2025-2026 chain failed, the other seven completed and were not looked at. Replaced by an exact
  LP form (a variable s in [0, cap], s <= end energy, v x s in the objective, as a pseudo-market); January 2025 net
  287.28 vs 287.27 with the grid. All 16 chains are re-run.
- carry_backed: carry_A, with the sizing value of NEG blocks 5 and 0 halved (r1_A's unbacked NEG was 1.94 vs 0.68
  MWh/day for bess).
- Disclosure: the two new policies were designed after the 2026 H1 failure was seen; all of 2025 and 2026 H1 is
  development data.

## Chains and replay

- One continuous chain per policy, 2025-01-01 to 2026-06-30 (546 days, 7-day warm-up), at fill 0 and fill 2 % (16
  chains). Stage-1 information 12:00 as bess.
- Delivery replay of all arms (`scripts/day_end_score.py`, tier sv75_0.3, path mid_bid_rid), bess's ledger, k = 0;
  daily net per policy and fill.

## Operators (decisions at each review)

A review takes place before the first delivery day D0 of each month, March 2025 to June 2026. It sees the replayed
daily net of days up to D0 - 3 (day D settles and is published at D+1 10:00, after the D0-1 09:00 gate). B1 = the
last 28 settled days, B2 = the 28 days before. Decisions use the fill-0 replays (the acceptance rule's fill check uses
the fill-2 % replays). January and February 2025 are bess for every operator.

| Operator | Rule |
| :--- | :--- |
| always_bess | bess every month |
| rank28 | the policy with the highest mean net over B1 |
| rank56 | the highest mean net over B1 and B2 |
| accept | incumbent (bess at the first review); switch to the challenger with the highest B1 gain among those with: B1 mean gain over the incumbent >= +5, B2 gain >= 0, B1 gain without its best 7-day block > 0, B1 gain at fill 2 % > 0 |
| carry_first | carry_A, unless its B1 mean is below bess's; then bess |
| oracle | the policy with the highest mean net of the month itself (hindsight; not an operator) |

The strongest control is the control (all but oracle) with the highest mean over the 16 months, picked after the
fact (this makes H smaller, not larger).

## Estimates and confirmation

1. Spliced: each operator's daily net is the chosen policy's own continuous-chain net. Reported per operator, fill 0
   and 2 % (the same decisions), for 2025 March-December, 2026 H1 and the whole span; paired 7-day block bootstrap
   (2000 draws, seed 0) for oracle - control.
2. Continuous: the oracle's and the strongest control's monthly schedules are re-planned as continuous scheduled chains
   (a fresh decide worker at each month switch; stored energy carried) at fill 0 and 2 %, and replayed. H is taken from
   these; the splice error is reported.

Code: `scripts/research/audit.py` (chains, operators, confirmation). Results: `results/brain/research/audit/`.
