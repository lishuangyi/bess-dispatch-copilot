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

## Results (2026-12-16)

Chains: 16 of 16 completed (after the amendment above), no failed decides. Mean daily net over the whole chain
(2025-01-01..2026-06-30, replay k = 0), EUR/day:

| Fill | bess | carry_A | carry_A2 | carry_A3 | carry_backed | carry_concave | quotes_B | quotes_ctrl |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 493.46 | 515.15 | 515.28 | 515.50 | 515.16 | 514.48 | 500.93 | 506.54 |
| 2 % | 483.30 | 502.17 | 504.31 | 502.93 | 501.80 | 503.60 | 489.54 | 492.55 |

Operators over the 16 review months (2025-03..2026-06, 487 days), spliced from the policy chains, EUR/day:

| Operator | Fill 0 | vs bess [95 % CI] | 2025-03..12 | 2026 H1 | Fill 2 % |
| :--- | ---: | ---: | ---: | ---: | ---: |
| always_bess | 522.41 | - | 588.79 | 410.18 | 511.74 |
| rank28 | 544.58 | +22.17 [+14.94, +29.81] | 623.18 | 411.69 | 531.12 |
| rank56 | 543.53 | +21.12 [+13.41, +28.69] | 621.29 | 412.09 | 532.95 |
| accept | 542.07 | +19.66 [+11.54, +27.57] | 623.76 | 403.96 | 527.61 |
| **carry_first** | **547.43** | **+25.02 [+17.62, +32.79]** | 629.37 | 408.90 | 534.60 |
| oracle (hindsight) | 551.36 | +28.95 [+21.13, +36.90] | 631.06 | 416.63 | 536.79 |
| fixed carry_A | 542.71 | +20.30 | 629.37 | 396.22 | 528.89 |
| fixed carry_concave | 542.90 | +20.49 | 621.78 | 409.54 | 531.71 |
| fixed quotes_ctrl | 534.86 | +12.45 | 611.49 | 405.31 | 520.19 |

carry_first (carry_A, bess when carry_A's last 28 settled days are below bess's) is the strongest control: it kept
carry_A to March 2026 and switched to bess from April 2026. The ranking rules and the acceptance rule lose 3-5 EUR/day
to it: picking by recent results chases noise.

Confirmation (continuous scheduled chains, replayed; oracle - carry_first, paired 7-day block bootstrap):

| Fill | H [95 % CI] | Without best week | 2025-03..12 | 2026 H1 | Splice error oracle / control |
| :--- | ---: | ---: | ---: | ---: | :--- |
| 0 | **+3.75 [-0.32, +8.84]** | +2.10 | +2.36 | +6.11 | -0.18 / 0.00 |
| 2 % | +2.94 [-1.32, +8.04] | +1.36 | +1.75 | +4.96 | +0.76 / 0.00 |

By month (fill 0): 2025-03 +7.3, 04 +0.6, 05 0.0, 06 +11.0, 07 +2.4, 08 +2.3, 09 +0.1, 10 0.0, 11 0.0, 12 -0.2,
2026-01 0.0, 02 +5.2, 03 +16.9, 04 +2.2, 05 +5.3, 06 +6.8.

Reading (per the registered rule):
- **H = +3.75 >= 2: the LLM-operator line is not stopped.** At most one frozen Qwen development experiment is
  allowed, registered separately before it runs: >= +1 EUR/day over carry_first, positive without its best month,
  positive at fill 2 %.
- The bound is thin. Its 95 % interval includes 0, most of it sits in three months (2025-03, 2025-06, 2026-03 give
  about 60 % of the total), and the oracle is hindsight. To clear +1 an operator must capture about a quarter of it
  without losing elsewhere, while every deterministic rule that used recent results did worse than carry_first.
- The four carry variants are within 1 EUR/day of each other over the whole span; the concave terminal value is the
  only carry variant near bess in 2026 H1 (409.54 vs 410.18) but gives up about 7.6 EUR/day in 2025.

## Experiment 7b: the frozen LLM operator (registered 2026-12-16, after the audit, before any model call)

The owner approved the one development experiment the audit allows. Code `scripts/research/operator_llm.py`
(prompt `operator/1`), results `results/brain/research/operator/`.

- **Arms.** `qwen` (main): Qwen3.5-4B on the pinned llama-server (`qwen_ls`, build b1-1579b02, one slot, seed 0,
  temperature 0, `--reasoning auto`, context 12,288), thinking capped at 4,000 tokens, strict JSON schema, replies
  recorded. `haiku` (comparison only): Claude Haiku 5.5, effort xhigh, headless `claude -p` with no tools, no settings,
  no MCP, the same system prompt, packet and JSON schema, replies recorded. Control: carry_first (the audit's strongest
  deterministic operator).
- **Reviews.** The 16 monthly reviews of the audit (2025-03..2026-06), sequential (the packet names the operator's
  current policy and how long it has run). January-February 2025 are bess.
