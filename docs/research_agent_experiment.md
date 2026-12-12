# Experiment 6: the LLM as the brain that tunes bess's tools (many architectures, several rounds)

Status: **round 1 registered (2026-12-12), not run.** The test period 2026-07-01 to 2026-11-22 stays sealed.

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

## Results

Not run.
