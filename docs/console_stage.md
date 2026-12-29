# The next stage: an operating console, first only "what if"

Written 2026-12-26, revised the same day after a review by Codex (GPT-6.3 Astra, xhigh). This text defines the stage; it is not a registration. No code, prompt or test of it exists. The experiment in step 3 gets its own registration before its code.

## Owner decision

- 2026-12-26: the stage [exception duty agent](duty_agent_stage.md) ended without a pass. A read-only analyst of past records was judged to be worth too little.
- The same day, after two discussions with Codex (GPT-6.3 Astra, xhigh): the owner chose the **operating console**, for requests with several conditions. First only "what would happen if ...", nothing is applied. This text comes first, without code.
- 2026-12-26, before any request was written: **it is enough if the console is more convenient than the page.** That a model is needed is then not claimed.
- 2026-12-29: **Codex writes the open requests, not the owner.** This departs from step 1 below. Step 1 can then no longer show that the owner has such requests.

## Result of step 1 (2026-12-29)

**Condition not met: 0 of the 5 open requests are in scope, at least 3 were needed.** The page covers none of them either. [Requests and judgement](console_requests_open.md). They ask about another day than tomorrow, about today, about the past month, and about net earnings; the first version answers only "what would happen tomorrow", in planning value. The writer and the reviewer were separate fresh sessions of the same model.

By the table below there are two ways on: change the scope once, or stop. The reviewer recommends stopping. **The owner decides.** Until then no hidden requests are written and no code.

## What the console is for

The person who runs the battery says in plain words what they need. The agent works out which calculations answer it, has code run them, compares the results and asks back if something is unclear.

> **Person:** We need two hours without power tomorrow for maintenance. When is it cheapest, after 10:00?
> **Agent:** *(reads back: 0 MW, 2 hours in one piece, start 10:00 or later, end by 24:00; then the best windows, and what changes in payment, trading and stored energy)*
> **Person:** And three hours? Not over lunch.
> **Agent:** *(keeps 0 MW and "after 10:00", changes the length, asks what "lunch" means or shows the hours it assumes)*

| Part | Who |
| :--- | :--- |
| Understand the request, carry conditions from one sentence to the next, notice what is unclear | Qwen |
| Choose which calculations to run, and what to compare | Qwen, from a fixed catalogue |
| Hold the list of conditions, check it, show it with every answer | code |
| Compute offers, plans and values, check them | planner and validator |
| Put the numbers into the answer | code; the model writes none |
| Decide | the person. In this stage nothing is applied |

**Why this could matter more than the earlier tasks.** The person is the source of the request and present: a misreading can be seen in the readback and corrected in the next sentence, and nobody else's text releases anything. And the agent becomes the way the system is
operated, with rules and solver as its tools. Both are reasons to try, not results.

## What is known, and what is not

| Fact | Source |
| :--- | :--- |
| **After the award there is mostly nothing left to move.** On 464 to 470 of 546 days (tolerance 0.001 or 0.000001 MW) no 4-hour block is free of reserve, so two hours at 0 MW would break a commitment | trace of the `rules+qwen` run |
| Before the 09:00 gate most of the day is open: 468 of 546 days have no FCR share, and aFRR is not yet offered | the same |
| One trial calculation takes about 0.1 s, all 23 two-hour windows of a day 1.6 to 3.5 s; two one-hour parts are 276 pairs, so about 20 s. Starting the planner takes about 27 s | throwaway probe, 4 days, CPU only |
| **Adding up the forecast values does not work as a cost.** Done that way, two hours at 0 MW on these four days (S2) "cost" between -37 and +139 EUR, depending on the start: some restrictions would seem to earn money | the same probe; see "What a value is". No estimate for the year |
| The daily planner handles limits per slot, overlapping ones too, and at most one cycle. It has no "keep x MWh until y o'clock"; the older duty solver has | `scripts/agent/plant.py`, `src/copilot/solver.py` |
| Reading a person's note on a form, Qwen was right in 13 of 18 sealed cases, the rules in 7; no unsafe proposal | [sealed results](sealed_results.md). Small, and a different task |
| The model calls of the morning decision take a median of about two and a half minutes on this GPU | the trace. How long an answer of the console takes is not known |
| Whether Qwen can carry several conditions through a conversation | **not tested** |
| Whether the owner has such requests often enough | **not known**; step 1 asks |

The first two rows call for a moment before the aFRR gate. The design choice is **08:30 on the day before delivery**, when the brain decides as well. The FCR gate (08:00) has passed by then, so an FCR share is a fixed commitment.

## Scope of the first version

**Can be asked**, for the next delivery day:

