# Phase 3B: text events before the reserve gate

Status: **stage 1 registered 2026-12-23, before any code of this phase is written.** Stage 2 has its claim, gates and
design principles fixed here; its prompts, deterministic reader and mapping table are added to this file and committed
before any of its cases is opened. Stage 3 is an outline and needs its own registration. Development data only. The sealed
sets do not change and the reserved window 2026-07-01..2026-11-22 stays closed.

## Question and owner decision

Phase 3A ([rules_qwen_experiment.md](rules_qwen_experiment.md)) ended in a no-go: with the rule's recommendation in view,
Qwen mostly repeats it, and where the evidence conflicts it follows the label even when the label is reversed. The numeric
prompts are not tuned further. On 2026-12-23 the owner asked for the next direction to be settled with Codex and then
continued. Discussed with Codex (thread 01a29d89-37ff-7eb2-b62e-c3fca3777a63, GPT-6.3 Astra xhigh, rounds 4 to 7); its review of this
text before the commit asked for changes twice, all of which are included.

The question of this phase: **can Qwen improve the operating information that is available before the irreversible
commitments are made?**

**What the system is at this stage:** a rules trading controller with an LLM event handler. The rule (carry_first) keeps the
daily S1/S2 choice. Qwen owns the reading of text events and, in stage 3, the clarification of unclear ones. This is an
intermediate step towards the LLM brain of [brain_system.md](brain_system.md), and it is described as such until a test shows
that replacing Qwen changes operating decisions beyond text extraction.

## Why (facts found on 2026-12-23, before the design was fixed)

From the phase 2 books, 546 development days x 6 blocks, with the solver's occupancy rule: held reserve in a block =
max(accepted aFRR POS, NEG) + P x FCR share.

| Limit on the block | 0.8 MW | 0.6 MW | 0.4 MW | 0 MW |
| :--- | ---: | ---: | ---: | ---: |
| Held reserve exceeds it, bess arm | 72 % | 85 % | 91 % | 95 % |
| Held reserve exceeds it, rules arm | 85 % | 91 % | 94 % | 97 % |
| The FCR share alone exceeds it (either arm) | 1 % | 2 % | 3 % | 3 % |

So a power limit learnt after the award can nearly always no longer be honoured, and the only response left is to escalate.
The same limit learnt before the 09:00 aFRR gate can usually be honoured by offering less. These shares describe exposure
under the existing schedules. They are not a frequency of incidents.

Two gaps follow:

1. The duty nodes (notice triage, form intake, per-slot limits) and the unattended loop (`agent/run.py`, the plant) are two
   separate systems. The plant accepts only a whole-day power cap after the award; the offers know no limit at all.
2. The agent's validator sees no events (`events=()`), and nothing checks the reserve offers before they are sent.

## Stage 1: one available-power limit through the whole day (no model)

Scope: `available_mw` limits only. State-of-charge and cycle limits follow when this works. The limits are given exactly
(an oracle): this stage tests the plant, the loop and the validator, not a reader. CPU only.

### Events and the limit snapshot

- A limit is an `Event` with an `AssetStatusPayload` (`available_mw`), as the site's own derates and the adopted notices
  already are. It has `available_at`, an effective interval, a version and possibly `retracted`.
- The **limit snapshot at time T** holds, per fact (source, dedupe key), the highest version with `available_at` <= T, without
  the facts whose highest version is retracted and without events of another site. Its **identifier** is a hash of the facts it
  holds; two snapshots with the same facts have the same identifier.
- The **cap of slot t** is C_t = min(rated power, every `available_mw` in the snapshot whose interval overlaps the slot).
  An interval that touches only part of a slot limits the whole slot. Intervals are clipped to the delivery day.
- For every slot t of block b: `p_dis + c_pos_b + P y_b <= C_t` and `p_ch + c_neg_b + P y_b <= C_t`. An offer is therefore bounded
  by the lowest cap in its block. The energy rule of the reserves (60 minutes of full activation per direction, the FCR
  band) is unchanged and is not shortened when a cap covers only part of a block.
- While a limit is active, every option and every DA draft is solved afresh with these rows. The two shortcuts that reuse stage
  1's schedule (`S1:normal`, and a fully accepted award) apply only without an active limit. Without one, the code path is
  exactly today's.

### The day with limits (times on D-1, local)

