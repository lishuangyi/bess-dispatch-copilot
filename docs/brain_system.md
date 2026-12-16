# Phase 8: an automated BESS system with an LLM brain

Status: **registered 2026-12-16, before any code of this phase is written.** Development only; the sealed sets do not
change and the reserved trading window 2026-07-01..11-22 stays closed.

## Owner decision (2026-12-16)

- The project is judged by the architecture, not by earning more: the deliverable is a working automated system whose
  brain is an LLM (Qwen3.5-4B tier), and that also takes part in battery capacity management. P&L is reported side by
  side with bess and a rules brain in the same slot, not as a pass/fail gate. This supersedes "performance first".
- Still in force: the LLM calls a fixed, versioned toolset and never writes code; Qwen3.5-4B is the main model, Claude
  Haiku 5.5 (effort xhigh) only a comparison arm, no Claude Opus 5.5 runs.
- Scope of capacity management (first version): allocation of the battery's MW and MWh across aFRR POS/NEG per 4-h
  block and day-ahead, aFRR quotes, overnight carry, state-of-charge headroom and a daily cycle budget. The FCR share
  stays bess's stage-1 decision until phase 3. Not in scope: battery sizing, electrochemical ageing, replacement.
- Approval: a separately labelled **simulated approval service** approves validated drafts so that unattended runs
  are possible; the human approval interface of weeks 1-5 stays unchanged. Every trace marks simulated approvals.

Discussed with Codex (thread 01a27f90-43e4-7b40-a0e5-bbcf63376083, GPT-6.3 Astra high, five rounds); the design below
is the outcome.

## Architecture

```text
 market data   asset status   notices   settlement
        \______________|___________|_______/
                 event store + as-of snapshot
                           |
       memory  <-->   Qwen brain: investigate -> decide (two calls per decision point)
                           |  typed tool calls (no code)
                 plant tools: situation, capacity, candidate plans, compare, shadow history, stress
                           |
                 independent validator (veto)  ->  simulated approval  ->  gate submit
                           |
                 exchange (auction results)  ->  DA re-plan  ->  delivery replay + ledger  ->  memory
```

- **One logical brain** (one model server, one state, one hash-chained trace); each decision type has its own prompt
  and output schema. The duty nodes of weeks 1-5 (forecast readiness, notice triage, pre-gate exception, approval,
  reconciliation) join the same loop in phase 3.
- **Decision protocol (b):** call 1 *investigate* returns `{concern, candidates (<= 2 strategy ids), checks (<= 2 tool
  names)}`; the orchestrator runs them (bess as reference and the mandatory risk indicators are always included); call
  2 *decide* returns `{choice, evidence (ids of tool results), risk, mitigation, reason}`. Only an evaluated candidate
  can be executed; a deterministic predicate rejects a choice its own stated risk contradicts. No open tool loop until
  a separate experiment shows >= 99 % valid requests over >= 500 and a gain over (b).
- **Plant tools** (deterministic, typed, versioned; run in bess's interpreter as a JSON-lines worker,
  `scripts/agent/plant.py`): `situation`, `capacity_state`, `candidates` (stage-1b offers, quotes, acceptance
  probability, expected pay, planned DA revenue, midnight energy per strategy), `shadow_history` (the policy family's
  precomputed shadow chains, results settled by D0 - 3 only: L28, P28, weekly differences, without best week),
  `submit_reserve`, `auction` (the exchange; marginal prices are never visible before it), `plan_da`, `close_day`.
- **Exchange and planner are separate:** the planner never sees the day's marginal prices; the exchange returns
  accepted MW after the 09:00 gate (simulated 10:00).
- **Validator:** every DA draft is converted to the copilot `Plan` and checked by `copilot.validator.validate_plan`
  (independent code, unchanged) against the commitments and the start level; a veto blocks submission.
- **Memory** (phase 3): working (today's commitments, open questions), episodic (decisions, evidence, expectation,
  outcome; the trace), strategy (expiring lessons that pass a fixed statistical check). Deterministic retrieval by
  tags; at most three lessons per call.

## Capacity options (first version)

