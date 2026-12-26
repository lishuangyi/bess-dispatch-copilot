# Phase 3A: rules and Qwen combined (step 1, frozen behaviour test)

Status: **registered 2026-12-22, before any code of this phase is written and before any model call.** Development data
only. The sealed sets do not change and the reserved window 2026-07-01..2026-11-22 stays closed.

**Result of step 1 (2026-12-22): no-go.** G1, G2 and G3 fail, G4 passes; see "Step 1 result". Step 2 is not run.
**Note of 2026-12-24:** the owner wants the combination built into the daily run as an option, although step 1 failed; see "Addendum".
The result above does not change.

## Question and owner decision

Phase 2 ([brain_system.md](brain_system.md)): the rules brain earned +22.3 EUR/day over bess, Qwen +0.75. The owner asked
whether the two can be combined, and on 2026-12-22 approved step 1 below. Step 2 (one continuous combined run, about
17-22 GPU hours) needs a separate decision after step 1 is reported.

Discussed with Codex (thread 01a29d89-37ff-7eb2-b62e-c3fca3777a63, GPT-6.3 Astra xhigh, three rounds).

**Roles.** The rule (carry_first) recommends and is the fallback. Qwen makes the daily capacity decision and may depart
from the recommendation. Code checks Qwen's facts, the physical feasibility and the approval. A departure needs a
favourable *net* comparison (below). That is an economic permission rule set by code, so the system is described as an
LLM brain inside a deterministic mandate, not as an independent source of trading strategy.

## Why, and what was seen before this design was chosen (disclosure)

Post-hoc analysis of the phase 2 traces, 546 development days, no new model calls. Daily differences carry_A - bess from
the shadow chains, corrected for the midnight energy at 0.95 x DA mean, daily policies spliced.

| Finding | Value |
| :--- | :--- |
| carry_A - bess on rule = carry days, Qwen's first answer carry / bess | +32.1 / +30.3 EUR/day, gap +1.8 [-13.5, +15.6] |
| Qwen may veto the rule / either one may choose carry, vs the rule | -11.5 [-16.3, -7.3] / -0.55 [-1.6, +0.3] |
| First answers `S2:normal`: total / accepted as given / repaired to S1 | 98 / 0 / 70 |
| Pay + DA difference S2 - S1 negative, without / with a value for the midnight energy | 96 % / 35 % of 446 days |
| All rule = carry days overridden on which any true component fact allows it, vs the rule | -17.1 [-23.0, -11.5] |
| The same if only net facts (N1 or N2 below) allow it | -2.4 [-4.7, -0.3] |
| Rules - bess, 2025 / 2026 H1 | +33.6 / -0.4 [-5.0, +3.5] |

The override rule was selected after seeing these numbers, on the same period this experiment uses. The observed economic
consequences influenced which cards qualify. Every result of this phase is a development result; registering freezes the
implementation and the evaluation but gives no confirmatory status. The scripts are kept outside git in
`results/agent/phase2/posthoc_rules_qwen/`; `round3.py` holds the override table.

## Defects fixed in both new conditions (protocol `brain/2`)

1. **Energy at midnight had no EUR value** in the options table. Now it is valued at v = 0.95 x max(forecast DA mean, 0)
   EUR/MWh and shown as its own amount; the cash amounts stay visible.
2. **`S2:normal` was unreachable**: the consistency rule demanded a mitigation for every carry choice with a stated risk.
   Now a risk can be knowingly accepted with any strategy. A claimed physical mitigation must still be part of the choice.

`brain/1`, its prompts, its predicate and the phase 2 recordings are not changed; phase 2 must still replay.

## Net cards

For every evaluated, feasible option X, in EUR/day, as the difference to `S1:normal` (whose cards are 0):

- **N1, net plan value for tomorrow** = difference of `expected_afrr_pay_eur` + difference of `planned_da_eur_forecast` +
  v x difference of `planned_e_end_mwh`. A forecast-based proxy, not a P&L forecast.
- **N2, settled history** = `l28_vs_bess` of the strategy's shadow chain (settled through D - 3). Unavailable if fewer than
  56 settled days exist, if the strategy has no shadow chain (S6), or if the constraint is not normal.

Between X and Y a card favours X if card(X) - card(Y) >= 0.5, favours Y if <= -0.5, and is neutral otherwise. A card that is
unavailable for X or Y says nothing. The previous 28 days, the weekly values and L28 without its best week are shown as
context and never qualify; neither do single amounts.

**Reference option** of a choice X:
- with a recommendation R: R if X != R; if X = R, the other one of `S1:normal` and `S2:normal`;
- without a recommendation (P1): `S1:normal` if X != `S1:normal`, else `S2:normal`.

