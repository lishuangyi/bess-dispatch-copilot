# Experiment 6: the LLM as the brain that tunes bess's tools (many architectures, several rounds)

Status: **rounds 1-3 run; the nominee r1_A failed the 2026 H1 validation (2026-12-12); campaign stopped.** The test period 2026-07-01 to 2026-11-22 stays sealed.

## Decision and success criteria (owner, 2026-12-11 to 12)

The owner chose channel 4 of `docs/agent_next.md` and added: the LLM is the brain; it calls the existing tools (bess's
planner and quantile quotes, the learner, a backtest), reads what they return and what was settled, and adjusts the
tools to reach the goal; many agent and tool data-flow architectures, from cases or invented, over several rounds. A
stronger model may be the brain for this work. Uplift is attributed to the agent through the tools it configures (the
daily bid is computed by what the agent set; the local daily agent keeps handling exceptions). Success criteria, both
pre-registered:

1. **Trading claim:** one frozen system against frozen `fcr_share` on the sealed period: at least +5 EUR/day paired
   net replay P&L, 95 % lower bound above 0, positive without the best week and at fill 2 %. For a rolling
   architecture the frozen agent (model, brief, tools, budget) keeps adjusting through the test on data available at
   each review.
2. **Live claim** (separate, later): replay non-inferiority (lower bound above −5 EUR/day) plus positive net avoided
   losses on pre-registered incident classes.

This experiment addresses claim 1. The architecture portfolio and the period ladder were worked out with Codex
(thread 01a2662e-e442-7fd0-bce3-623ddd29ac64).

## The tool the brain configures

`scripts/research/plans.py`: bess's `fcr_share` planner with one hook, `decide(ctx, state)`, called once per delivery
day at the aFRR capacity gate (D-1 09:00). It returns per direction (POS, NEG) and 4-hour block a `quote` (the offered
price: accepted iff quote <= marginal, paid the quote x 4 h per MW) and optionally a `value` (what stage 1 uses to size
the offer; bess uses its quote, treating acceptance as certain). bess's own stage 1 sets the FCR share, which is kept;
if `value` differs, a stage 1b re-sizes the aFRR offers with the FCR share fixed; stage 2 re-solves DA with the
accepted MW. With bess's own decide it reproduces `fcr_share` exactly (checked on 2024 Q2: plan, stored energy, FCR,
aFRR MW and pay identical, for bess's own decide, a sandboxed echo of it and the family's defaults). Both arms use
bess's forecast vintage (its noon DA forecast), so that inherited simplification is common to every comparison.

`ctx` (`scripts/research_ctx.py` -> `results/brain/research/ctx.parquet`): bess's 19 quantile quotes and its
choice; a walk-forward learner's P(accepted) at each level (refitted monthly on product-days from 2024-01-08, none
before about 60 days of training); 7 past marginals, D-1 average and lowest accepted price; DA prices of D-1; ICON
lead-2 solar and wind against their 7-day mean; weekday, month, holiday. No absolute date.

## Isolation

- `decide` runs in a bubblewrap sandbox (`scripts/research/sandbox.py`): the Python environment read-only, no data,
  no repository, no network; it receives one day's context at a time over a pipe.
- The researcher is a headless Claude Code session (`claude -p`, Claude Opus 5.5, effort high) started in its
  workspace with `--permission-mode dontAsk`, no setting sources, no MCP servers, auto-memory off. Allowed: read and
  edit inside the workspace, the evaluator wrapper and the sandboxed Python wrapper; web tools and sub-agents denied.
  A probe confirmed: reads and writes outside the workspace, other shell commands, command chaining and web search
  are refused.
- The workspace holds data clipped at the round's cutoff and bess's results on the allowed periods only. The
  evaluator (outside the workspace) refuses other periods and calls over budget, snapshots each candidate, and charges
  failed calls.
- The researcher model's training data end in June 2026: the 2026 H1 validation is a retrospective screen for it;
  the sealed test lies after its cutoff.

## Architecture portfolio (Codex and Claude, 2026-12-12)

