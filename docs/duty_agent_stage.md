# The next stage: an exception duty agent

Written 2026-12-26. This text defines the stage; it is not a registration. Every experiment below gets its own registration before its code. Nothing here is coded or run.

## Owner decision

- 2026-12-25: the rules are a tool of the agent. First keep the earnings level with the rules, then make the agent valuable.
- 2026-12-26: the first part is reached: `rules+qwen` earns 517.70 EUR/day, the rules 515.78, difference +1.93 [-0.59, +4.78] ([result](rules_qwen_experiment.md)). For the second part the
  owner chose the **exception duty agent**.

## What the agent is for

**On an ordinary day** it uses its tools, the rules among them, and nobody has to do anything. No work goes into beating the rules at the daily choice of strategy: 546 days
gave no sign that the model adds earnings there.

**When something is not ordinary** it does what a duty engineer does first: read the message, find out what it changes, look up what is missing, prepare a proposal with its evidence, and
hand it to a person. The person decides.

| Part | Who |
| :--- | :--- |
| Hold the safe limit from the first moment | code |
| Read free text, notice what is open, choose what to look up, write the proposal and its reasons | Qwen |
| Compute schedules, check limits and plans | solver and validator, unchanged |
| Release capacity, approve a plan after an exception | a person |

**What does not change:** the model writes no numbers into a plan, the validator can veto everything, silence never becomes an approval, and a day without an exception runs as today.

## What is known, and what is not

| Fact | Source |
| :--- | :--- |
| A reader that releases capacity by itself is unsafe: Qwen in 18 of 240 cases, word lists in 26 | [3C](clarification_experiment.md) |
| As a proposer on the same, opened cases, Qwen releases 74 % of the possible capacity correctly, word lists 69 %; 15 of 76 and 22 of 77 proposals are wrong | [3D](confirm_release_experiment.md), sizing only |
| A limit known before 09:00 leaves 26 of 288 test branches without a plan; one known after the auction 266 of 288 | [3B, stage 1](text_events_experiment.md) |
| All 18 injected power cuts of the long run ended in an escalation | [long run](rules_qwen_experiment.md) |
| Whether Qwen chooses its checks sensibly has never been tested: so far there was one optional check, and it always asked for it | [brain system](brain_system.md) |

**A warning for the second part.** In all these escalations code already names the cause (`fcr_conflict`, `commitment_undeliverable`, `infeasible`). A model that repeats it adds nothing. An
investigation is only worth testing where the cause does not stand in one field: sources that contradict each other, a message without a value, two changes at once, a forecast that is late for
a reason that stands elsewhere.

## The steps

| Step | Content | Needs | Goes on if |
| :--- | :--- | :--- | :--- |
| 1 | Reading with confirmation, mechanism: floor, card, ledger ([3D](confirm_release_experiment.md), stage 1) | no model, no person | M1 to M7 pass |
| 2 | The same on a new sealed set (3D, stage 2) | Qwen, new cases | Q1 and Q2 pass |
| 3 | **Investigation**: Qwen chooses its checks on mixed exceptions, against a fixed workflow with the same tools | own registration, new cases | see the stopping rule |
| 4 | A real person works with the cards (3D, stage 3) | the owner, 1.5 to 2 hours | P1 to P4 pass |
| 5 | One continuous run of the connected system | what passed before | reported, no gate on earnings |

Step 3 does not depend on step 2 and may come before it. Step 4 needs step 2.

### Outline of step 3 (to be registered separately)

- **Before the registration:** a list of what a person can really do after an exception, for example after the auction, and what each option costs. The system today only escalates, and the cost of an
  unresolved commitment is not booked. Without this list "a workable proposal" cannot be scored.
- **Cases:** exceptions with one cause, with two, and with contradicting or missing sources; written and sealed as in 3C.
- **Arms:** Qwen chooses which tools to call; a fixed workflow that calls the tools in a sensible fixed order; the fixed workflow with Qwen only writing the summary. Same tools, same limit on calls.
- **Measured:** cause right, proposal workable according to the validator, unsafe proposals, calls and seconds until the hand-over, statements in the report without evidence.

## When the stage has reached its aim

1. Without a person no limit read from free text is loosened and no plan after an exception is approved, in any case. In a long run without a person the tight limit stays, and approvals are
   marked as simulated, as today.
2. On sealed cases the agent is better than its counterpart without a model (word lists, fixed workflow) in at least one of the two tasks, by a margin fixed before the run.
3. A real person finds its wrong proposals and is faster with it than without it.

## Stopping rules

- The fixed workflow is as good as Qwen's own choice of checks: the workflow is used, and no value of the model for investigations is claimed.
- The word lists propose as well as Qwen: the loop may be used with them, and no value of the model for reading is claimed.
- Both: the 4B model as the brain of this system is called into question, and this is reported as the result of the stage.
- The person overlooks wrong proposals: no release on a proposal of Qwen, also not with a click.

The 3D registration expects its own gate Q3 (Qwen's lead over word lists) to fail. The stage can fail, and it is planned so that this can be seen.

## Not part of this stage

Higher earnings from the daily choice of strategy; `brain/3`, which failed one of its gates; any use of the reserved window 2026-07-01..2026-11-22; real orders, real messages or a real
control room; the question how often exceptions happen, which the synthetic cases cannot answer.

## Open decisions of the owner

| Decision | Needed before |
| :--- | :--- |
| Take part as the person in step 4? Which of German and English without help? | step 2, because it changes the cases |
| Second annotator: Sonnet (default) or Codex | step 2 |
| Which brain runs on ordinary days: `qwen` (default today), `rules+qwen`, or the rules without a model call | step 5 |