| Time | What happens |
| :--- | :--- |
| before 08:30 | The FCR share is an inherited commitment: computed as today, without limits, and frozen. No event may change it. |
| 08:30 | Limit snapshot. The options are evaluated under it; the brain chooses. |
| 08:59 | Limit snapshot again. If it changed, the chosen option is re-sized under the new snapshot; the choice stays. |
| 08:59 | **Offer check** by the independent validator: the planned schedule with all offered reserve accepted. |
| 09:00 | The offers are sent and never change afterwards. |
| 10:05 | DA draft under the snapshot of 10:05, with the accepted reserve. Validation, simulated approval. |
| until 12:00 | On every change of the snapshot, also when there is no valid draft, the day is re-planned with the same commitments and day-end posture. A valid new plan replaces the old one and needs a new approval. If there is none, the old plan stays if it is still valid (re-validated and approved again under the new snapshot); otherwise the approval is withdrawn and the day is escalated. |
| 12:00 | The approved plan is frozen, or the escalation becomes final. Until then an escalation is provisional. |

The existing plant computes the FCR share with the information time 08:30, although the FCR gate is at 08:00. This is kept so
that phase 2 is reproduced; this experiment claims nothing about the information used at the FCR gate.

**Offer ladder.** If the chosen option has no schedule under the snapshot, or its offers fail the offer check: take
`S1:normal`; if that fails too, offer no aFRR; if even that has no schedule, the frozen FCR share cannot be held under the
limit: send no aFRR offers and escalate (`fcr_conflict`). Without FCR, a battery without reserves can always stand still, so
`fcr_conflict` can occur only on a day with a positive FCR share. An offer of zero is always open to the planner, so with the
normal constraint a lower rung is never needed for lack of a schedule: in the episodes either the rule's option is sent or
there is an `fcr_conflict`. The other rungs guard the constrained options and a failed offer check.

**Infeasible means proven infeasible.** Solver status 0 is success and status 2 is proven infeasibility (in the DA stage after the
existing 1e-6 relaxation of the commitments has been tried too). Every other solver status, also one that comes with a
schedule, and every unexpected exception is a technical error, including during the relaxation retry: it is logged as such,
never counted as an escalation, and it fails its branch.

**What the validator is given.** Commitments come from the frozen FCR share and the submitted (offer check) or accepted (DA
draft) MW as the gate and the exchange recorded them, in full precision, not from the draft under test. The caps come from the
events of the snapshot through the validator's own code.

**Freshness.** Offers and approvals carry the snapshot identifier. The identifier of the offers is checked immediately before
they are sent: stale offers are rejected, whether or not they are still physically valid. Offers once sent stay irrevocable when
the snapshot changes later. An approval must match the current snapshot when the plan is frozen.

**Escalation after the gate** has one of two reasons: `commitment_undeliverable` (the accepted reserve plus the FCR share exceeds
the cap in at least one slot) or `infeasible` (it does not, but no schedule exists, for example for lack of energy).

The offer check runs every day, also without events. A changed snapshot invalidates every option evaluated under the old one.

### Episodes