| Id | Architecture | The LLM changes | Round |
| :--- | :--- | :--- | :--- |
| A | Offline researcher: analyse, propose a `decide`, evaluate, revise | code (quotes, sizing) | 1 |
| B | Constrained optimiser (OPRO-style) over a typed parameter family (`scripts/research/family.py`) | parameters | 1 |
| C | Scenario-based sizing: brain-configured award scenarios, a what-if MILP compares candidate vectors | scenario and choice rules | 2 |
| D | Program evolution (FunSearch / AlphaEvolve style): an archive of diverse policies, mutated and recombined | code | 2 |
| E | Rolling monthly brain with validated lessons (journal; a lesson kept only if it holds on several settled blocks) | code, monthly | 2 |
| F | Tool maker (LATM): the brain specifies a helper (e.g. acceptance calibration), a trusted harness fits it | tools | 2-3 |
| G | Orchestrator with specialists (quote calibration, sizing, replay costs) | code | 3 |
| H | Trader and risk reviewer pair | code | 3 |
| I | Ensemble of brain-designed policies with a fixed agreement rule | selection rule | 3 |

Each family is compared with an equal-budget non-agent search on the same tools (round 1: random search over B's
family, 40 evaluations, seed 0).

## Period ladder

1. **Search 2024** (Q1 history only; evaluation folds 2024 Q2, Q3, Q4, each its own chain with a 7-day warm-up).
2. **Development 2025, released step by step:** round 1's candidates are scored on 2025 Q1-Q2 (plan level, then
   replay for the best); round 2 sees data to 2025-06-30 and is scored on 2025 Q3; round 3 sees data to 2025-09-30;
   2025 Q4 is used once to rank the shortlist. Every promotion attempt is recorded. A released block is development
   data from then on.
3. **Validation 2026 H1** (181 days): at most two nominees, locked before either is scored: at least +5 EUR/day over
   `fcr_share` in full replay, > 0 in each quarter, > 0 without the best week, > 0 at fill 2 %; the passer with the
   higher mean (ties: the weaker quarter) goes on. No revisions or replacements after it is seen.
4. **Sealed test 2026-07-01 to 11-22:** criterion 1, once, one frozen system.

A family is retired if its best candidate loses to `fcr_share` on the next released block or its plan-level gain
reverses in full replay. If no nominee clears validation, the campaign stops and the sealed test stays closed.

## Round 1 (registered 2026-12-12)

- Runs `r1_A` (architecture A, 40 evaluations) and `r1_B` (architecture B, 40 evaluations), Claude Opus 5.5, effort
  high, cutoff 2024-12-31, folds 2024Q2, 2024Q3, 2024Q4, fill 0 by default (fill 2 % allowed). Control `r1_ctrl`:
  random search over B's family, 40 evaluations, seed 0, the best by mean plan-level delta over the folds.
- Each run submits one final candidate. Scoring after the round (by the experimenter): plan level on 2025 Q1 and
  Q2 for the three finals; the round's leader (highest 2025 H1 mean) also in full replay on 2025 H1.
- What round 2 may learn from round 1: the researchers' journals and 2024 results; 2025 H1 results only in aggregate
  per candidate (mean, per quarter), as development data.

## Architecture E, rolling monthly brain (registered 2026-12-12, started with round 1)

