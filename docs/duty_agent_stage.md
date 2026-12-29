# The next stage: an exception duty agent

Written 2026-12-26, revised the same day after a review by Codex (GPT-6.3 Astra, xhigh, two rounds and a check of the text). This text defines the stage; it is not a registration. Every experiment below gets its own registration
before its code. Steps 1 to 3 are done, see below; the stage has ended.

**Step 1 is done** (2026-12-26): [action catalogue and paper check](action_catalogue.md). The paper check is negative, so the optional experiment is dropped. The owner approved step 2 with M9 the same day.

**Step 2 is done** (2026-12-26): M1 to M9 pass, see [the result](confirm_release_experiment.md#result-of-stage-1-2026-12-26). The owner decided on step 3 the same day: no real person takes part, English only, Sonnet as second annotator. So step 4 does not take place.

**Step 3 is done, and it failed** (2026-12-26): see [the result](confirm_release_experiment.md#result-of-stage-2-2026-12-26). 1 of 240 floors was looser than the texts allow (required: 0), 5 controls were held without need (allowed: 4), and Qwen's right
proposals contain 69.97 % of what could be released (required: 70 %). Its lead over the word lists is undecided. **By the registered rules the stage ends here and nothing is connected to the daily run.**

**What comes next** is defined in [the operating console](console_stage.md) (2026-12-26).

## Owner decision

- 2026-12-25: the rules are a tool of the agent. First keep the earnings level with the rules, then make the agent valuable.
- 2026-12-26: the first part is reached: `rules+qwen` earns 517.70 EUR/day, the rules 515.78, difference +1.93 [-0.59, +4.78] ([result](rules_qwen_experiment.md)). For the second part the
  owner chose the **exception duty agent**.

## What the agent is for

**On an ordinary day** it uses its tools, the rules among them. No work goes into beating the rules at the daily choice of strategy: 546 days gave no sign that the model adds earnings there.

**When something is not ordinary** it does what a duty engineer does first: read the message, find out what it changes, look up what is missing, prepare a proposal with its evidence, and
hand it to a person, before a commitment is made that cannot be taken back.

| Part | Who |
| :--- | :--- |
| Hold the safe limit from the first moment | code |
| Read free text, notice what is open, write the proposal and its reasons | Qwen |
| Compute schedules, check limits and plans | solver and validator, unchanged |
| Release a limit that comes from free text | always a real person who may set limits |
| Approve a plan | a separate decision, by another role; simulated and marked as such in runs without a person |

**What does not change:** the model writes no numbers into a plan, the validator can veto everything, silence never becomes an approval, and a day without an exception runs as today.

## What is known, and what is not

| Fact | Source |
| :--- | :--- |
| A reader that releases capacity by itself is unsafe: Qwen in 18 of 240 cases, word lists in 26 | [3C](clarification_experiment.md) |
| As a proposer on the same, opened cases, Qwen releases 76 % of the possible capacity correctly, word lists 69 %; 15 of 84 and 22 of 83 proposals are wrong | [3D](confirm_release_experiment.md), sizing only |
| A limit known before the 09:00 gate leaves 26 of 288 test branches without a plan; one known after that gate 266 of 288 | [3B, stage 1](text_events_experiment.md) |
| All 18 injected power cuts of the long run ended in an escalation | [long run](rules_qwen_experiment.md) |
| Whether Qwen chooses its checks sensibly has never been tested: so far there was one optional check, and it always asked for it | [brain system](brain_system.md) |

## The smallest stage that gives an honest answer

| Step | Content | Goes on if |
| :--- | :--- | :--- |
| 1 | **Action catalogue** and paper check (below). A document, no code, no GPU | the owner approves the scope after it, before any code of step 2; it also decides whether the optional part exists |
| 2 | Mechanism of [3D](confirm_release_experiment.md), stage 1: holds, confirmation, deadlines, queue; known limits also cap the FCR offer. No model, no person | M1 to M9 pass |
| 3 | 3D, stage 2: floor and proposals on a new sealed set, Qwen against word lists | Q1 and Q2 pass, enough can be won back, at most 40 wrong proposals. With fewer than 5, P1 cannot pass |
| 4 | 3D, stage 3: a real person works with the cards | reported, end of the stage |

**Optional, only if the paper check finds enough:** an experiment on Qwen's choice of checks, with its own registration. *(Dropped on 2026-12-26: it did not.)*

**Postponed until a part has shown its value:** the connection to the daily run, a long run of the whole system, larger tests with many messages at once, and booking the cost of a commitment that cannot be met. A booked chain of days
stops today at such a commitment. A later test therefore uses an ordinary chain for the accounts and separate matched branches for exceptions.

### Step 1: what can a person do, and does looking things up matter?

**Result of 2026-12-26** ([full text](action_catalogue.md)); the specification below is unchanged.

- **Paper check: none of eight families clearly meets the three conditions, one in part, three were required.** The experiment on Qwen's choice of checks is dropped. This is a statement about this workload; whether Qwen could choose well stays untested.
- **Known restrictions must be in the offer** by the public rules, and offering what one should have known to be undeliverable counts as a gross breach. This supports the floor of 3D.
- **Gap 1:** a limit known before 08:00 never reaches the FCR offer. The owner added it to step 2 as M9 (2026-12-26).
- **Gap 2:** after the award aFRR can be taken back until 25 minutes before each quarter-hour, and the first cost is the payment for the missing part. The system does not know this action. Proposal: leave it for the connection to the daily run. The cost of a
  commitment that cannot be met, called unknown so far, has a rule.

**The catalogue**, short, with one row per action: phase (before the offers, after sending, after the award, after the freeze); who may do it; what evidence it needs; latest useful start and how long it takes; effect on power, reserve and
stored energy; cost: known, bounded or unknown; what happens if it fails or nobody answers; how success is checked. It starts from what the system already knows ([exception node](exception.md), [escalations](escalations.md)). Replacement capacity from others, outside
help or changes to accepted commitments count as not available until their mechanism is established. "Nothing can be done, escalate" is a valid row.

**The paper check.** The tools here are local and take seconds, so a fixed workflow can simply fetch everything. And in the escalations seen so far code already names the cause (`fcr_conflict`, `commitment_undeliverable`, `infeasible`). A choice of checks
can matter only in situations in which all three hold:

1. the right action depends on evidence that is not fetched by default;
2. getting or presenting it costs something scarce: a person's or publisher's attention, time before a deadline, or measured room in the model's context that cheap filtering cannot make;
3. a simple fixed rule cannot tell from the default evidence whether it is worth getting.

**At least three distinct families** of such situations must exist, each with cases in which the evidence changes the action and cases in which fetching it is a waste. With fewer, the experiment is dropped and the stage says so: the possible value lies in reading and
proposing. That would be a statement about this workload, not about what Qwen can do. Three is a minimum of scope, not a statistical size.

**If it goes on**, three arms: Qwen chooses the checks; the strongest fixed workflow or "fetch everything", with the same Qwen to interpret; a deterministic workflow without a model. The first two show whether choosing is worth something, the first and the last what the model
adds in all.

## When the stage has reached its aim

1. No limit from free text is released without a real person, in any test.
2. On the new sealed set Qwen's proposals are better than those of the word lists by the registered margin.
3. A real person finds its wrong proposals, wins back useful capacity safely, and is faster on right and empty cases than with the text alone.

This would show value of an exception duty **assistant** that reads and proposes, on this workload. That Qwen is valuable at **choosing investigations** is a second, separate claim, and only the optional experiment could show it.

**State on 2026-12-26:** aim 1 is met by the mechanism (stage 1 of 3D: nothing was loosened without a confirmation), but the floor itself was too loose once in 240 cases. Aim 2 is not met: undecided. Aim 3 was not tested, because no person took part.

## How it can end otherwise

Every comparison has three outcomes: a relevant lead shown, a relevant lead excluded, undecided. Not having shown a lead is not the same as being equal.

| Outcome | What is said |
| :--- | :--- |
| Lead over the word lists excluded | No value of the model as a proposer is claimed. The word lists may take its place there; the floor still contains a reading by Qwen |
| Undecided | Said as it is. No new try on the same cases |
| The person overlooks wrong proposals | No release on a proposal of Qwen, also not with a click |
| Lead excluded, and the paper check or its experiment is negative | The 4B model as the brain of this system is called into question, as the result of the stage |

The 3D registration expects its own gate Q3 (Qwen's lead over word lists) to fail. The stage can fail, and it is planned so that this can be seen.

## Not part of this stage

Higher earnings from the daily choice of strategy; `brain/3`, which failed one of its gates; any use of the reserved window 2026-07-01..2026-11-22; real orders, real messages or a real
control room; the question how often exceptions happen, which the synthetic cases cannot answer.

## Open decisions of the owner

*(2026-12-26: the first two are decided, see step 3 above. The last two only matter if something is connected to the daily run.)*

| Decision | Needed before |
| :--- | :--- |
| Take part as the person in step 4 (up to 96 cards, about two hours)? Which of German and English without help? | step 3, because it changes the cases |
| Second annotator: Sonnet (default) or Codex | step 3 |
| Must a real person approve every plan on a day with an exception, or only release limits? | the connection to the daily run |
| Which brain runs on ordinary days? The command line default is `rules`; Codex suggests `rules+qwen`, Claude the rules without a model call, because the run showed no gain from the call | the connection to the daily run |

## Found afterwards (2026-12-26), repaired since

- **`start_level` checks nothing in the daily agent.** `src/copilot/agent/check.py` takes the start energy of the plan and the value it is compared with from the same draft. Codex compared all 546 days of the `rules+qwen` run with the books: no difference. The check needs the start energy from the books.
  *Repaired 2026-12-29 (`orchestrator/4`).* The orchestrator now carries the stored energy itself (`EnergyBook`), from the plans that were booked, and never asks the plant. A draft that starts from another energy stops the run as a technical error, before the offers are sent if it shows at 08:59; such a plan is never booked.
  Repeated with the real planner: 546 days of `bess`, `rules` and the recorded `rules+qwen`, 90 days of recorded `qwen`, and the 1,176 branches of phase 3D. No draft was stopped; all decisions, plans and books are as before. The only difference in the branches is the version label of the ledger, which changed in 32e6fab.
  Checked a second time the same day: the 888 branches of phase 3B also repeat; 39 of them have one more record, `fcr_conflict`, which 50c3116 added. A real planner that is restarted between two days, and so forgets the stored energy, is stopped at 08:59 before any offer, and so is a difference of 0.00002 MWh.
  Not covered: the reports that read recorded drafts afterwards cannot check the start energy again, because a branch does not record the books.
- The figure of power limits in the README calls 288 branches "known after the auction". Half of them became known at 09:30, after the offers and before the award. *Repaired in 10a5b0d.*