- **Packet (fixed code, settled data only, days <= D0 - 3).** Per policy, from its own shadow chain (the audit's
  fill-0 and fill-2 % replays): L28 and P28 net, both vs bess, L28 vs bess at fill 2 %, four weekly differences vs
  bess, L28 differences to bess by market (DA, aFRR capacity, aFRR energy, FCR, recovery cost), energy at midnight,
  unbacked NEG energy. Market indicators for L28, P28 and the same 28 days a year earlier: DA mean, DA max - mean,
  aFRR POS clearing price at 20-24 h, 0-4 h and 4-20 h, NEG at 20-24 h and 0-4 h. The system prompt describes the
  eight policies' mechanisms. Only the month of the year is shown, no year or date.
- **Answer.** `{assessment, policy}`. Floor: a policy whose L28 net is below bess's is replaced by bess. An invalid or
  failed reply takes carry_first's choice for that month (counted).
- **Scoring.** Each arm's schedule as one continuous scheduled chain (2025-01-01..2026-06-30), fill 0 and 2 %,
  replayed with the audit's settings, paired against carry_first's continuous chain over 2025-03..2026-06.
- **Pass (qwen only), all three:** mean >= +1 EUR/day over carry_first at fill 0; positive without its best month;
  positive at fill 2 %. Reported besides: 95 % CI (7-day block bootstrap), per month, choices, floor hits, invalid
  replies, Haiku's result under the same criteria (no claim attached to it).
- **If qwen fails,** the LLM-operator line stops: the contribution is the fixed adaptive pipeline with carry_first as
  its operator; the reserved window stays closed. **If it passes,** the next step (a frozen system on the reserved
  window) needs the owner's decision; nothing is opened automatically.
- Caveats stated in advance: all 16 months are development data already used in the audit; Haiku 5.5's training
  data run to mid-2026, so it may know the German market of 2025-2026 (the packet hides the year, which reduces but
  does not remove this); Qwen3.5-4B's cutoff is earlier.

### Experiment 7b results (2026-12-16)

All 32 calls answered with a valid policy; the floor never changed a choice. Qwen: about 20 min on the local GPU in
total (the first launch failed before any call: the server had been started with a relative model path, which the
pinned-hash check could not open; restarted with the absolute path). Haiku: 0.08 USD in total.

Choices per month (carry_first / hindsight best / qwen / haiku):

| Month | carry_first | oracle | qwen | haiku |
| :--- | :--- | :--- | :--- | :--- |
| 2025-03 | carry_A | quotes_ctrl | quotes_ctrl | quotes_ctrl |
| 2025-04 | carry_A | carry_A3 | quotes_ctrl | carry_A2 |
| 2025-05 | carry_A | carry_A | carry_A3 | carry_A3 |
| 2025-06 | carry_A | quotes_ctrl | carry_A | carry_A3 |
| 2025-07 | carry_A | carry_concave | quotes_ctrl | carry_backed |
| 2025-08 | carry_A | carry_A3 | carry_A2 | carry_backed |
| 2025-09 | carry_A | carry_A3 | carry_A3 | carry_backed |
| 2025-10..2026-01 | carry_A | various carry | carry_A3 | carry_A3 |
| 2026-02 | carry_A | carry_concave | carry_concave | carry_concave |
| 2026-03 | carry_A | bess | carry_A2 | carry_A2 |
| 2026-04 | bess | carry_concave | bess | bess |
| 2026-05 | bess | quotes_B | carry_concave | carry_concave |
| 2026-06 | bess | quotes_B | quotes_B | quotes_B |

Continuous scheduled chains, replayed, vs carry_first (547.43 EUR/day at fill 0, the same as in the audit's
confirmation), 2025-03..2026-06:

| Arm | Fill | Net | vs carry_first [95 % CI] | Without best month | Fill 2 % |
| :--- | :--- | ---: | ---: | ---: | ---: |
| qwen | 0 | 544.01 | **-3.42 [-8.99, +2.37]** | -4.44 | -3.48 |
| haiku | 0 | 548.37 | +0.94 [-2.61, +5.42] | +0.21 | +0.71 |

By month, qwen (fill 0): 2025-03 +7.3, 04 -31.7, 05 -7.0, 06 -1.8, 07 -25.9, 08 -6.9, 09 -0.8, 10..2026-01 0.0,
02 +5.2, 03 +8.4, 04 -5.1, 05 -8.0, 06 +12.1. Haiku is identical to qwen from October 2025 on; in April-August 2025
its monthly differences were between -2.5 and +0.6 EUR/day, where qwen's were -31.7 (April) and -25.9 (July).

- **qwen fails all three conditions. Per the registered rule the LLM-operator line stops.** The contribution is the
  fixed adaptive pipeline (eight-policy family, shadow replay, packet code) with carry_first as its operator; the
  reserved window stays closed.
- Qwen's loss comes from two months in which it moved to quotes_ctrl (April and July 2025) after a single strong
  week, as the 28-day ranking rule did. Haiku read the same packet more carefully (it noted that quotes_ctrl's lead
  was one week) and roughly matched carry_first, +0.94 [-2.61, +5.42], just below the +1 bar it was not formally
  held to; it may also know the 2025-2026 market (see caveats).
- Both models captured the hindsight gains of 2026-02, 2026-03 (choosing carry_A2 over carry_A) and 2026-06, and
  both lost in 2026-04 and 2026-05.