- Run `r2_E` (`scripts/research/rolling.py`): one session per month from 2025-01 to 2025-06, Claude Opus 5.5, effort
  high, budget 6 evaluations a month on the six previous months (each month its own chain; default the last three).
  Data to the last day of the previous month (all known at the month's first gate). It carries its journal, lessons
  (kept only if they hold on at least two settled months) and its committed policy; `record.md` shows the settled
  plan-level result of each committed month against bess. It starts from bess's own policy. If a month's session
  writes no `final/decide.py`, the incumbent stays.
- Scored forward: the committed schedule on 2025 Q1 and Q2 (quarter chains, plan level, as round 1's finals), then
  replay if it leads. Every month it commits is scored on days it had not seen.
- The planner gained month periods and candidate schedules (2026-12-12, while round 1 ran); a test showed a schedule
  of bess-equivalent policies equals bess on 2025-01 and 02, and existing paths are unchanged.

## Architecture D, program evolution (registered 2026-12-12)

- Run `r2_D` (`scripts/research/evolve.py`): same cutoff, folds and budget as round 1 (2024-12-31; 2024 Q2-Q4; 40
  evaluations: 8 generations x 5 children). Archive seeded with bess's own decide. Per child: two best members and
  one random member as parents; one headless Claude Opus 5.5 call with no tools writes a full `decide` (one idea per
  child, at most 8 KB) from the brief and the parents' code and fold scores; the evaluator scores it. Final: the best
  mean among members positive on every fold (else the best mean). Scored with round 1's finals.

## Round 2 (registered 2026-12-12, 17:55)

- Validation of round 1 finals on 2025 Q3-Q4 (not seen by any round 1 run; plan level and replay, as for 2025 H1).
- `r2_Ainc`: researcher (architecture A) seeded with r1_A's final as the incumbent (`incumbent/decide.py` and its
  rationale): improve it or keep it. Cutoff 2025-06-30, periods 2024Q2..2025Q2 (default 2024Q4, 2025Q1, 2025Q2),
  budget 40. Scored forward on 2025 Q3-Q4 against bess and against r1_A.
- `r2_A2`, `r2_A3`: independent repeats of r1_A (same brief, cutoff 2024-12-31, folds, budget). They measure the spread
  of the researcher process: does it find the terminal-value hole (or something as good) again? Scored on 2025 H1 like
  r1_A.
- `r2_D` resumes. At most three LLM sessions at once.

## Results

### Round 1 and the first new architectures (2026-12-12)

Searches (2024 Q2-Q4 folds, plan level, delta vs bess, EUR/day):

| Run | Architecture | Evaluations used | Search mean | Final policy |
| :--- | :--- | ---: | ---: | :--- |
| r1_A | Researcher (free analysis, writes `decide`) | 9 of 40 | +37.90 | bess's quotes; POS block 5 sizing value += 0.5 x mean DA(D-1) + POS0 quote (energy kept over midnight has value; bess's one-day objective gives it none) |
| r1_B | Optimiser over the parametric family | 6 of 40 | +4.65 | learner EV, quotes only down (band -2..0), gamma 2, 6 % anchor to the 7-day min marginal, bess sizing |
| r1_ctrl | Random search over the family (no LLM) | 48 (see note) | +9.76 | c003 (EV quotes with shifts, EV sizing x1.44) |
| r2_E | Rolling monthly brain, 2025-01..06 | 4 in 6 months | - | bess's own policy every month (no change found consistent across months) |
| r2_D | Program evolution | 4 of 40 | +2.52 | interrupted; resumed later (below) |

Notes. The family had a bug: with a large shift the EV band could be empty and decide crashed (the day used bess's
values). 8 control candidates crashed; after the fix they were re-evaluated (budget 40 -> 48, all below c003). B's
final never hits the case. D's first attempt sent every child with a wrong path (refused, nothing charged); its second
attempt lost 36 of 40 children to failed calls while several sessions ran (evolve now retries and logs replies).

Forward, 2025 H1 (181 days; none of the runs saw 2025), plan level (`scripts/research/score.py`):

| Arm | 2025 Q1 | 2025 Q2 | Mean | Without best week | Fill 2 % |
| :--- | ---: | ---: | ---: | ---: | ---: |
| A | +13.81 | +43.81 | +28.89 | +26.47 | +27.67 |
| ctrl | +2.32 | +29.07 | +15.77 | +12.93 | +11.53 |
| B | +4.45 | +19.60 | +12.07 | +5.90 | +8.49 |
| E | 0 | 0 | 0 | 0 | - |

Delivery replay, 2025 H1 (`day_end_score.py plan:`, tier sv75_0.3, path mid_bid_rid, k = 0; bess = the same planner's
bess plans; paired 7-day block bootstrap, 2000 draws, seed 0):

| Arm | Net EUR/day | vs bess [95 % CI] | Without best week | Q1 | Q2 | dAFRR cap | dDA | dAFRR energy |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bess | 519.71 | - | - | - | - | - | - | - |
| A | 560.60 | **+40.89 [+28.10, +55.07]** | +37.86 | +24.94 | +56.66 | +77.41 | -49.15 | +31.21 |
| ctrl | 548.54 | +28.83 [+14.36, +43.93] | +25.49 | +16.06 | +41.46 | +42.46 | -26.65 | +5.24 |
| B | 531.13 | +11.42 [+1.60, +26.04] | +5.83 | +4.86 | +17.92 | +12.55 | -0.48 | +1.40 |