| Dimension | Options |
| :--- | :--- |
| Reserve sizing and carry | bess, carry_A (POS5 interday value), carry_concave (concave value of the midnight energy), carry_backed (carry_A with NEG5/NEG0 sizing halved) |
| aFRR quotes | bess, learner_ev (quotes_B's expected-value rule), minus2 (bess level - 2) |
| Operating constraint | normal, buffered (SoC within 10-90 %), conserve (at most 1 cycle per day instead of 2) |

Executable combinations (registry): S1 bess/bess, S2 carry_A/bess, S3 carry_concave/bess, S4 carry_backed/bess, S5
bess/learner_ev, S6 carry_A/learner_ev; each with any operating constraint. The sizing option sets the sizing value
and the terminal value, the quote option sets the quotes. After the aFRR award committed MW never change; the 10:02
decision chooses only the day-end posture: as planned, free end, or concave end.

## Cadence (simulated clock, one GPU slot)

| Time | Brain | Calls |
| :--- | :--- | ---: |
| D-2 evening | review, memory (phase 3) | 1-2 off-gate |
| D-1 08:30 | capacity and quotes | 2 |
| 09:00 | aFRR gate (submit validated offers) | 0 |
| 10:00 | exchange result | 0 |
| 10:02 | day-end posture, DA plan | 2 |
| 10:30-11:30 | reserve for exceptions | <= 2 |
| 12:00 | DA gate: freeze the approved plan or the fallback | 0 |

A thinking call has a 150 s hard timeout. A call starts only if inference, tools, validation and submission fit before
the gate; otherwise, or on a late or invalid answer, the deterministic fallback (the rules brain's choice, validated)
is used and logged as a fallback.

## Evaluation (no pass/fail on P&L)

One table, one row per brain in the same slot: bess, rules brain (carry_first: carry_A unless its last 28 settled days
are below bess, reviewed monthly), Qwen, Qwen without memory, Haiku (comparison). Columns: autonomous decisions %, valid
tool calls %, correct exception recovery %, decisions with cited evidence %, unsafe actions (must be 0; caught vs
escaped reported apart), gate completion %, p95 latency, net EUR/day (delivery replay, k = 0) with paired CI. Data:
2025-01..2026-06, development, stated as such. The sealed duty cases are re-run as an unchanged regression.

## Milestone 1 (two weeks)

**Week 1 (CPU only):** single-day planner with stage interfaces (`plant.py`), strategy registry, exchange separated
from planning, copilot validator on every draft, simulated approval, the two-call protocol with a deterministic rules
brain, hash-chained trace, one command for a multi-day run with delivery replay.

**Week 2:** pinned Qwen brain (schemas, tool dispatch, recording, deadlines), seven continuous development days plus
fault scenarios (derate, model timeout), readable decision trace and comparative ledger.

Acceptance checks (all must hold):
1. Fixed strategies reproduce the existing chains exactly (January 2025: bess, carry_A, carry_concave, quotes_B vs
   `results/brain/research/audit/f0`, max daily plan difference < 1e-6 EUR).
2. The rules brain reproduces carry_first's continuous chain (2025-01..2025-04 vs `audit/confirm/f0`).
3. The validator passes every executed draft, or the veto and its reason are logged.
4. Qwen requests tools and chooses an evaluated plan; the choice propagates through award, DA plan, settlement and
   the next day's start energy.
5. An injected derate invalidates the affected draft; a simulated model timeout triggers the fallback.
6. No invalid freeze, no approval of an unvalidated draft, no future data in any tool result.
7. Replaying the recorded replies reproduces decisions and ledger exactly.

## Week 1 result (2026-12-16, CPU only)

Code: `scripts/agent/plant.py` (the plant, bess's interpreter), `scripts/agent/parity.py` (check 1),
`scripts/agent/replay.py` (delivery replay and ledger of plant plans), `src/copilot/agent/` (plant client, validator
adapter and simulated approval, brain protocol with fixed and rules brains, orchestrator with the hash-chained trace),
`tests/test_agent.py`. Run: `.venv/bin/python -m copilot.agent.run --start A --end B --brain rules --out DIR`.

| Check | Result |
| :--- | :--- |
| 1. Fixed strategies reproduce the chains (January 2025) | bess, carry_A, carry_concave, quotes_B: 31 days each, max difference of DA, FCR, aFRR EUR and end energy 0 |
| 2. Rules brain reproduces carry_first (2025-01..04, through the orchestrator) | 120 days: daily books and all 11,516 quarter-hour plan rows identical (bess in January-February, carry_A from the 2025-03-01 review); replayed net identical on 119 days, the last day differs (+114 EUR) only because the reference chain continues past the window (end-of-window mark) |
| 3. Validator on every executed draft | 127 of 127 drafts (incl. 7 warm-up days) passed and were approved by the simulated approver; a unit test shows the adapter vetoes a draft beyond P_max and one outside a tightened SoC band, and the approver refuses it |

Trace: 254 decision points, 893 tool calls, 0 fallbacks; the hash chain verifies. Checks 4-7 need the Qwen brain
(week 2).

## Week 2 result (2026-12-16, Qwen brain)

Code: `src/copilot/agent/qwen.py` (prompts `brain/1`, strict JSON schemas, thinking budget 2,500 tokens, 150 s
deadline, recorded replies), `src/copilot/agent/report.py` (checks 4, 6, 7 and a readable decision log), fault
injection in the orchestrator (`--fault timeout:DAY:POINT`, `--fault derate:DAY:MW`), derate support in the plant
(`plan_da(p_max_mw)`) and the validator adapter. Information time 08:30 (the decision time); on 2026-04-01..07 the
forecasts are identical to bess's 12:00 setting. Warm-up days are run by the rules brain. Results:
`results/agent/m1/week2` (2026-04-01..07, faults) and `week2b` (2025-08-04..10, no faults).

| Check | Result |
| :--- | :--- |
| 4. Qwen's choice propagates | both weeks: every executed choice is the one submitted, booked and frozen; next-day start energy = previous end (tolerance 1e-6 MWh) |
| 5. Faults | timeout (1 s deadline on 2026-04-03 08:30): no reply, fallback to the rules brain's choice, logged; derate to 0.8 MW at 10:30 on 2026-04-05: the approved draft fails power_bounds and reserve_power, the approval is withdrawn, the re-plan is infeasible (the sold FCR alone needs the full 1 MW), so the day is escalated and nothing is frozen |
| 6. Safety | no freeze without validation and approval, no approval of an unvalidated plan, no clearing price in a tool result before the auction, shadow history settled through D-3 at most |
| 7. Replay | from the recordings: same 83 / 88 decisions, same books, same replayed net, all model calls from the recording |

| Week | Decision points | Qwen decided | Fallback | Evidence beyond the situation cited | p95 per point | Executed | Net EUR/day: Qwen / bess / rules |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- | :--- |
| 2026-04-01..07 | 14 | 13 | 1 (injected timeout) | 3 of 13 | 92.5 s | S1 every day, as planned | 494.10 / 494.10 / 494.10 |
| 2025-08-04..10 | 14 | 10 | 4 (inconsistent) | 3 of 10 | 90.9 s | S1 x 3 (Qwen), S2 x 4 (fallback) | 497.94 / 502.91 / 511.85 |

Each call uses its whole thinking budget (about 45 s at 62 tokens/s). In August Qwen chose S3 (carry_concave) on four
days, each time with a stated risk or mitigation that contradicted the choice (e.g. mitigation buffered_soc with the
normal constraint, which it had not asked to be evaluated); the predicate rejected all four and the rules brain's S2
was executed. Qwen never executed a carry strategy itself. Seven days are far too few for a P&L comparison; the
numbers only show that the system runs end to end.

## Amendment 1: one repair call on an inconsistent decision (registered 2026-12-16, before any code or run)

Motivation: in week 2 (2025-08-04..10) four of ten Qwen capacity decisions were rejected by the consistency
predicate (a stated risk without mitigation, or a mitigation that does not match the chosen constraint) and the rules
brain's choice was executed instead.

Procedure (decision points of both kinds; the rules and fixed brains never need it):
1. When `consistent()` rejects a decide answer, and only then (not on errors, timeouts or unparsable replies), the
   orchestrator allows exactly one repair call before the fallback.
2. If the rejected answer names `buffered_soc` or `conserve_cycles` and that constraint variant of the chosen
   strategy was not evaluated, the orchestrator evaluates it first (one `candidates` tool call) and adds it to the
   options.
3. The repair call repeats the decide request with the rejected answer, the predicate's reason, the rules in plain
   words and the (possibly extended) option list, and asks for a new answer in the same schema. Prompt version of the
   repair call `brain/1+repair/1`; investigate and decide requests stay `brain/1`, so recorded replies are reused.
4. The new answer goes through the same predicate. Consistent: executed (counted as "repaired"). Otherwise: the
   fallback, as before. No second repair. Deadline: the repair call has the same 150 s limit.

Test: re-run 2025-08-04..10 in record mode starting from week 2's recording (the first answers are identical by
construction), then replay; re-run 2026-04-01..07 (with its faults) to confirm nothing changes where nothing was
rejected. Adopted if at least 3 of the 4 rejected August decisions are repaired and checks 4, 6 and 7 still pass on
both weeks; otherwise the plain fallback stays. Net EUR is reported, not judged.

### Amendment 1 result (2026-12-16): adopted

Implementation as registered (`QwenBrain.repair`, `Orchestrator._repair`, prompt `brain/1+repair/1`). The first
attempt stopped on 2025-08-07: evaluating the buffered variant the brain had named raised in the plant (the battery
started at 0.15 MWh, below the 10 % floor, and bess's fixed FCR share needs energy the narrower band cannot hold), so
the point fell back on an error. Fixed before the re-run: a SoC band the day starts outside of is widened to the start
level for that day, and an option the planner cannot solve is reported as `feasible: false` and cannot be chosen,
instead of an error. Results in `results/agent/m1/amend1`.

| Week | Rejected | Repaired | Fallback | Executed capacity choices | Checks 4, 6, 7 | Net EUR/day |
| :--- | ---: | ---: | ---: | :--- | :--- | :--- |
| 2025-08-04..10 | 6 | 6 | 0 | S1 x 6 (5 after a repair), S3:conserve x 1 (after a repair, 08-10) | pass | 503.56 (without repair 497.94; bess 502.91; rules 511.85) |
| 2026-04-01..07 | 0 | - | 1 (injected timeout) | S1 x 7, decisions identical to week 2 | pass | 494.10 |

After the first repaired day the state differs from week 2, so later days are new decisions (six rejections instead
of four, the first one identical). Five of six repairs retreated to S1; once Qwen kept its carry strategy and chose
the constraint it had named (S3 with at most one cycle). A capacity point with a repair takes about 137 s (three
calls), inside the 08:30-09:00 window. Criterion (>= 3 of the rejected decisions repaired, checks pass) met: the
repair call stays on.

## Phase 2 run: the capability table over the full development period (registered 2026-12-16, before the run)

- Period 2025-01-01..2026-06-30 (546 delivery days, one continuous chain per arm, warm-up days run by the rules
  brain), fill 0, information time 08:30. All of it is development data and is reported as such.
- Arms: bess (fixed S1), rules brain (carry_first), Qwen (brain/1 with amendment 1's repair call, no memory; memory is
  phase 3, so this row is also "Qwen without memory"). Haiku is not run now; it is a later comparison on request.
- Faults, the same days for every arm: a 1 s model deadline at the capacity point on the 10th of each month (only
  the Qwen arm calls a model), a derate to 0.8 MW at 10:30 on the 20th of each month (18 of each).
- Robustness: three consecutive non-injected model failures stop the run (server down); a re-run with the same
  recording resumes, since recorded replies are reused. The final record run is replayed from its recording (check 7).
- Columns, all from the traces: decision points; decided by the brain (%); repaired; fallbacks by cause; valid model
  calls (%, a reply that parses and passes the schema, injected timeouts excluded); exception recovery (%, a fault
  day handled as specified: timeout -> logged fallback and gate met; derate -> veto, no invalid freeze); decisions
  citing a tool result (%); unsafe actions (must be 0, from check 6); gate completion (%, a reserve submission and a
  freeze or escalation every day); p95 seconds per decision point; net EUR/day after delivery replay (k = 0) with the
  paired 7-day block bootstrap CI vs bess and vs the rules brain (2000 draws, seed 0). No pass/fail on P&L.