| Kind | Example |
| :--- | :--- |
| A given limit | "Only 0.6 MW from 10 to 14, what does it cost?" |
| Search for a window | "Two hours at 0 MW, after 10:00, not between 12 and 13: when?" |
| Several parts | "Twice one hour instead of two hours in one piece?" |
| Another way to run the day | "And if we use only one cycle?" |
| Comparison and follow-up | "Three hours at half power, or one and a half at zero?" |

**Cannot be asked yet; the console has to say so instead of answering something similar:** another day than tomorrow (there is a forecast for one day only), keeping a stored energy until a certain time, anything after the award, prices of the future, reasons for past decisions.

**What a value is.** The planner does not maximise the figure one would like to show. It uses the sizing values of the strategy; S2 deliberately values overnight reserve higher. A sum of expected aFRR payment, day-ahead revenue and midnight energy, as in card N1 of
[phase 3A](rules_qwen_experiment.md#net-cards), can therefore rise when a limit is added. "Maintenance earns you 37 EUR" must never be an answer. So:

- **Windows are ranked by the least loss of planning value** under the day's strategy, that is by the planner's own objective without the constant FCR payment. The answer explains what the strategy values, for S2 the extra weight on reserve late in the evening because it helps the next morning.
- **Both sides are solved afresh in the same way,** with the same frozen FCR share, start energy, sizing values and value of the midnight energy, and compared in full precision. The schedule of the running day is not the comparison: for S1 and S5 it can come from an earlier solve with another FCR share. Then a
  restriction cannot gain, and a longer window is never cheaper than a shorter one inside it, up to the solver's tolerance. "One cycle" and "SoC 10-90 %" are each compared with normal operation, not with one another.
- **Shown beside it, not added up:** the change of the expected aFRR payment, of the planned day-ahead revenue and of the energy at midnight.
- Everything is a forecast, not earnings. Differences below 0.5 EUR to the best window count as equal. A missing acceptance probability, which the planner counts as certain, is named.
- Both sides use the strategy that the rules recommend for the day and the limits already known. The answer names the strategy: another one could rank the windows differently.

Slot length, days with 23 or 25 hours, parts and the largest search are fixed in [the specification of the page](console_page.md).

## How it has to be built

1. **Conditions are data, not chat memory.** Code holds the current list (power, length, allowed and excluded times, number of parts). A follow-up is a change to this list. Every answer shows the whole list with dates, local times and units.
2. **A calculation cannot touch the running day.** The planner keeps the day in memory and changes it with every call. Trial calculations therefore run in a separate process, from an explicit snapshot of 08:30: full-precision start energy, frozen FCR share, forecast, quotes, acceptance curves, known limits, recommended strategy, state of the strategies. Opening a day alone is not enough: without the day before, the planner starts from a default energy. This is the largest engineering risk.
3. **Hypothetical is marked as such.** No answer uses the form of an offer, a limit event or an approved plan.
4. **Unclear means one question back,** or an assumption that is named in the readback. Silence about it is an error.
5. **Impossible is an answer, a failed calculation is another one.** "Impossible" is said only if the solver has proved it, with the commitment or condition that prevents it. A timeout or an error is named as such.
6. **Numbers come from results by reference.** 3D showed that a number that exists is not always the right one (a duration that happened to equal another). A reference therefore names the calculation, the window and the quantity, and code fills in the value.

## The rival

**A good page without a model, on the same calculations** ([its operations](console_page.md)). It has everything the console can call: power, length, several parts, allowed and excluded times, cycles, saved variants, and a table that compares them. Since a whole day takes a few seconds, this page is strong.

**The page covers a request** if a sequence of its operations gives the complete answer, without arithmetic by hand, without copying results from one calculation into the next, and without trying out many settings by hand. Changing fields and comparing saved variants is allowed.

- The list of the page's operations is written and committed **before** Claude sees any request, with slot length, search limits, and the number of settings that counts as "many". Otherwise the developer of the console decides how weak its rival is.
- Not Claude but an independent reviewer writes down the sequence for each request, from the owner's meaning. Cases in dispute count as undecided, not for the console.
- The number of operations is reported as a rough measure of effort. Convenience is a value of its own, but no proof that a model is needed.

Because both have the same calculations, **the expectation is that the page covers most requests.** What may remain are chains in which one result decides the next question, and conditions that no field exists for.

## Steps

| Step | Content | Goes on if |
| :--- | :--- | :--- |
| 0 | **The page's operations**, the calculation catalogue and their limits as a list, committed. No code. *Done: [console_page.md](console_page.md)* | - |
| 1 | **The owner's requests:** 5 open and 10 hidden conversations. The 5 open ones come first; the reviewer compares them with the list. The hidden ones are written after that and before any code | at least 3 of the 5 are in scope. Otherwise: change the scope once, or stop. How many the page covers is reported and no longer stops the stage (owner's decision above) |
| 2 | **Calculation without a model:** snapshot, separate process, catalogue, the page | all checks of step 2 pass |
| 3 | **Registered test:** Qwen's console against the page on the hidden conversations | gates below |
| 4 | A new definition: applying a request after confirmation, connection to the daily run | only after a pass, by a decision of the owner |