A carries about 0.94 MWh over midnight (bess 0.02). It pays about 27 EUR/day more recovery cost (c0, in the net),
and its stored-energy value per chain is the same as bess's (inv 0.32 vs 0.37 EUR/day), so the gain is not
borrowed inventory. Reading: an open-ended researcher found a structural hole in bess (no terminal value of stored
energy, so POS 20-24 h and POS 0-4 h are almost never offered), and it holds forward and in replay. In the
parametric family the LLM optimiser did not beat random search. The monthly brain changed nothing.

### Round 1 finals on 2025 H2 (validation step, 2026-12-12 evening)

Plan level (184 days):

| Arm | 2025 Q3 | 2025 Q4 | Mean | Without best week | Fill 2 % |
| :--- | ---: | ---: | ---: | ---: | ---: |
| A | +46.16 | +26.16 | +36.16 | +34.48 | +33.61 |
| ctrl | +26.44 | +7.04 | +16.74 | +13.04 | +15.28 |
| B | +6.13 | +12.94 | +9.53 | +6.23 | +11.27 |

Delivery replay (same settings as H1):

| Arm | Net EUR/day | vs bess [95 % CI] | Without best week | Q3 | Q4 | d recovery cost | d inventory |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bess | 550.97 | - | - | - | - | - | - |
| A | 587.83 | **+36.86 [+27.88, +46.41]** | +34.92 | +48.31 | +25.41 | +6.14 | -0.01 |
| ctrl | 564.85 | +13.88 [+4.95, +24.67] | +10.52 | +22.72 | +5.05 | +3.16 | -0.53 |
| B | 559.45 | +8.48 [+1.21, +17.94] | +5.13 | +6.70 | +10.26 | +0.02 | +0.00 |

r1_A is positive in all four 2025 quarters in replay (+24.9, +56.7, +48.3, +25.4), lower bound above +27 in both
halves. It is the round's nominee for the 2026 H1 validation step.

### Round 2 researchers and the nominee checks (2026-12-12 evening)

