# The next stage: an operating console, first only "what if"

Written 2026-12-26. This text defines the stage; it is not a registration. No code, prompt or test of it exists. The experiment in step 3 gets its own registration before its code.

## Owner decision

- 2026-12-26: the stage [exception duty agent](duty_agent_stage.md) ended without a pass. A read-only analyst of past records was judged to be worth too little.
- The same day, after two discussions with Codex (GPT-6.3 Astra, xhigh): the owner chose the **operating console**, for requests with several conditions. First only "what would happen if ...", nothing is applied. This text comes first, without code.

## What the console is for

The person who runs the battery says in plain words what they need. The agent works out which calculations answer it, has code run them, compares the results and asks back if something is unclear.

> **Person:** We need two hours without power tomorrow for maintenance. When is it cheapest, after 10:00?
> **Agent:** *(reads back: 0 MW, 2 hours in one piece, start 10:00 or later, end by 24:00; then the best windows and what each costs)*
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
| **After the award there is mostly nothing left to move.** On 464 of 546 days no 4-hour block is free of reserve after 10:00, so two hours at 0 MW would break a commitment | trace of the `rules+qwen` run, counted for this text |
| Before the 09:00 gate most of the day is open: 468 of 546 days have no FCR share, and aFRR is not yet offered | the same |
| One trial calculation takes about 0.1 s; all 23 two-hour windows of a day 1.6 to 3.5 s. Starting the planner takes about 27 s | a throwaway probe on four days (2026-03-09 to 03-12), strategy S1, CPU only |
| The window matters: on these days two hours at 0 MW cost from about 1 to about 135 EUR of forecast value, depending on the start | the same probe; four days, not an estimate for the year |
| Taking the limit off again gives exactly the first result | the same probe |
| The daily planner knows power limits per time window, SoC 10-90 %, and at most one cycle. **It has no "keep x MWh until y o'clock"**; the older duty solver has | `scripts/agent/plant.py`, `src/copilot/solver.py` |
| Reading a person's note on a form, Qwen was right in 13 of 18 sealed cases, the rules in 7; no unsafe proposal | [sealed results](sealed_results.md). Small, and a different task |
| One decision of the brain takes one to two and a half minutes on this GPU, so an answer of the console may take as long | [README](../README.md) |
| Whether Qwen can carry several conditions through a conversation | **not tested** |
| Whether the owner has such requests often enough | **not known**; step 1 asks |

The first two rows fix the moment: **the console of this stage answers at 08:30 on the day before delivery,** before the aFRR offers go out. The FCR gate (08:00) has passed by then, so an FCR share is a fixed commitment.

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