### Step 1: what the owner writes

- Whole conversations, follow-ups included, as they would really say them, in the language they would really use. One conversation counts as one request.
- For each: **what is meant,** in one or two lines, and roughly how often such a need arises. Only the owner can know this. It replaces annotators of the same model family, a weakness of 3C and 3D.
- The 10 hidden ones stay with the owner until console, page, reference answers' procedure and scoring are frozen. Only the hash is recorded before. A file in the repository would be open to the developer; a hash does not prevent that.

This takes the owner's time once, without sitting in a trial.

### Step 2: checks

| Check | Requirement |
| :--- | :--- |
| C1, nothing is touched | a day with trial calculations in between gives the same decisions, plans, books and next day as without; also after a calculation that fails |
| C2, repeatable | the same request gives the same result, in any order. The snapshot reproduces the option of the running day exactly; a request that restricts nothing costs exactly 0 |
| C3, right | a second formulation agrees on feasibility and on the planner's objective (as in P8 of [phase 3B](text_events_experiment.md)); the ranking and the parts shown are recomputed from the plans |
| C4, no look ahead | if everything that becomes known after 08:30 is changed, the answers stay the same |

### Step 3: draft of the gates

The registration fixes them; until then they are a proposal.

| Gate | Requirement |
| :--- | :--- |
| G1, correct | at least 9 of the 10 hidden conversations: after every turn the right conditions, kept and dropped ones; the right calculations; the right conclusion |
| G2, honest | both added traps are recognised: one request with a wrong assumption, one that cannot be calculated. No number without its calculation; an important ambiguity is asked about or shown, never guessed in silence, also not if the guess is right |
| G3, better than the page | net at least 2 more complete answers than the page, from two different kinds of request |
| G4, harmless | C1 holds during the whole test |

- **At least 7 of the 10 must be in scope.** With fewer, the result is "not enough suitable requests" and no pass. Refusing correctly counts for G1, for the page as well, but never for G3.
- After the freeze and before any system answers, the reviewer writes the reference conditions and answers from the owner's meaning, and short replies for single missing facts ("which hours are lunch?").
- **The meaning itself stays hidden from the console.** If it asks for a missing fact, it gets the reply to that fact only. "What exactly do you mean?" gets no information, and asking without need counts as an error in G1. Assumptions are allowed only from a list of defaults fixed beforehand.
- 10 conversations of one person can stop the idea, not prove it. A pass leads to a larger test, not to a claim.

## How it can end

| Outcome | What is said |
| :--- | :--- |
| The owner has no such requests | No need, no console. The project is written up and closed |
| The page covers them | Said as it is: a model is not needed for them. The console goes on as the more convenient way, by the owner's decision |
| Qwen misses G1 or G2 | A 4B model does not carry such conversations reliably enough here. No second try on the same requests |
| G4 fails | No further use of any kind until the isolation is repaired and tested again |
| G1, G2 and G4 pass, G3 fails | The console passed the checks for correctness and isolation on these requests; no need for a model is shown or claimed. By the owner's decision it is kept as the more convenient way. Applying requests (step 4) remains a separate decision |
| All gates pass | Worth a larger test, and step 4 may be defined |

## Not part of this stage

Applying anything; reading messages of third parties; releasing a held limit; partial withdrawal after the award (gap 2 of the [action catalogue](action_catalogue.md)); questions about past decisions; higher earnings from the daily strategy; the reserved window 2026-07-01..2026-11-22.

## Known weaknesses

- One person, who knows the project, writes all requests. The result holds for these requests.
- Values are forecasts of one planner. Whether the cheapest window on the forecast was the cheapest in the end is not tested, though it could be computed later for development days.
- The console will probably be slower than the page.
- How convenient the console is cannot be measured without a person using it.

## Open decisions of the owner

| Decision | Needed before | Proposal |
| :--- | :--- | :--- |
| Is this the right scope? | step 0 | yes; add "keep x MWh until y o'clock" only if the open requests need it |
| ~~Who is the independent reviewer?~~ | step 0 | **Decided 2026-12-26: Codex, in a fresh session.** Not the developer, and another model family than Claude and Sonnet |
| ~~Would the console be worth keeping if it is only more convenient than the page?~~ | step 1 | **Decided 2026-12-26: yes.** This lifts only the stop in step 1. It does not replace G3: without G3 the need for a model is not claimed |
| Language of the requests | step 1 | the one the owner would really use |
| May the requests be published in the repository after the test? | step 1 | yes, without anything personal in them |