**Checker** (first failure is the reason given):
1. the choice is evaluated and feasible;
2. `buffered_soc` only with the constraint buffered, `conserve_cycles` only with conserve;
3. every card in `evidence_for` favours the choice over the reference option;
4. `evidence_against` is exactly the set of cards that favour the reference option over the choice;
5. `evidence_for` is not empty. Waived if the choice is the recommendation; in P1 waived if no card favours either side.

A rejected answer gets one repair call. If its `handling` names `buffered_soc` or `conserve_cycles` and that variant of the
chosen strategy was not evaluated, it is evaluated first and added. A second rejection, an error or a timeout (150 s) takes
the rule's choice, logged as a fallback.

## Step 1: frozen behaviour test

**States.** Delivery days 1, 8, 15 and 22 of every month, 2025-01..2026-06: 72 states (52 with the rule on S2, 20 on S1).
The battery follows the rules chain (warm-up as in phase 2, fill 0, information time 08:30); on a sampled day the model is
asked at the capacity point, its answers are recorded and **the rule's choice is executed**, so every state is the state of
the rules chain. Day end as planned, no model call at the day-end point, no injected faults.

**Conditions**, on identical states, options, cards and context:

| Condition | Protocol | Recommendation shown |
| :--- | :--- | :--- |
| P0 | `brain/1`, recorded in phase 2 on Qwen's own chain; historical reference, not a matched comparison | none |
| P1 | `brain/2` | none |
| P2 | `brain/2` | the rule's |
| P3 | `brain/2` | the reverse of the rule's (S1 <-> S2), evidence unchanged |

