# What a person can do when something goes wrong, and when

Written 2026-12-26 as step 1 of the stage [exception duty agent](duty_agent_stage.md). A document only: no code, no model call, no new experiment. The owner decides on the scope after it.

**In short**

1. Before the offers are sent nearly every problem can be handled, at a cost that can be computed. The scarce thing is the time until 08:00 and 09:00.
2. After the award the obligation cannot be handed on. But it is not true that nothing can be done: aFRR that cannot be delivered can be taken back per quarter-hour until 25 minutes before it starts, and the first cost is the payment
   for the missing part. The system does not know this action and stops there.
3. **Paper check: negative.** Of eight kinds of situation none clearly meets all three conditions for "the choice of checks matters", and one meets them in part. Three were required. The optional experiment on Qwen's choice of checks is dropped.

## Three kinds of statement

| Mark | Meaning |
| :--- | :--- |
| **S** | The system can do it today; the source is this repository |
| **R** | A public market rule allows, demands or forbids it; read in the original on 2026-12-26 ([sources](#sources)). The system may not know it |
| **N** | Not available: no contract, contact or mechanism for it is established in this project |

Times are local, on the day before delivery (D-1), unless stated. "Not measured" means that nobody has timed it; no number is guessed.

## The catalogue

### Phase 1: before the offers (FCR until 08:00, aFRR until 09:00)

| # | Action | Who | Evidence needed | Latest useful start; duration | Effect | Cost | If it fails or nobody answers | Checked by | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Ask the publisher what is open | code sends the fixed question | a hold from a message | reply counts until 08:50:00; how long publishers take is not known | none by itself | no money; the publisher's attention, not measured | the hold stays | a reply was received and could be read | S (3C) |
| 2 | Release or correct a held limit | operator or asset manager | message, reply, what is held now | aFRR: before 08:58:00. Target 120 s per card, not yet measured | more power can be offered | none if right; if wrong, capacity is sold that does not exist | the hold stays, less is offered | record of the confirmation; offer check 08:59 | registered (3D), not built |
| 3 | Enter a limit by form | operator or asset manager | their own knowledge | aFRR: before the offer check at 08:59; seconds for the code | less power, or tighter bounds of stored energy or cycles | computed: the same plan with and without the limit | a form with a note is held and escalated | validator on the plan | S |
| 4 | Offer less aFRR, or nothing | code, from the limits in force; a person through 2 and 3 | limits in force | 08:59 in the system; the rule allows changes and deletion until 09:00 | reserve down, power free for the day-ahead market | forecast on selected days: 2 to 252 EUR/day, by limit | without a schedule: no aFRR offer, escalated | offer check | S, R1 |
| 5 | **Offer less FCR** | nobody today | a limit known before 08:00 | 08:00 | share down in the blocks concerned | the lost FCR payment, computable | the share is sold although the limit is known | – | R1; **missing in the system**, see [below](#two-gaps-in-the-system) |
| 6 | Repair, restart, or have the works moved | site staff, grid operator | cause and expected end | not known | could end the limit | unknown | the hold stays | a new status or a corrected message | N |

### Phase 2: offers sent, award not known (FCR 08:00 to 08:30; aFRR 09:00 to 10:00)

| # | Action | Who | Evidence needed | Latest useful start; duration | Effect | Cost | If it fails or nobody answers | Checked by | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 7 | **Nothing can be changed.** Record the limit, escalate, prepare the plan for the case of an award | code; operator informed | the new limit | – | none | none yet | – | the escalation is in the log | R1 |

The award is announced by 08:30 (FCR) and 09:30 (aFRR) at the latest. The system assumes 10:00 for aFRR, so this phase is up to half an hour shorter in reality.

### Phase 3: after the award, before the day-ahead gate (until 12:00)

| # | Action | Who | Evidence needed | Latest useful start; duration | Effect | Cost | If it fails or nobody answers | Checked by | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 8 | Re-plan the day-ahead position around the commitments | code; approval by the trader | limits, accepted reserve | before 12:00; solver at most 30 s | day-ahead power and stored energy; reserve unchanged | computed | no valid plan: escalated, no bid. In 266 of 288 late test branches | validator | S |
| 9 | Approve or reject the plan | trader | plan, reasons, checks | 12:00; reminder 11:45 | – | without approval: the day-ahead value of the day | **no approval, no bid** | the approval names the plan and the snapshot | S |
| 10 | Adopt or ignore an escalated notice; confirm the reading of a form note | operator or asset manager | text and fields | 11:30, second role until 11:40, answers until 12:00 | limit applied or not | computed | 11:40: the item's own conservative value, if it has one | record of the answer | S |
| 11 | **Take back aFRR** that cannot be delivered, by a smaller energy bid | the provider of the pool | missing MW per quarter-hour | **25 minutes before each quarter-hour** | reserve down to what is possible | first: the capacity payment for the missing MW and hours. If repeated: more, see [below](#what-a-missed-commitment-costs) | the obligation stays, stage 2 of the costs | bid volume = what is possible | R2; not in the system |
| 12 | **Report missing FCR** to the transmission system operator | the provider of the pool | missing MW, from when to when | at once when it becomes known | reserve down; the duty to deliver is not lifted | payment cut in proportion; if repeated or gross: more | a breach of the duty to report | the operator's confirmation | R3; not in the system |
| 13 | Let other units of the same pool step in | the provider of the pool | free, prequalified power in the pool | at any time | commitment met | not known | go on with 11 or 12 | – | R4; N: no pool is modelled |
| 14 | Let a third party step in | a third party, by contract | contract, signed confirmation given to the operator **in advance** | aFRR through the central function: 25 minutes before the quarter-hour | commitment met | price of the contract, not known | go on with 11 or 12 | the other party's bid | R4, **only for technical failure**; N: no contract |
| 15 | Hand the obligation to someone else | – | – | – | – | – | – | – | R5: **forbidden**, except as 14 |

### Phase 4: after the plan is frozen (from 12:00)

| # | Action | Who | Evidence needed | Latest useful start; duration | Effect | Cost | If it fails or nobody answers | Checked by | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 16 | Correct the energy position in the intraday market | trader | new limit, stored energy, position | first auction 15:00, then continuous trading; the last minute was not checked | energy position fits again | the price at that time, not known before | the deviation is settled as imbalance; price not known before | position = what is possible | N: the experiment on it stopped ([intraday](intraday_experiment.md)) and is not connected |
| 17 | Go on with 11 and 12 | as there | as there | as there | as there | as there | as there | as there | as there |
| 18 | Clear up differences in the award or the statement | asset manager | bid, award, statement | award: from 13:00; statement: from 10:00 on D+1 | money only | the difference, computed | the flag stays open | the node's own ledger | S finds them; N: no way to object is modelled |

Nothing in phase 4 is part of the present stage.

## What a missed commitment costs

This was "unknown" in the project so far. The rules give the form of it. Each step says what the operator **may** charge; how often this is done was not looked up.

| Situation | aFRR | FCR |
| :--- | :--- | :--- |
| 1. Taken back or reported in time | the capacity payment is cut by missing MW x time (§ 25 (1) a) | the same (§ 16 (1) a) |
| 2. Offered, but not held | missing MWh x the largest of: 1.25 x ID-AEP, ID-AEP + 10 EUR/MWh, average capacity price (§ 25 (2) a); proven extra costs of the operator (§ 25 (6)) | the payment cut of row 1; the same formula only during a probation period (§ 16 (1) c); proven extra costs of the operator (§ 16 (3)) |
| 3. Repeated or gross | 12 months of probation, a plan of remedies, then a limit on what may be sold or loss of the qualification (§ 25 (2) to (5)) | the same (§ 16 (1) b to e) |

An illustration of row 2, not a result: 0.4 MW missing for 4 hours at an ID-AEP of 100 EUR/MWh is 1.6 MWh x 125 EUR/MWh = 200 EUR. ID-AEP has no fixed upper limit, so row 2 is **estimable but not bounded**. Row 1 is known as soon as the award is.

**A gross breach includes offering what one should have known, with due care, not to be deliverable** (§ 16 (1) b i, § 25 (2) c i). And known, planned restrictions of the unit, its grid connection and the way to the transmission grid must be considered in the
offer (§ 4 (8)). So the principle of 3D has a basis outside this project: a message that arrived but was not understood is a reason to offer less, not a reason to carry on. This is my reading of the text, not legal advice.

## Two gaps in the system

**Gap 1: a limit known before 08:00 does not reach the FCR offer.** The FCR share comes frozen from the base project and is never reduced (the checks of phase 3B even require that it stays the same). The aFRR offer obeys the limit, the FCR offer does not. The
result is `fcr_conflict`: 26 of 288 early branches. In half of them the limit became visible at 08:00, the very moment of the gate, in the other half at 08:55, when the FCR offer was long binding. No test so far has a message well before 08:00, but the code would not use it either. By § 4 (8) the known limit would have to be in the offer. The registration of 3D has no rule
for this gate either: its ledger closes for the auction at 08:58.

**Gap 2: after the award the system knows only "deliver all" or "stop".** In 266 of 288 late branches it escalates `commitment_undeliverable`, and the approved plan is withdrawn. The real action is number 11 or 12: take back or report the missing part, keep the rest,
and plan the day-ahead position around it. The arithmetic is exact and belongs in code; a person has to approve it.

*Correction of 2026-12-26 (found by Codex): only 144 of the 288 late branches are after the award (limit known at 10:30, 133 escalated). In the other 144 it became known at 09:30, after the offers and before the award (133 escalated as well).*

Neither gap needs a language model.

## Paper check: does choosing what to look up matter?

All three must hold: (1) the right action depends on evidence that is not fetched by default; (2) getting or presenting it costs something scarce; (3) a simple fixed rule cannot tell from the default evidence whether it is worth getting. At least three
distinct families are needed.

| Family | (1) Changes the action? | (2) Costs something scarce? | (3) No simple rule? | Result |
| :--- | :--- | :--- | :--- | :--- |
| A. Which publisher to ask when notices conflict | yes | **not shown**: a question is one message, and all can be asked at the same time | **no**: "ask everyone whose message holds something" is a rule, and code knows how many MWh each hold costs | fails |
| B. Unclear restriction of the equipment: log, telemetry or a call to the site? | yes, in reality | a call: yes. A local record: no | open | fails here: the system has no log, no telemetry and no contact. They would have to be invented, and with them the answer |
| C. Several open cards shortly before 08:58: which first? | yes | **yes**: minutes of one person | **mostly no**: code can sort by MWh, and by whether the two readers disagree (wrong proposals: 2 of 45 when they agree, 13 of 31 when not) | in part |
| D. Wait for a promised reply, or act? | yes | no: the hold is safe and waiting costs nothing until the deadline | no: the deadline is the rule | fails |
| E. After the award: whom to call for help | yes | a call | no: without a contract there is nobody to call; reporting is a duty | fails |
| F. Wait for a late forecast, or use the substitute? | yes | time | no: fixed deadline 10:30 | fails |
| G. Which difference in a statement to examine | rarely | no: local, seconds, no deadline | no: examine all | fails |
| H. Which texts go into the model's context | possibly | no: threads and site sheet are short and have been given in full since 3B | no: give all | fails |

**Result: no family passes, one passes in part, three were required. The experiment is dropped**, as the stage definition says.

- What this says: in this workload, with these tools, a fixed workflow that fetches everything loses nothing that can be named. The possible value of the model is in **reading and proposing**, which 3D tests.
- What it does not say: that Qwen is bad at choosing. That stays untested.
- It is a judgement on paper by the author of the stage, not a measurement. The strongest objection is family C: the figures 2 of 45 and 13 of 31 come from the opened cases of 3C, and how many messages arrive on one morning is unknown.
- **What would reopen it:** a real duty log that shows several open issues on one morning, or real sources that cost something to ask (staff on call, a control room, a log with slow access). Not: more synthetic cases written for this purpose.

## What follows for the scope

| Question | Proposal |
| :--- | :--- |
| Step 2 (mechanism of 3D: M1 to M8, 26 expected outcomes) | go on as registered |
| Gap 1, the FCR offer | **add to step 2** as M9, registered by a dated note before its code: holds in force before 08:00 cap the FCR share, which is only ever reduced; days without a message stay identical. Small, exact, and without it the floor protects one of two auctions |
| Gap 2, taking back or reporting | **not now.** It belongs to the connection to the daily run, which is postponed. The cost rule above replaces "unknown" there |
| Choice of checks by Qwen | dropped, see above |
| Third party, own pool, intraday, repair | stay "not available" |

## Limits of this document

- **Which version of the rules holds.** The provider rules (MfRRA) are the version of 22.06.2022, the newest on the page of the operators on 2026-12-26. That page says that its texts can include parts that were applied for but not yet approved, and the single
  decisions of the regulator were not compared.
- **The sources differ on one point.** For FCR the MfRRA allow third parties only in the same control area (§ 17), the newer prequalification conditions also in another one (2.18). It makes no difference here: there is no contract.
- **Size of the battery.** The smallest offer is 1 MW, in steps of 1 MW, for FCR and aFRR. This project trades fractions, which only works inside a pool of an aggregator; the base project states this as an assumption. "The provider of the pool" is therefore a role that the
  system does not have, and actions 11 to 14 would go through it.
- **A technical failure is not the same as announced works.** Whether planned works of the grid operator that become known after the award count as technical failure for 14 is not answered by the texts that were read.
- Not looked up: duties to publish an outage, the contract with an aggregator, the grid connection contract, the last minute of continuous intraday trading.

## Sources

| | What it says | Where |
| :--- | :--- | :--- |
| R1 | Offers can be changed or deleted until the gate and bind afterwards (§ 4 (11)); known planned restrictions must be considered (§ 4 (8)); FCR gate 08:00, award by 08:30 (§ 13 (3)); aFRR gate 09:00, award by 09:30 (§ 20 (3)) | [MfRRA, 22.06.2022](https://www.regelleistung.net/cdn/files/006dbe7a-3357-4aa7-d4d1-08de8a5687c8/2__mfrra_stand_22.06.2022_ohne_markierungen.pdf) |
| R2 | A smaller volume in the energy market reports the missing aFRR implicitly (§ 27 (11)); its gate is 25 minutes before the quarter-hour (§ 38 (5)); costs in § 25 | the same |
| R3 | Restrictions of FCR are reported at once (§ 18 (8)); costs in § 16 | the same |
| R4 | Own pool at any time and first; third parties only for technical failure (§ 26, § 17); contract and signed confirmation in advance (2.18) | the same; [prequalification conditions 1.06, 07.10.2026](https://www.regelleistung.net/cdn/files/64507326-b71c-41b0-cdb6-08df1e03d14c/pq-bedingungen-2026_10_07.pdf); [guide for aFRR and mFRR, January 2022](https://www.regelleistung.net/cdn/files/5361b67f-06f4-4a6a-d2e7-08de8a5687c8/leitfaden_zur_nutzung_der_zentralen_besicherungsfunktion.pdf); [guide for FCR](https://www.regelleistung.net/cdn/files/68478be3-8b44-4288-d2df-08de8a5687c8/leitfaden_fcr%20besicherung.pdf) |
| R5 | The obligation cannot be transferred to a third party, except as cover (§ 4 (26)) | MfRRA |
| Page | List of the provider rules in force | [regelleistung.net](https://www.regelleistung.net/de-de/Marktinformationen/Modalit%C3%A4ten-Rechtlicher-Rahmen) |

From this repository: [exception node](exception.md), [escalations](escalations.md), [notices](notices.md), [form intake](form_intake.md), [reconciliation](reconciliation.md), [phase 3B](text_events_experiment.md), [phase 3C](clarification_experiment.md),
[phase 3D](confirm_release_experiment.md).