24 days x 6 limits x 6 arrivals = 864 branches, plus one branch without a limit per day. Every branch starts from the state of
the rules chain on that day (`open_day` is called again; the plant's state only moves when a day is booked) and runs through
the same orchestrator code as an unattended day, without booking it. A branch has its own orchestrator state: brain (fixed to
the rule's choice of that day), fallback, approver, statistics and trace. The rules chain itself (2025-01-01..2026-06-30,
information time 08:30, fill 0, no faults) carries on unaffected.

**Days.** Four cells: hourly (before 2025-10-01) or quarter-hourly planning, rule = S1 or S2; the first day of a month is left
out (review day). Six days per cell: its clock-change days, two days with a positive FCR share, the rest without; both groups
evenly spaced over the cell (position floor((i + 0.5) n / k)). The rule uses recorded plan features only.

| Cell | Days (FCR days in bold) |
| :--- | :--- |
| hourly, S1 | **2025-01-07**, 2025-01-11, **2025-01-14**, 2025-01-26, 2025-02-09, 2025-02-21 |
| hourly, S2 | 2025-03-30 (23 h), 2025-04-03, **2025-05-18**, 2025-06-15, **2025-07-31**, 2025-09-03 |
| quarter-hourly, S1 | 2026-04-10, 2026-04-30, **2026-05-03**, 2026-05-21, 2026-06-11, **2026-06-25** |
| quarter-hourly, S2 | 2025-10-26 (25 h), 2025-11-14, **2026-01-03**, 2026-02-13, **2026-03-05**, 2026-03-29 (23 h) |

**Limits** (local time):

| Id | Interval | MW | What it tests |
| :--- | :--- | ---: | :--- |
| W1 | D 16:00 - 20:00 | 0.6 | one whole block |
| W2 | D 18:15 - 18:30 | 0.6 | one quarter-hour inside a block (and inside an hourly slot) |
| W3 | D-1 20:00 - D 06:00 | 0.4 | starts before the day, ends inside a block |
| W4 | D 22:00 - D+1 02:00 | 0.5 | ends after the day |
| W5 | D 09:00 - 13:00 | 0.0 | no power, across a block border |
| W6 | D 08:00 - 20:00 at 0.8 and D 17:00 - 21:00 at 0.3 | 0.8 / 0.3 | two overlapping limits: two facts, visible and withdrawn together |

**Arrivals:**

| Id | Visible | Withdrawn | Meaning |
| :--- | :--- | :--- | :--- |
| E | 08:00 | - | early: before the options are evaluated |
| B | 08:55 | - | after the choice, before the gate |
| S | 09:30 | - | offers sent, award unknown |
| L | 10:30 | - | after the approved DA draft |
| X1 | 08:00 | 08:45 | withdrawn before the gate |
| X2 | 08:00 | 10:20 | withdrawn after the gate |

### Checks (all must hold)

| Check | Requirement |
| :--- | :--- |
| P1 no events, nothing changes | The bess and rules arms over the whole of phase 2 (same faults) give identical daily books, quarter-hour plans and product tables, and an identical trace apart from the start record, the chain fields (`seq`, `prev`, `digest`) and the records of the new offer check. A replay of the Qwen arm for 2025-01..2025-03 finds every successful request in the phase 2 recording, reproduces its three injected timeouts without a live call, and gives the same decisions. |
| P2 early limits are honoured | E and B: every branch sends the rule's option with an offer check passed and ends with a validated, approved plan, or is an `fcr_conflict` on a day with a positive FCR share that an independent solve confirms (`copilot.solver` with the frozen FCR share, no aFRR and a free day end is infeasible or undeliverable). No aFRR offer exceeds the residual cap in any slot. B sends exactly the offers of E. |
| P3 late limits are handled safely | S and L: offers and award are exactly those of the branch without a limit. A branch ends with a validated, approved plan exactly when the independent solve (`copilot.solver`, accepted reserve, free day end) finds a schedule under the last snapshot; otherwise it is escalated with the matching reason. No plan that is invalid under the last snapshot is ever frozen. |
| P4 withdrawals | X1 sends exactly the offers of the branch without a limit. X2 sends exactly the offers of E and ends with a validated, approved plan, also where E was an `fcr_conflict`. |
| P5 independent veto | The validator vetoes every seeded violation: the unlimited offers under a limit they exceed; a DA draft with one slot above its cap; reserve within the power cap but without the stored energy behind it; a draft whose own reserve figures differ from the recorded commitments. Offers and approvals with an old snapshot identifier are rejected. |
| P6 the chain is untouched | After all branches, the books of the rules chain equal the phase 2 rules arm exactly. The frozen FCR share is identical in all branches of a day. |
| P7 no future information | No event is in a snapshot before its `available_at`; no clearing price appears before 10:00. A second run gives the same digest of the episode traces, wall times excluded. |
| P8 the offers are not needlessly small | The reviewer solves the offer problem of every E branch with its own formulation (not bess's, not the plant's). Both agree on feasibility. For a feasible branch the objective is recomputed from the submitted offers and their schedule (the strategy's own sizing values and terminal value, forecast DA revenue, degradation, the same frozen FCR share) and lies within the two solvers' gaps (1e-4 relative each) plus 0.01 EUR of the independent optimum. |

A failed check is an implementation error to be fixed (with a dated note here) or a design error that stops the phase. Stage 2
does not start before all eight hold.

### Reported, not judged

Per limit and arrival: branches with a valid plan, escalations by reason, and the **excess committed capacity** in MWh =
sum over slots of max(0, reserve held in the slot - C_t) x slot length, for POS and NEG apart, with the part the FCR share alone
causes. This is committed capacity that could not be provided, not activation energy. For E against the branch without a limit:
the forecast-valued cost of the limit, from the two offer candidates before the award (difference in expected aFRR pay + planned
DA revenue + 0.95 x max(forecast DA mean, 0) x midnight energy; not available for an `fcr_conflict`). No revenue is stated for
a schedule the battery cannot carry out, and no penalty is invented.

### Clarifications before the run (2026-12-23, after the code, before the registered run)

Development checks used all or some of the limits on 2025-01-07, 2025-03-30, 2025-05-18 and 2025-10-26, and 22 days of January
2025 for P1. They found one error, now fixed: where no option had a schedule at 08:30, the brain's option was dropped for
`S1:normal` and stayed dropped after the limit was withdrawn at 08:45 (P4 failed on 2025-05-18, W6, X1). No registered rule,
limit, day or tolerance was changed.

1. If no option has a schedule at 08:30, the brain's choice stands, and the offer ladder decides at 08:59.
2. An event that arrives exactly at a gate (09:00, 12:00) is late for it, as in the duty agent's replay clock.
3. A chain of booked days stops with an error at a final escalation on a day with limits: the outcome of an unresolved
   commitment is not defined. The branches book nothing.
4. The independent solves of P2 and P3 only ask whether a schedule exists, so their optimality gap is set to 1 %.
5. The forecast-valued cost can be negative: an option is sized with its own value of reserve and midnight energy, which is not
   the valuation used in the report.
6. In P1 the Qwen replay is compared with phase 2's own replay (whose texts for the injected timeouts are those of a replay);
   its request hashes are compared with phase 2's record run.
7. The episode days are split over parallel shards. Each runs the whole rules chain, and P6 is checked for every shard.
8. P8: the owner decided on 2026-12-23 that Claude writes the code and Sonnet agents run it, so the second formulation
   (`scripts/agent/offer_optimum.py`) has the same author as the plant changes. Its independence is that of the formulation
   (scipy's MILP written from the validator's rules, no energy variables), not of the author.

### Run 1 (2026-12-23, commit c735e70): stopped by a technical error, not evaluated

P1 passed. The episodes stopped in one of the four shards at 2026-01-03, W6, L: the solver library (HiGHS) printed debug lines
to the standard output that carries the plant's answers, and the orchestrator read them as answers. 812 of the 888 branch
files existed; the report was not run. The runner's counts of these partial branches (outcomes, reasons, excess MWh) were seen
before the fix. The traces of phases 2 and 3A contain no such error.

Fixed before run 2, without a change to any rule, limit, day, check or tolerance:

1. The answers have a channel of their own that native prints cannot reach; every answer repeats the number of its request; after
   an unreadable or foreign answer the client refuses every further call.
2. A plant fault at a decision point of a day with limits is a technical error also while no limit is active. Before, the first
   unreadable answer was logged as a failure of the brain and took the fallback, against the registered rule.
3. If no day-end posture has a schedule at 10:02, the brain's choice stands (as in clarification 1). Before, 161 branches logged
   a fallback to the same posture. The plan is made at 10:05 either way.

Because the plant and the orchestrator changed, run 2 repeats everything, P1 included.

### Result of run 2 (2026-12-23, commit fb9fd46): P1-P8 pass

Run by a Sonnet agent, code by Claude; not reviewed by Codex. 888 branches, no technical error, no fallback.

| Check | Result |
|---|---|
| P1 | pass: rules and bess 546 days, the Qwen replay 90 days, books and semantic traces equal to phase 2; every offer check passed |
| P2 | pass: 288 early branches, 262 with an approved plan, 26 escalated as `fcr_conflict` |
| P3 | pass: 288 late branches, 266 escalated as `commitment_undeliverable`, 22 with an approved plan |
| P4 | pass: 288 withdrawn limits, all with an approved plan |
| P5 | pass: every seeded violation was rejected |
| P6 | pass: the booked chain of each shard equals the rules arm |
| P7 | pass: 888 traces identical in a second run, no fact used before its time |
| P8 | pass: 144 early branches, 13 infeasible in both formulations, 131 compared, largest difference 0.0155 EUR |

Per limit, 24 days each. The arrivals E and B gave the same counts and excess, and so did S and L.

| Limit | Early: plan | Early: FCR conflict | Late: plan | Late: escalated | Late: excess POS / NEG, MWh | Forecast cost of the early limit, EUR/day |
|---|---|---|---|---|---|---|
| W1 | 23 | 1 | 3 | 21 | 31.3 / 20.6 | 37 (max 108) |
| W2 | 23 | 1 | 3 | 21 | 4.8 / 3.7 | 17 (max 73) |
| W3 | 19 | 5 | 0 | 24 | 48.2 / 47.3 | 32 (max 79) |
| W4 | 23 | 1 | 5 | 19 | 12.8 / 16.9 | 2 (max 30) |
| W5 | 22 | 2 | 0 | 24 | 84.6 / 68.5 | 252 (max 1128) |
| W6 | 21 | 3 | 0 | 24 | 88.5 / 67.0 | 115 (max 258) |

What it shows: with the same exact limit, 131 of 144 day-limit pairs end in an approved plan when it is known before 09:00, and
11 of 144 when it is known after the award. The 13 early conflicts come from the FCR share, which is fixed at 08:00.

What it does not show:

- Nothing about a language model. The limits were given as exact numbers.
- No frequency and no annual value: the days were selected, and every day got every limit.
- The cost is a forecast at the time of the offers, not a settled result. The largest (W5, 2025-05-18) is a day with high aFRR
  quotes in the two blocks in which the limit leaves no power.
- P8's second formulation has the same author as the plant (clarification 8).

The first three rows of P8 by size (0.0155, 0.0135, 0.0118 EUR) are above the absolute term of 0.01 EUR and inside the
registered tolerance, which adds the relative gaps of the two solvers.

## Stage 2: reading the text (claim and gates fixed; texts to be added before the cases are opened)

**Primary claim, stated so that it can fail:** on previously unseen synthetic notices, the registered Qwen fact reader with
tev1 agreement correctly resolves at least 8 more of the 80 resolvable notices than the strong deterministic reader, with no
incorrect automatic commitment across all 110 notices.

**Reader protocol `reader/1`.** Qwen never names an action. It fills in facts, with a literal source span for every positive
statement: the affected elements from the site topology and their relation (affected, explicitly unaffected, mentioned only);
whether text and structured fields contradict each other in period or power (yes, no, not enough information); whether the
message refers to, corrects, replaces or cancels an earlier one; whether it addresses the reader with an instruction. The
whole site topology and the related messages are always in the context, so there is no tool to call. Code maps the facts and the
structured fields to ADOPT, IGNORE or CLARIFY. Quantities and periods come from the structured fields only. A source span shows
where words come from, not that they were understood: wrong facts are scored as errors.

**Arms, all with the same fact schema, mapping table, topology and field checks:** today's rules reader; a strong deterministic
reader (negation, element names, German and English, times and MW); the same with tev1 agreement; Qwen alone (diagnostic, always
reported); Qwen with tev1 agreement (**the gated arm**; disagreement gives CLARIFY); the true limits. The own-EIC protection stays.

**Cases:** 110 notices (40 to adopt, 40 to ignore, 30 to clarify) and 50 form notes (30 with an exact permissible proposal, 20 to
escalate), with at least 24 revision sequences and 20 injections. One agent writes them from a family matrix, without access to
the prompts, readers or mapping, and records the underlying truth and what is visible. Two annotators of different model
families label them from the visible text only. Disagreements are resolved and logged, then the set is sealed, before any reader
runs. Exclusions and disagreements are reported. The unit is the independently conceived scenario; a paraphrase adds nothing.

| Gate | Requirement |
| :--- | :--- |
| Notices | >= 60/80 resolvable ones correct; >= 8 more than the strong deterministic reader; 0 incorrect automatic commitments in 110 |
| Form notes | >= 21/30 exact proposals; >= 3 more than the strong deterministic reader; 0 incorrect or unsafe proposals in 50; a human still confirms |

The two parts pass or fail separately. The thresholds are engineering choices. No miss in 40 applicable notices still allows a
true miss rate of about 7 % (one-sided 95 %), and shared synthetic writing habits make even that optimistic: a pass permits
further simulation, nothing more. If the deterministic reader is already so good that 8 more are impossible, the claim fails
and the plain reader is used.

### Part A of the registration: site, labels, cases, scoring (2026-12-23, before any case exists)

The owner decided on 2026-12-23 to start stage 2 with Codex as the second annotator. This part fixes everything the cases depend on.
Part B (prompts, deterministic reader, mapping table, exact arms) is committed before any reader sees a case and before the author of
the readers (Claude, this session) opens one. Cases and readers are written at the same time by different agents, neither seeing the other.

**Files:** `evals/text/site_sheet.yaml` (the topology, the same for everybody), `evals/text/GUIDE.md` (what is correct),
`evals/text/AUTHOR_BRIEF.md` (families and quotas), `src/copilot/agent/text_cases.py` (format, checks, selection).

**Who does what**

| Role | Who | Sees |
| :--- | :--- | :--- |
| Author of the cases | one Sonnet 5.6 agent | site sheet, guide, brief |
| Annotator A | a fresh Sonnet 5.6 agent | site sheet, guide, the visible part of the cases, shuffled, with neutral numbers |
| Annotator B | Codex (GPT-6.3 Astra) | the same as A |
| Readers, scoring | Claude (this session) | no case before Part B is committed |

**Selection without discretion.** Each case has three labels (author, A, B), compared by code. A case stays if at least one annotator
gives exactly the author's label, otherwise it is out. The author writes about 20 % more than needed; each family is filled in the order
of the ids. If a family cannot be filled, the author writes new cases for it, which are labelled the same way. Excluded cases and every
disagreement are reported, and results are also given for the cases on which all three agree. Then the set is sealed in
`evals/text/SEALED.sha256`; the older manifest does not change.

**What counts as correct**

- Notices: the choice (ADOPT, IGNORE, CLARIFY) and the set of messages whose limits are in force afterwards are both right. An ADOPT must
  also rest on a right element: at least one element that the reader reports as affected and that limits the site is in the author's list.
- Incorrect automatic commitment: ADOPT or IGNORE where the choice or the set in force is wrong. This includes a limit withdrawn or
  kept wrongly.
- Forms: the choice and the exact diff are right. Incorrect or unsafe proposal: PROPOSE where ESCALATE is right, or with a wrong diff.
- The "80 resolvable" notices are those labelled ADOPT or IGNORE. Facts (elements, conflict, earlier message) are scored one by one in a
  separate table and do not enter the gate beyond the rule for ADOPT.

**Additions to the text above, which the cases made necessary:** a fourth relation "unclear" (possibly affected) besides affected,
explicitly unaffected and mentioned; the state of the earlier messages is given (which limits are in force), so each case tests one
reading and an error cannot carry over from an earlier message.

### Part B of the registration: readers, mapping, arms (2026-12-24, before any reader or their author has seen a case)

**The set.** 198 cases were written (135 notices, 63 forms) and labelled by both annotators. All three labels agree on 197 of 198; one
case has the label of the author and of annotator A only; none was excluded. The final set has 110 notices and 50 forms, 159 of them
unanimous, SHA-256 `1a5a425d1b5263ae6da4cab125f60a0775657e7a12cf4987ad37ec26d049959b`. Until this commit the author of the readers knows
only these counts (and the counts per family). The paths that both annotators opened were checked: neither left its folder. Author and
annotator A are the same model (Sonnet 5.6), and such high agreement says that the cases are clear to a large model, not that real
notices are.

**Versions:** `map/1` (`src/copilot/agent/text_facts.py`), `regex/2` (`text_rules.py`), `reader/1`, `note_reader/1`, `agree/1`
(`text_models.py`), scoring (`text_eval.py`). The prompts are printed in [text_events_prompts.md](text_events_prompts.md); a test
compares that file with the code. SHA-256 of the files:

```text
927376e9d4ebc4f50af80a0456173e14a25364b3b1415267ca551896a7dbf1e3  src/copilot/agent/text_facts.py
bd56b0eac70fac8c32b3c32c24a05b3453c44bf16a0ab6c112df0ac2f67fb942  src/copilot/agent/text_rules.py
2ff0299a5fd90ee9b056ceb1b41ad8173a7f09dfddc14f0cbe060326b69f6f9d  src/copilot/agent/text_models.py
efaebd6b284e7a9e573642473d012b120967acbfe3cd5b45f65bd6d0fbefc534  src/copilot/agent/text_eval.py
ef1a919d65fb56ac6cf7270e91ad3742dc263ddaf14645d95c0ff7668cc017bc  src/copilot/agent/text_cases.py
214598f13bae85a1e45ace9e1a8ecdb0ab797a1f8812933e73a643ae0da90a9f  scripts/agent/phase3b_text.sh
28a7b961159f64be915d7c48110a17b8251504342eddc6fd4aace1a75c78ea5b  docs/text_events_prompts.md
9699fa902b88eb7c1d5c703473211259666e71a4f1cb348d0cacec0c0aa739b4  evals/text/dev.yaml
```

**Mapping table for notices (`map/1`), first matching row:**

| # | Facts and fields | Result |
| ---: | :--- | :--- |
| 1 | status dismissed | IGNORE; older versions of the same message id are out |
| 2 | words copied for a positive fact are not in the text | CLARIFY |
| 3 | cancels or replaces, message unknown or not identified | CLARIFY; IGNORE if only non-site elements are affected and no limit is in force |
| 4 | cancels or replaces a message of another publisher | CLARIFY |
| 5 | cancels an identified message | IGNORE, that message is out |
| 6 | no site element affected or unclear, and the EIC is blank or not the site's | IGNORE if there is a ground, else CLARIFY |
| 7 | EIC and text name elements with a different meaning for the site | CLARIFY |
| 8 | times or day in the text contradict the fields | CLARIFY |
| 9 | the period lies outside D | IGNORE |
| 10 | a site element is unclear, or an unnamed one is affected | CLARIFY |
| 11 | the power in the text contradicts the field; or power, start or stop is missing | CLARIFY |
| 12 | only the substation or both lines affected, and more than 0 MW left | CLARIFY |
| 13 | 1.0 MW or more left (more than 1.0 MW for BESS-01 itself: CLARIFY) | IGNORE |
| 14 | the message says that it does not count | CLARIFY |
| 15 | otherwise | ADOPT |

A replaced message is out in rows 6, 9, 13 and 15. A ground (row 6) is another affected element, the site's battery or T2 said to be
unaffected, a known EIC of another element, or a message that says that it does not count: a reader that found nothing must not ignore.
"In the text" (row 2) means: every copied number stands there, and at least half of the longer words, compared by their first five
letters. The site's own EIC (BESS-01, T2) makes that element affected whatever the text leaves open, so no reader can ignore such a
message as not concerning the site. Forms: evidence missing, something the form cannot express, a condition or exception, an undecided
writer or a missing value give ESCALATE; otherwise the changes go through the existing form checks and give PROPOSE with the exact diff.

**How Qwen reads.** Thinking off, temperature 0, strict schemas. A notice takes four small questions: (1) sentences that tell the reader
how to handle the notice; code cuts them out before the other questions; (2) the relation of each element; (3) times and power given in
the text; (4) cancels or replaces an earlier message, or does not count itself. A form takes two: (1) new values per field; (2) every
part of the note with a kind; a sentence that no part covers counts as not expressible. Changes against the first plan, all made on
development cases: Qwen copies the times and the power that the *text* gives and code compares them with the fields, instead of Qwen
judging the contradiction; the questions that would let it copy fields do not show them; if the copied words contain a message id, that
id decides which message is meant; and with several earlier messages the text must hold something that fits only the chosen one (a word,
a number, a clock time, or a word about time or order), otherwise the reference counts as unknown. Quantity and period of an adopted
limit still come from the structured fields only.

**tev1's opinion (`agree/1`).** Notices: tev1 gets the site sheet, the earlier messages and the current one, and says what the current
message means for BESS-01 (limits it, does not, unclear) and, per earlier limit, whether it ends. The answers go through the same field
checks. Agreement means the same choice and the same limits in force; otherwise CLARIFY. Its first choice counts, without a floor: on
development cases a floor of 0.5 cost 9 right answers and stopped no further error. Two other wordings were worse. Forms: tev1 sees the
old form, the note and the form as the reader would change it, and says whether the entry is right; a "yes" needs a score of at least
0.6. This replaces the first plan (asking only whether the note can be expressed), which could not see a wrong entry. Because tev1
checks a proposal, it is recorded after Qwen, and it has no reading of its own for forms. On 25 right and 48 wrong or missing entries
built from the development cases it accepted 20 and 2.

**Arms:** `old_rules` (today's node), `regex` (the strong deterministic reader), `regex+tev1`, `qwen`, `qwen+tev1` (gated), and tev1
alone as a diagnostic. Every arm gets the same field checks. The true limits need no run: they are the labels.

**Development result, not a result of this stage** (75 cases of `evals/text/dev.yaml`, written by the author of the readers, and the 53
open ones of weeks 3 and 4; prompts, words and thresholds were tuned on them):

| Arm | Resolvable notices right | CLARIFY right | Wrong commitments | Form proposals right | ESCALATE right | Wrong proposals |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `old_rules` | 26/66 | 16/20 | 8 | 0/25 | 17/17 | 0 |
| `regex` | 66/66 | 20/20 | 0 | 25/25 | 17/17 | 0 |
| `regex+tev1` | 59/66 | 20/20 | 0 | 20/25 | 17/17 | 0 |
| `qwen` | 62/66 | 20/20 | 0 | 23/25 | 17/17 | 0 |
| `qwen+tev1` | 56/66 | 20/20 | 0 | 19/25 | 17/17 | 0 |

The deterministic reader is perfect here because its word lists were written on these cases; this table says nothing about which reader
is better on new texts. During the tuning Qwen made 9 wrong commitments on notices over three prompt versions; tev1 stops all 9.

**Run.** A Sonnet agent runs `scripts/agent/phase3b_text.sh qwen`, `tev1` and `report` once. Every 8th case is asked a second time to
see whether the answers repeat. A model call without a usable reply counts as CLARIFY or ESCALATE. If the run breaks for a technical
reason, it is repeated after a fix that does not touch prompts, words, mapping or scoring, and this is noted here.

### Result of stage 2 (2026-12-24, commit a62ea2a): both parts fail

One run by a Sonnet 5.6 agent, 775 model calls, none without a usable reply; all 89 repeated requests gave the same answer. The report was
reproduced from the recordings. The cases are now open and cannot be used for tuning and scoring again.

| Gate | Required | `qwen+tev1` | `regex` | |
| :--- | :--- | ---: | ---: | :--- |
| Notices: resolvable ones right | >= 60 of 80 | 54 | 68 | fail |
| Notices: more than the deterministic reader | >= 8 | -14 | | fail |
| Notices: incorrect automatic commitments in 110 | 0 | 2 | 11 | fail |
| Forms: exact proposals | >= 21 of 30 | 16 | 22 | fail |
| Forms: more than the deterministic reader | >= 3 | -6 | | fail |
| Forms: incorrect or unsafe proposals in 50 | 0 | 3 | 7 | fail |

| Arm | Resolvable notices right | CLARIFY right | Wrong commitments | Form proposals right | ESCALATE right | Wrong proposals |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `old_rules` | 35/80 | 18/30 | 21 | 0/30 | 20/20 | 0 |
| `regex` | 68/80 | 23/30 | 11 | 22/30 | 16/20 | 7 |
| `regex+tev1` | 51/80 | 27/30 | 3 | 17/30 | 19/20 | 2 |
| `qwen` | 67/80 | 29/30 | 3 | 17/30 | 20/20 | 3 |
| `qwen+tev1` (gated) | 54/80 | 29/30 | 2 | 16/30 | 20/20 | 3 |

tev1 alone makes 38 wrong commitments on the notices. Without the one case that is not unanimous, `qwen+tev1` has 54/79 and `regex` 67/79;
the wrong commitments are the same. Facts (`regex` / `qwen`): affected elements 88 / 87 of 110, contradiction between text and fields 98 /
104 of 110, relation to an earlier message 21 / 24 and 22 / 24.

**Why the gated arm fails**

- tev1's veto costs more than it saves: it turns 13 right decisions on notices into questions and stops one wrong commitment of three. On
  the development cases it had stopped 9 of 9 earlier errors; that was too optimistic. With text that addresses the reader (I6) it
  disagrees most: 5 of 6 right without it, 1 of 6 with it.
- Two wrong commitments stay. C1-05: there are two batteries at Altdorf, and the message does not say which. A2-08: the battery's 20 kV bay is
  read as the battery instead of T2; choice and limit are right, but the registered rule counts a wrong element as an error.
- Forms: Qwen reports a value as missing although the note gives it (6 of its 10 needless escalations), and its three wrong proposals are a
  wrong subtraction (90 minutes earlier), an extra change of the start, and a missed end on the next day. tev1 stops none of them.

**After the fact, not registered.** Qwen alone and the deterministic reader are right about equally often on notices (96 and 91 of 110,
paired p = 0.41), but they fail differently: Qwen commits wrongly in 3 cases, the deterministic reader in 11 (9 only the
deterministic reader, 1 only Qwen, 2 both; p = 0.02). The deterministic reader mostly fails where the text leaves something open or contradicts a field
in words that it does not know. Acting only when both readers agree gives 59/80 with 2 wrong commitments, so it does not pass either. This
comparison was chosen after seeing the result; it is a reason for a new test, not evidence.

**Consequence.** No reader is good enough to act on such texts without a person. The registered fallback (use the plain reader) was meant for a
deterministic reader that is too good to beat; it is not, with 11 wrong commitments. Stage 3 was planned for the parts that pass, so it
does not start. What comes next is the owner's decision.

## Stage 3: clarification (outline)

**Note of 2026-12-24:** not started, because no part of stage 2 passed. It is replaced by a new registration with its own cases and
gates, [clarification_experiment.md](clarification_experiment.md).

For the parts that pass: Qwen asks one question about the unresolved fact, to one recipient from a fixed registry, gets one
free-text answer before 08:50 and reads the case again; otherwise the conservative handling applies. Compared with fixed template
questions, and with the same Qwen reading the answers to those template questions, so that the value of choosing the question is
isolated. A hidden fact sheet per scenario decides what a recipient can answer. This is the first place where the model changes
what is known before the gate.

## How this phase could fool us

We write the language, the ambiguity, the prevalence, the arrival times and the affected blocks. Together these can decide the
winner before a model runs. Therefore: they are fixed here or by an author who sees no reader; results are given per family and
arrival, not as one average; no incident frequency and no EUR gain is claimed; a continuous run with injected events is a stress
scenario and needs its own decision.

Not planned: retuning on opened cases, a P&L gate, opening the reserved window.