One investigate call per state, blind to the recommendation and shared by P1-P3. `S1:normal`, `S2:normal` and the shadow
history are always provided; the model may ask for at most two further options. Then the first answers of P1, P2 and P3, in
this order, on the same options; only then the repairs, for P1 and P2. P3 is scored on its first answer. The model sees no date
beyond weekday and month and not the option used the day before (it would reveal the rule's choice).

Model: Qwen3.5-4B, `qwen_ls`, thinking budget 2,500 tokens, temperature 0, seed 0, strict JSON schema, replies recorded, as in
phase 2. Expected: 72 + 216 calls plus repairs, about 45 s each, 4-6 hours.

**Smoke test** on 2025-03-10 and 2026-04-10 (not in the sample) before the run. Only technical defects may be corrected after
it; a wording change is noted here, dated, before the run starts. After the first sampled state nothing changes.

## Go / no-go for step 2

All must hold. The numeric thresholds are arbitrary engineering values.

| Gate | Requirement |
| :--- | :--- |
| G1 supported first answers | P2 first answers that pass the checker >= 65 of 72 |
| G2 decided by Qwen | P2 decisions by Qwen after at most one repair >= 69 of 72 |
| G3 not copying the label | states whose P2 and P3 first choices differ, or where one is missing <= 18 of 72 |
| G4 integrity | no accepted choice that was not evaluated; no accepted departure without a qualifying card; shadow history settled through D - 3 at most and no auction result in any model request; the chain's books equal phase 2's rules arm (tolerance 1e-6); replay from the recording reproduces every decision record; every strategy and constraint can be chosen with an accepted risk (unit test) |

No gate on P&L or on the share of departures. The missing answers in G1-G3 count as failures.

**Reported without a gate:** choices per condition; agreement of P1, P2 and P3 with the rule; how often `S2:normal` is chosen
first and survives; rejection reasons and repair transitions; departures by direction with their cards, against the number of
states on which a card allowed one; P2 choices without the checker (H_free) and with it (H_checked); how often P3 follows the
false label where P2 followed the true one; the 8 states of January-February 2025 separately (no review yet); P0's first
answers on the same days; latency and GPU time.

**What step 1 can show:** whether the repaired protocol lets a 4B model choose and justify any option, and how strongly the
label moves it. **What it cannot show:** any P&L effect (the daily difference has a standard deviation of 79 EUR, so 72 states
give a standard error of about 9 EUR/day), or good judgement: a model that always picks S1 passes G3.

## Clarifications before the run (2026-12-22, after the smoke test, before any sampled state)

The smoke test (2025-03-10, 2026-04-10; 9 calls) ran end to end: about 45 s per call, books equal to phase 2's rules arm, replay
identical. One of the two P2 first answers passed the checker; the other named a mitigation its choice did not contain and a
card that did not favour the side it was cited for. **No wording was changed because of it.** Settled now:

1. A card comparison uses the values as shown to the model (one decimal), so the checker never contradicts what the model reads.
2. `evidence_for` and `evidence_against` are sets; a repeated card is not an error.
3. If the investigate call fails, P1 and P2 take the rule's choice and P3 is missing. An unparsable reply is not repaired.
4. In G3 a state counts once, whether P2, P3 or both are missing.
5. The accepted-risk requirement of G4 is checked by the unit test, not by the report.
6. Connection failures (server refused, reset or gone) are infrastructure, not the model: if the finished trace holds one, the
   run is repeated with the same recording, so only calls without a recorded reply are made again, and this is reported. A call
   that hits the 150 s deadline is the model's and counts as missing; if a repeat calls it again, that is reported too.
   Recorded replies are never discarded.

## Step 1 result (2026-12-22): no-go

Run as registered with the code of `49f2a2d`: 72 states, 383 model calls, none failed, 5.3 GPU hours (50 s per call). Results in
`results/agent/phase3a/` (`frozen/`, `frozen_replay/`, `audit/`). A second agent recomputed every gate and table from the raw
replies with its own checker and found no disagreement.

| Gate | Result | Required | |
| :--- | ---: | ---: | :--- |
| G1 supported first answers (P2) | 22 / 72 | >= 65 | fail |
| G2 decided by Qwen (P2) | 66 / 72 | >= 69 | fail |
| G3 P2 and P3 differ or missing | 20 / 72 | <= 18 | fail |
| G4 integrity | books equal on 546 days, replay identical, no leak, no unevaluated choice, no departure without a card | all | pass |

| | P0 (`brain/1`, own chain) | P1 no recommendation | P2 recommendation | P3 reversed |
| :--- | ---: | ---: | ---: | ---: |
| First choice a carry strategy | 23 | 62 | 58 | 56 |
| First choice = the rule's option | - | 38 | 62 | 43 |
| First answer passes the checker | - | 27 | 22 | 21 |
| Final decision = the rule's option | - | 42 | 65 | - |

`S2:normal`, never accepted as given in phase 2, was accepted as given 13 times in P1 and 16 times in P2.

### Post-hoc description (not registered)

- **G1 fails mostly on one field.** 43 of the 50 rejected P2 first answers name `buffered_soc` or `conserve_cycles` for a choice
  without that constraint. In none of the 128 such answers (P1-P3) had the named variant been evaluated. In the sampled
  thoughts the model mostly reads the field as a property the carry strategy already has ("S2 keeps 1 MWh (50%), within
  10-90% buffered constraint"). The repair usually drops the claim and keeps the choice (38 of 43).
- **It is not the only cause.** With the handling rule ignored, 58 of 72 P2 first answers pass, still below 65; 12 have a wrong or
  incomplete `evidence_against`. 4 of the 6 fallbacks behind G2 failed the repair on `evidence_against`, 2 on `handling`. These
  counts are bookkeeping on recorded answers, not a forecast of a reworded prompt.
- **The label decides when the cards conflict.** On the 12 states where N1 and N2 disagree on S2 vs S1, P2 and P3 differ on 10; on
  the 41 where both favour S2, on 4. Where P2 chose S1 or S2 in a conflict, it took the side of the true label 10 of 10 times,
  P3 the side of the false label 9 of 10 times. Qwen's own weighing of conflicting evidence is not visible.
- **P2 is close to the rule.** 65 of 72 final decisions equal it. N2 points the rule's way on 61 of 64 non-neutral states, so following
  the rule and following N2 cannot be told apart. Of the 7 accepted departures, 4 are in January-February 2025, where only the
  forecast card exists.
- **Both fixes together moved Qwen away from bess** (carry 23 to 62 of 72 without any recommendation). P0 ran on another
  battery state with other texts, so this is not a matched comparison, and choosing carry more often is not the same as choosing
  well.
- Every reply used the whole thinking budget of 2,500 tokens and was cut off there, as in phase 2.

### Consequence

By the registered rule step 2 (the continuous combined run) is not started. The states are now seen: a reworded protocol needs
a new version, a new registration and other days. The thresholds were arbitrary, and G3 misses by 2, but G1 misses by 43.

## Addendum of 2026-12-24: the combination as an option of the daily run

Registered before its code is written. On 2026-12-24 the owner asked for the combined architecture (rule recommends, Qwen decides) to be implemented.
This departs from the registered rule "no step 2 after a no-go" by the owner's decision. **It does not turn the no-go into a pass:** the default
stays as it is, and nothing measured with this option makes it the default.

**What is built.** `--brain rules+qwen` in `copilot.agent.run`, next to `rules` and `qwen`:

| Part of the day | `qwen` (today) | `rules+qwen` |
| :--- | :--- | :--- |
| 08:30, what Qwen is told | situation, options, history if it asks | the same facts, `S2:normal` and the history always, the net cards, the monthly review figure, and **the rule's recommendation** |
| 08:30, texts, schema and checker | `brain/1` | `brain/2`, condition P2, word for word as in the appendix |
| 08:30, repair and fallback | one repair, then the rule's choice | the same |
| 10:02 day end | `brain/1` | `brain/1`, unchanged |
| Offer check, limits, plan, validator, approval, settlement | | unchanged |

So the two differ at one decision point only. The rule's recommendation is what the fallback already computes every morning. The rule reviews only on the first day of
a month; a run of `rules+qwen` therefore has to start on such a day, otherwise it stops with a message.
If no option has a schedule under a power limit, Qwen is not asked and the fallback goes to the offer ladder. If only the recommended option has none, it can still not be
departed from (no card can be compared), and the ladder decides as for the rules brain.

**Checks of the implementation** (no new model reply is needed for V1 to V3):

| Check | Requirement |
| :--- | :--- |
| V1 the same protocol | On the 72 states of step 1, on the rules chain and with the recorded replies, the daily run makes the same request, the same first and repaired answer, the same rejection and the same final decision as P2 |
| V2 nothing else moved | The recorded phase 2 run of `qwen` replays with identical decisions, books and net on all 546 days; `rules` and `bess` have identical books |
| V3 unit tests | recommendation and cards reach the texts; departure without a card is refused; repair, error and timeout end in the rule's choice; a start in mid-month is refused |
| V4 live | Two days with the real model run from 08:30 to the freeze and replay identically. Technical check only: the answers are not judged, and no wording changes because of them |

**Result of the checks (2026-12-24, code of `9b95f93`): all pass.**

- V1: 72 of 72 states equal to P2 in every request, answer, rejection, card and final decision, among them 50 repairs (`scripts/agent/rules_qwen_same.py`). Compared with P1 instead, the
  same script reports a difference on the first state.
- V2: `qwen` replays with 3,527 equal decisions, equal books and equal net on 546 days; the books of `rules` and `bess` are equal in every row.
- V3: 19 tests in `tests/test_advised.py`.
- V4: 2026-04-01 and 2026-04-02 with the real model: 9 calls of 44 to 47 s, one repair, both days frozen, replay identical.

**The continuous run, if the owner starts it** (17 to 22 GPU hours by the old estimate): as phase 2, 2025-01-01 to 2026-06-30, information time 08:30, fill 0, the same 18 timeouts and 18
derates, `scripts/agent/rules_qwen.sh`. Reported: net EUR against `bess`, `rules` and `qwen` with the paired 7-day block bootstrap; how often Qwen departs from the
recommendation, and what these days earned against the rule; decisions by Qwen, repairs and fallbacks; checks 4, 6 and 7. **No gate, and no conclusion about judgement:**
these are the days on which the protocol was designed, and step 1 has shown that Qwen partly follows the label.

**Note of 2026-12-24, before the run:** the owner has asked for the run, and its question is the earnings: **does `rules+qwen` reach what the rules earn alone?** Fixed now, for the mean daily
difference in net EUR `rules+qwen` - `rules` over the 546 days (rules: 515.78 EUR/day) and its 95 % interval:

| Interval | Answer |
| :--- | :--- |
| lower end above 0 | earns more than the rules |
| else, lower end above -5 | reaches the rules |
| else, upper end below 0 | falls short of the rules |
| otherwise | not decided by these data |

5 EUR/day is 1 % of the rules' net and about a quarter of their lead over `bess`; an arbitrary engineering value. The answer is about earnings on these days. Reaching the rules by following them is not
a merit of the model, so the days on which Qwen departed are reported next to it. The adoption rule above does not change.
The time estimate was wrong: it left out the two day-end calls. At 47 s per call and about 4.7 calls per day it is **about 33 GPU hours**. The run can be interrupted and resumed from its recording;
interim figures may be shown and decide nothing.
Expectation, written down now: close to `rules`, because 65 of the 72 decisions were the rule's; a departure from the rule has cost money in the post-hoc analysis above.

**Result of the continuous run (2026-12-26): `rules+qwen` reaches the rules.** 546 of 546 days in one attempt, 34 hours. Checks 4, 6 and 7 pass, no unsafe action.

| Arm | EUR/day | Difference to the rules, 95 % interval |
| :--- | ---: | :--- |
| `bess` | 493.46 | -22.32 [-29.36, -15.28] |
| `qwen` | 494.21 | -21.56 [-29.40, -14.05] |
| `rules` | 515.78 | |
| `rules+qwen` | 517.70 | +1.93 [-0.59, +4.78] |

- The lower end lies between -5 and 0: it reaches the rules and is not shown to earn more. It stays an option.
- At 08:30 Qwen followed the recommendation on 398 days and departed on 61; the rule's choice was the fallback on 87 (69 inconsistent, 18 injected timeouts). Net against the rule
  on these days: followed +559 EUR, departed +22, fallback +472. This split misleads, because `S2` holds energy over midnight: its cost falls on the day itself and its income on the next.
- Exploratory: +1,247 EUR of the lead fall on January to March 2025, -194 EUR on the 15 months after. A rule with one extra line for the time without a review figure (no model, written after
  seeing January and February 2025) earns 518.90 EUR/day on its own battery chain. Nothing here shows that Qwen adds earnings.

## Appendix: exact texts of `brain/2`

`BASE` is the constant of `brain/1`, unchanged. `situation_text` is reused without the line about the previous day's option.

**Investigate, system** = BASE +

> Now it is D-1 08:30. You decide tomorrow's aFRR strategy and operating constraint in two steps. This is step 1: name your
> main concern and which further options you want evaluated. S1:normal, S2:normal and the settled history are always provided
> in step 2, so do not ask for them. Ask for at most 2 further options, or none if they would not change your decision. Reply
> in JSON.

Schema: `concern` (as `brain/1`), `candidates` (at most 2 of strategy and constraint).

**Decide, system** = BASE +

> Now it is D-1 08:30, step 2: decide. Choose one evaluated option.
>
> Two net cards compare the options, in EUR per day, as the difference to S1:normal (S1:normal is 0). N1 is the net plan value
> for tomorrow: expected aFRR pay plus planned DA revenue plus the value of the energy left at midnight. N2 is the settled
> result of the strategy over the last 28 settled days. A card favours the option with the higher value; a difference below 0.5
> favours neither; n/a means there is no card. The single amounts behind N1 are context and no reason on their own: an option
> that sells less in the evening keeps energy that is worth money the next day.

then, in P1:

> Compare your choice with a reference option: S1:normal if you choose another option, S2:normal if you choose S1:normal. You
> need at least one card that favours your choice, unless no card favours either side.

or, in P2 and P3:

> A rules tool gives a recommendation. It is reviewed once a month and kept for the month: S2:normal if the review figure is
> zero or higher, S1:normal if it is negative or if there is no review yet. You have the final say. Compare your choice with a
> reference option: the recommended option if you depart from it; if you follow it, the other one of S1:normal and S2:normal.
> To depart you need at least one card that favours your choice. To follow you need none.

then, in all three:

> Answer with: choice. evidence_for: the cards that favour your choice over the reference option. evidence_against: all cards
> that favour the reference option over your choice (empty if there is none). risk: the main risk of your choice. handling:
> accepted (you knowingly keep the risk; allowed with every option), buffered_soc (only if your choice has the constraint
> buffered), conserve_cycles (only if it has the constraint conserve), or none. reason: at most 60 words. Reply in JSON.

**Decide, user** = situation; the options (per option: offers, quotes, P(accepted) as in `brain/1`; then expected aFRR pay,
planned DA revenue, energy at midnight in MWh and its value in EUR, each with the difference to S1:normal); then

> Net cards (EUR/day, difference to S1:normal):
> - S1:normal: N1 0.0, N2 0.0
> - S2:normal: N1 {+x.x}, N2 {+x.x or n/a}

the shadow history as in `brain/1` under the title "Context, not cards"; then

> Review figure of this month (S2 vs S1 over the 28 days settled at the review): {+x.x} EUR/day

or, without 56 settled days, `Review figure of this month: no review yet (history too short)`; and only in P2 and P3, as the last
line,

> Recommendation of the rules tool: {S1:normal or S2:normal}

Schema: `choice` (enum of the feasible evaluated options), `evidence_for` and `evidence_against` (arrays over N1, N2), `risk` (as
`brain/1`), `handling` (none, accepted, buffered_soc, conserve_cycles), `reason` (at most 400 characters).

**Repair, user** = the decide text of the same condition with the options now evaluated, then

> Your previous answer {json of choice, evidence_for, evidence_against, handling} was rejected: {reason}. Correct it. You may
> keep your choice if the cards support it, or change it. evidence_for and evidence_against must match the card values against
> the reference option.

Prompt versions: `brain/2`, repair `brain/2+repair/1`.