- r2_Ainc (seeded with r1_A, cutoff 2025-06-30, 6 evaluations) kept the incumbent unchanged: sizing x1.5 / x0.8 on
  the other products (+23.16 / +26.32 vs the incumbent's +26.16 on 2024Q4-2025Q2) and a bigger POS5 bump (+25.74)
  did not beat it.
- r2_A2 and r2_A3 (independent repeats of r1_A) both found the same hole: A2 value_POS5 = q5 + q0 + DA/(0.95 x 4)
  (search +37.50, 9 evaluations), A3 a next-day credit (POS0 quote + 0.28 x NEG0 quote + 1.105 x DA/4) x 1.5
  (search +38.35, 11 evaluations). A2 on 2025, plan level: +12.41 / +43.31 / +44.04 / +25.44 by quarter, +31.37.
  Three of three researcher sessions found the mechanism.
- 2025 full-year replay of the repeats (bess 534.76 EUR/day; same settings): A2 +33.77 [+24.73, +43.02], without best
  week +32.17, by quarter +22.4 / +54.3 / +33.7 / +24.6; A3 +39.33 [+31.60, +47.36], +38.17, +26.1 / +55.3 / +50.4 /
  +25.4. Plan level A3 +32.75 (fill 2 % +30.88).

Nominee: r1_A only (agreed with Codex); A2 and A3 serve as sensitivity checks. Before 2026 H1 is opened, checks on
2025 (`scripts/research/check_nominee.py`): r1_A and bess each planned as one continuous 2025 chain, with the stage-1
forecast information at 12:00 (as bess) and at 09:00 (the aFRR gate), at fill 0 and 2 %, each replayed; the paired
result under k = 0, k = 1 and with the stored-energy mark at zero; reserve shortfalls; sha256 of the nominee, its
inputs and the scoring code. The planner's information time became an environment setting for this
(`RESEARCH_INFO_TIME`, default 12:00 = unchanged).

- r2_D (program evolution) completed 40 evaluations: best g8_c2, search +7.42 (2024 Q2/Q3/Q4 +11.33 / +9.42 / +1.55).
  Its children only changed quotes; none found the terminal-value hole. 2025 H1 plan level +6.16 (Q1 +5.55, Q2 +6.76;
  without best week +4.40), fill 2 % +1.99.

### Nominee checks of r1_A on 2025 (continuous chains, 2026-12-12)

One continuous 2025 chain per arm (365 days), replayed; paired vs bess (7-day block bootstrap):

| Stage-1 info | Fill | bess net | k = 0 [95 % CI] | Without best week | k = 1 [95 % CI] | Mark 0 | Unbacked aFRR MWh/day POS, NEG (r1_A / bess) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| 12:00 | 0 | 534.76 | +39.36 [+31.60, +47.62] | +37.86 | +18.81 [+11.77, +25.92] | +39.37 | 0.95 / 0.70, 1.94 / 0.68 |
| 12:00 | 2 % | 521.87 | +36.55 [+29.42, +43.78] | +35.25 | +19.60 [+13.20, +26.16] | +36.55 | 0.89 / 0.63, 1.64 / 0.66 |
| 09:00 | 0 | 534.76 | identical to 12:00 | | | | |
| 09:00 | 2 % | 521.87 | identical to 12:00 | | | | |

- Information time: planning with what is known at 09:00 (the aFRR gate) gives the same plans as 12:00 to the cent
  (the day-ahead prices are published at 13:00; nothing the planner reads changes between 09:00 and 12:00).
- Continuous chain: +39.36, consistent with the quarter-chain replays (H1 +40.89, H2 +36.86).
- Stored-energy mark at zero: unchanged (+39.37), so the gain is not inventory valuation.
- Availability penalty (k = 1): the gain halves to +18.8 (lower bound +11.8). r1_A offers aFRR the stored energy cannot
  back for 60 min more often, mostly NEG (1.94 vs 0.68 MWh/day): a battery kept charged overnight has less room to
  absorb energy. This is the main caveat; whether TSO checks would penalise it like k = 1 is a market-rule question.
- Hashes in `results/brain/research/check/r1_A/hashes.json`.

## Round 3 (registered 2026-12-12, night)

- Planner hook `"terminal"` (EUR/MWh of energy left at 24:00; solver objective only; stage 1b and stage 2, each
  switchable; bess's TerminalValue). Test on 2025-03: without it, bess and r1_A plans are identical to the previous
  planner (max difference 0.0); with 100 EUR/MWh the battery ends days with 0.69 MWh on average.
- `r3_T`: researcher with the incumbent r1_A and the terminal hook (task A_inc), cutoff 2025-06-30, periods
  2024Q2..2025Q2 (default 2024Q4, 2025Q1, 2025Q2), budget 40. Scored forward on 2025 H2 against bess and r1_A (r1_A's
  2025 H2 replay +36.86).
- `r3_C`: critic (task C) of r1_A with data to 2025-12-31, periods 2024Q2..2025Q4, budget 6; writes
  `final/CRITIQUE.md` (failure modes, EUR/day, reproducible cases). Its report is not given to r3_T. It informs the
  decision to open 2026 H1 and any later mitigation, which would then need a fresh confirmation window.
- Both sessions stopped at 18:32 when the Claude usage limit was reached (1 evaluation each: r3_T incumbent reference
  on all five periods +34.32; r3_C incumbent on 2025 +32.56). Relaunched fresh after the reset (22:55) in the same
  workspaces, budget unchanged.

Next (round 2, after the pause): validate that the gain is not specific to 2025 H1 (2025 Q3-Q4 at the ladder's
next step), A-type researchers seeded with A's policy as incumbent (cutoff 2025-06-30), several independent
researcher sessions to measure their spread, finish D.

### Critic r3_C (2026-12-12, 6 of 6 evaluations; report `runs/r3_C/workspace/final/CRITIQUE.md`)

- Reproduces the gain (+33.5 EUR/day over 2024Q2-2025Q4 at fill 2 %, every quarter positive). Of the +85.7 aFRR gain,
  POS5 brings +57.6 and POS0 +14.7, paid with -53 of DA: a one-factor bet on the overnight POS price.
- 1. Weak overnight POS prices (main risk): with POS5/POS0 quotes x1/3 on both sides the edge is -11.4 (se 2.5),
  negative in all 7 quarters; break-even at 0.45-0.60 of the observed overnight prices, the +5 bar at 0.57-0.74 in
  winter quarters. The winter POS5 premium over POS1-4 fell every year (Q4 ratio 0.84, 0.71, 0.55, 0.36 in
  2022-2025; Q1 1.11, 0.76, 0.46 in 2023-2025). Weak months already: Nov 2024 -0.4, Dec 2025 +2.2.
- 2. Evening scarcity spikes: days with DA max > 400 (1.9 %) average -114 (-2.1 EUR/day); worst 2024-11-06 -543.
- 3. Release/re-entry after a rejected POS5 (stage 2 has no terminal value and sells the stored energy): re-entry days
  -61.6 on average, about +0.8 net with the release days.
- Not confirmed: a uniform fall of all aFRR prices to 1/3 keeps the edge (+23.6, all quarters positive; the carried
  energy turns into DA arbitrage across midnight); no bias from counting carried energy at quarter boundaries (-1.1
  to 0); no chain restarts inside periods.
- Flagged: the policy holds exactly the minimum energy for overnight POS, so a POS5 activation leaves too little for
  POS0 (consistent with the k = 1 replay check above).
- Suggested mitigations (not evaluated): fall back to bess when q5 + q0 is low or on scarcity signals (D-1 max price,
  low wind/solar in winter); a terminal value instead of the fixed bump. A mitigated policy would need a fresh
  confirmation window.

### r3_T (2026-12-12, 7 of 40 evaluations): kept the incumbent

A linear terminal value does not help: +0.9 x DA mean in both stages -2.1 against the incumbent; a terminal value
instead of the bump -3.95 against bess (the solver fills the battery to 1.8-1.9 MWh and loses NEG5 and next-day NEG0).
The value of carried energy is concave: the first 1.05 MWh per MW backs the overnight POS, more only adds a morning
sale and uses up downward room. Other sizing x1.25 / x0.9 and a 7-day price level in the bump: within +-1. Final =
r1_A (search +34.32 on 2024Q2-2025Q2, fill 2 % +33.47).

## Validation 2026 H1: nominee locked (2026-12-12, before any 2026 result is seen)

- Nominee: **r1_A** only, `results/brain/research/runs/r1_A/workspace/final/decide.py`, sha256 `97c33a0824fe1ebb5d3aa0e36333508ccfa09e72ae660ea15d294ca2c9744a85`.
  Round 2 and 3 produced no candidate that beats it on development data (r2_Ainc, r3_T kept it; A2/A3 are variants).
- Run: `check_nominee.py` on 2026-01-01..06-30 (one continuous chain per arm, stage-1 information 12:00 as bess),
  replay tier sv75_0.3, path mid_bid_rid, k = 0, vs bess `fcr_share` planned by the same planner.
- Pass (registered in the ladder): mean >= +5 EUR/day, > 0 in Q1 and in Q2, > 0 without the best week, > 0 at fill 2 %.
  Reported besides: 95 % CI, k = 1, mark 0. No revision or replacement after it is seen. If it fails, the campaign
  stops and the sealed test stays closed.

### Validation result: r1_A FAILS on 2026 H1 (2026-12-12)

One continuous chain per arm, 181 days, replay vs bess (`results/brain/research/validation/r1_A_2026H1/`):

| Fill | bess net | r1_A - bess [95 % CI] | Without best week | Q1 | Q2 | k = 1 | Mark 0 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 410.19 | **-13.96 [-30.04, -1.39]** | -15.65 | -2.58 | -25.22 | -22.59 | -14.24 |
| 2 % | 405.54 | -16.57 [-33.12, -2.75] | -18.55 | -2.44 | -30.54 | -24.21 | -16.84 |

Months (fill 0): Jan +6.0, Feb +3.8, Mar -16.9, Apr -1.2, May -27.0, Jun -47.4. Every pass condition fails.

By market, EUR/day (fill 0), r1_A vs bess: Q1 aFRR capacity +28.4, DA -28.8; Q2 aFRR capacity +92.7, DA -104.4. The
overnight POS still pays more than in 2025, but in 2026 the day-ahead value of the evening energy grew faster: in Q2
bess earns 162.5 EUR/day on DA (vs 58.1 for r1_A). The fixed bump (0.5 x D-1 mean DA price + POS0 quote) prices the
carried energy at an average price, while the evening it gives up is priced at the peak; with wider evening spreads
the bump holds energy on days when selling the evening peak is worth more. The critic's failure mode 2 (evening
scarcity) was the right family, but it occurred as a broad shift in spreads, not as rare spike days; its summer
assessment ("safe unless POS5 prices halve") was wrong because it looked only at the POS price side.

Per the ladder the campaign stops here; the sealed test 2026-07-01..11-22 stays closed and unscored. 2026 H1 is now
used data.