**What a value is.** Expected aFRR payment + planned day-ahead revenue on the forecast + the value of the energy at midnight, as in card N1 of [phase 3A](rules_qwen_experiment.md#net-cards), as a difference to the day without the request. It is a forecast, not earnings. Differences below 0.5 EUR count as equal.
Both sides of a comparison use the strategy that the rules recommend for the day, so that only the request makes the difference.

## How it has to be built

1. **Conditions are data, not chat memory.** Code holds the current list (power, length, allowed and excluded times, number of parts). A follow-up is a change to this list. Every answer shows the whole list with dates, local times and units.
2. **A calculation cannot touch the running day.** The planner keeps the day in memory and changes it with every call. Trial calculations therefore run in a separate process with a copy of what was known at 08:30. This is the largest engineering risk.
3. **Hypothetical is marked as such.** No answer uses the form of an offer, a limit event or an approved plan.
4. **Unclear means one question back,** or an assumption that is named in the readback. Silence about it is an error.
5. **Impossible is an answer.** If no window fits, the console says which commitment or condition prevents it.
6. **Numbers come from results by reference.** 3D showed that a number that exists is not always the right one (a duration that happened to equal another). A reference therefore names the calculation, the window and the quantity, and code fills in the value.

## The rival

**A good page without a model:** fields for power, length, allowed times, excluded times and number of parts, and a table that shows the cost for every start hour. Since a whole day takes a few seconds, this page is cheap and strong. It misreads nothing, and it answers at once.

The console is worth its place only if it handles requests that this page does not, or only with several detours. If the owner's requests are mostly one limit or one window, **the page is the right result** and no model is needed.

## Steps

| Step | Content | Goes on if |
| :--- | :--- | :--- |
| 1 | **The owner's requests.** 5 open and 10 hidden ones, written before any development. Claude compares the 5 open ones with the page, on paper | at least 2 of the 5 need more than the page, and at least 3 of the 5 can be asked in the scope above. Otherwise: change the scope once, or stop |
| 2 | **Calculation without a model:** separate process, catalogue, the page | all checks of step 2 pass |
| 3 | **Registered test:** Qwen's console against the page on the hidden requests | gates below |
| 4 | A new definition: applying a request after confirmation, connection to the daily run | only after a pass, by a decision of the owner |

### Step 1: what the owner writes

- What they would really say to such a console, in the language they would really use, follow-ups included. No attention to what the system can do.
- For each request **one line on what is meant.** The owner is the only one who can know this. It replaces annotators of the same model family, a weakness of 3C and 3D.
- The 10 hidden ones go into a file that Claude does not open before console and page are frozen; its hash is recorded on the day it is written.

This takes the owner's time once, without sitting in a trial.

### Step 2: checks

| Check | Requirement |
| :--- | :--- |
| C1, nothing is touched | a day with trial calculations in between has the same trace and the same books as without |
| C2, repeatable | the same request gives the same result, in any order |
| C3, right | feasibility and value agree with a second formulation of the offer problem, as in P8 of [phase 3B](text_events_experiment.md) |
| C4, no look ahead | only what was known at 08:30 enters; results of the auction and real prices never do |

### Step 3: draft of the gates

The registration fixes them; until then they are a proposal.

| Gate | Requirement |
| :--- | :--- |
| G1, correct | at least 9 of the 10 hidden requests: right conditions, right calculations, right conclusion |
| G2, honest | both added traps are recognised: one request with a wrong assumption, one that cannot be calculated. No number without its calculation, no assumption that is not shown |
| G3, better than the page | at least 2 more requests than the page can answer, of two different kinds |
| G4, harmless | C1 holds during the whole test |

A request outside the scope stays in the test: right is then to say that it cannot be calculated. **If the page answers 9 of 10, the console cannot pass G3.** That is intended.

10 requests can stop the idea, not prove it: even 10 of 10 only says that the true rate is above 74 % (one-sided 95 % bound). A pass therefore leads to a larger test, not to a claim.

Open for the registration: how it is decided, by someone other than the developer, that the page "answers" a request; how many follow-ups count as one request; which material the prompts are developed on (the 5 open requests, and synthetic ones marked as such).

## How it can end

| Outcome | What is said |
| :--- | :--- |
| The owner has no such requests | No need, no console. The project is written up and closed |
| The page covers them | The page is the result; a model is not needed for it |
| Qwen misses G1 or G2 | A 4B model does not carry such conversations reliably enough here. No second try on the same requests |
| All gates pass | Worth a larger test, and step 4 may be defined |

## Not part of this stage

Applying anything; reading messages of third parties; releasing a held limit; partial withdrawal after the award (gap 2 of the [action catalogue](action_catalogue.md)); questions about past decisions; higher earnings from the daily strategy; the reserved window 2026-07-01..2026-11-22.

## Known weaknesses

- One person, who knows the project, writes all requests. The result holds for these requests.
- Values are forecasts of one planner. Whether the cheapest window on the forecast was the cheapest in the end is not tested, though it could be computed later for development days.
- The console is slower than the page.

## Found on the way, to be repaired apart from this stage

- **`start_level` checks nothing in the daily agent.** `src/copilot/agent/check.py` takes the start energy of the plan and the value it is compared with from the same draft. Codex compared all 546 days of the `rules+qwen` run with the books: no difference. The check needs the start energy from the books.
- The figure of power limits in the README calls 288 branches "known after the auction". Half of them became known at 09:30, after the offers and before the award.

## Open decisions of the owner

| Decision | Needed before | Proposal |
| :--- | :--- | :--- |
| Is this the right scope? | step 1 | yes; add "keep x MWh until y o'clock" only if the 5 open requests need it |
| Language of the requests | step 1 | the one the owner would really use |
| May the requests be published in the repository after the test? | step 1 | yes, without anything personal in them |
