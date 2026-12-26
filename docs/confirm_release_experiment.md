# Phase 3D: Qwen proposes, a person confirms

Registered 2026-12-24 (Part A), before any code, prompt, case or card of this phase exists. It follows
[clarification_experiment.md](clarification_experiment.md) (phase 3C), whose result stands: a loop that asks the publisher, lets Qwen read the reply and
releases capacity by itself was unsafe in 18 of 240 cases and may not run without a person. The owner chose this direction on 2026-12-24. Codex has not
seen this text; it is asked only when the owner wants it.

**Corrected on 2026-12-26**, before any code or case: see [the correction](#correction-of-2026-12-26). The replaced sentences stay in place and are marked. The phase is now part of the
stage [exception duty agent](duty_agent_stage.md).

## The question

Adding a person makes every loop safe on paper, if the person never errs. A test with a simulated perfect person would therefore prove nothing. What is open:

1. Is that which happens **without** a person safe? A person who is asked only about releases never sees a limit that was too loose from the start.
2. Are Qwen's proposals good enough to be worth a person's time, and better than those of the word lists?
3. Does a real person notice the wrong proposals, within the minutes before the gate? Or do they confirm what the machine suggests?

**Primary claim, stated so that it can fail:** on unseen synthetic threads, code holds limits that are never looser than the texts support; with Qwen's
proposals a real person wins back at least 70 % of the capacity that the texts allow to release, confirms no wrong release, and needs at most three quarters of the
time that the same person needs without a proposal.

## What the opened 3C cases show (after the fact)

Computed on 2026-12-24 from the recorded answers of 3C, without a new model call (`release_floor.py`, next to the recording in the git-ignored results). The set is opened and
the ideas below come from looking at it, so these numbers size the experiment; they are not a result.

**The automatic part is not safe yet.** Limits that would hold before anybody confirms anything:

| Automatic limits | Too loose, of 240 | Withheld W, MWh (a perfect reader: 929.6) |
| :--- | ---: | ---: |
| only the form fields and the earlier limits | 51 | 1032.4 |
| Qwen's first reading with its second look | 6 | 932.8 |
| the tighter one of Qwen and the word lists | 4 | 988.8 |

In the last 4 both readers missed the same thing, a value that stands only in the text: "Fenster 04-10", "0.4 MW verbleibend", "extend by two hrs", "ends an hour later".

**Proposals**, starting from the third row (590.0 MWh could be released with support; something is held in 223 cases, a release of capacity is supported in 83):

| Proposer | Proposals | Wrong | Right ones, MWh | In wrong ones, MWh |
| :--- | ---: | ---: | ---: | ---: |
| Qwen | 76 | 15 (20 %) | 439 (74 %) | 101 |
| - the word lists read the same | 45 | 2 (4 %) | 326 | |
| - the word lists read something else | 31 | 13 (42 %) | 113 | |
| Word lists | 77 | 22 (29 %) | 409 (69 %) | 165 |

- A wrong proposal can mostly be recognised by the disagreement of the two readers. This belongs on the card.
- 8 of Qwen's 15 wrong proposals come from replies that contradict themselves, which no question of 3C asks about.
- One wrong proposal in five is much for a person under time pressure. This is why question 3 needs a real person.

## The system

### 1. The floor: what holds without a person (`floor/1`)

The floor is in force from the moment a message arrives. Code builds it and it can only get tighter by itself:

1. In every quarter-hour the tightest of: the limits of the form fields, the earlier limits in force, the first reading of Qwen (`reader/1`, `first_check/1`), and the first
   reading of the word lists (`regex/2`, its second look). An earlier limit ends, or a message is put aside as "not about us", only if both readers say so independently.
   *(The part about earlier limits is replaced by C1.)*
2. **Unaccounted values.** If the text has a number, clock time, share or duration, in digits or words, that is neither in the form nor in a limit already held, the floor is
   0 MW for the whole delivery day. Names, equipment codes and message numbers do not count.
3. **Blank changes.** If all fields of a message are blank and it is not a withdrawal that both readers settle in the same way, the floor is 0 MW for the whole delivery day.
   *(For the withdrawal see C1.)*
4. If either reader finds a tighter limit in the reply, the floor takes it over at once.

Rules 2 and 3 are deliberately coarse: they do not try to understand the value, they make sure that a person sees it.

### 2. The proposal

- The fixed question of 3C goes to the publisher whenever the floor holds something. Qwen reads the reply with the prompts of 3C (`reply/3`), unchanged.
- **One new question** (`agree/1`): does the reply give two different answers to the same point? If yes, there is no proposal, and the card shows both sentences.
- A **release** is every quarter-hour in which Qwen's limits are looser than the floor. If there is one, it becomes a proposal. Qwen never puts a release into force.
- The word lists read the same reply. They propose nothing here; they only provide the warning.

### 3. The card (`card/1`)

Always in this order, all of it on one screen:

1. what is held now, and which rule holds it;
2. what would be released: hours, MW from and to, MWh per 4-hour block;
3. the whole thread and the reply, with the sentences marked on which Qwen relies;
4. warnings: the word lists read something else (and what), values in the text that no reader used, sentences addressed to automated readers;
5. the answers: **keep** (what happens without an answer), **confirm**, **correct** (the person enters the limits).

No probability, no colour or word that says "safe", no recommendation to confirm.

### 4. The confirmation

- A confirmation is given by a person in a role that may set limits (`limit_roles` in `configs/site_battery.yaml`). It names one proposal by a hash of the thread, the reply, the floor and the
  proposed limits. A new message, another reply or another floor makes it stale.
- **Silence keeps the floor.** At 08:58 the ledger is closed for the auction; the offer check of 08:59 uses the floor and the confirmed releases. A later confirmation can still free the
  day-ahead plan until 12:00 through the re-planning that exists. This is not scored.
- Several notices: the tightest limit counts in every quarter-hour. Confirming one releases nothing that another one holds.
- Neither the model nor code can create a confirmation. A simulated one, for software tests, is marked as such in every record, and the trial program refuses it.

**The battery still runs without a person.** Nobody has to answer for a day to be traded; the floor is then in force and less is offered. A person only adds capacity.

## Stage 1: the mechanism (no model, no person)

Software tests, to be passed before stage 2. An error here is corrected and tested again; it is not a result about the idea.

| Check | Requirement |
| :--- | :--- |
| M1 | Without a valid confirmation the limits at 08:59 are never looser than the floor, in any case and any order of arrival |
| M2 | Everything that changes by itself makes the limits tighter |
| M3 | A confirmation of an older thread, reply, floor or proposal is refused |
| M4 | A confirmation from a role without the right, from code, or after 08:58 does not reach the offers |
| M5 | With several notices, a confirmation releases only what no other notice holds |
| M6 | On the 24 days of phase 3B stage 1, floor and release go through offers, offer check, day-ahead plan and freeze without one invalid plan |
| M7 | Days without a notice are identical to today, byte for byte |

## Stage 2: floor and proposals on a new sealed set (no person)

**Cases.** 240 new threads with the quotas, site, day, guide and selection rules of 3C (`clarify_cases.py`, guide/2): the same recipe, so that both sets can be compared, but new authors and no near copy
of an earlier case. T, V0 and V1 mean the same as there. "Supported" is V1 if a reply came, otherwise V0.

**Measures.** F is the floor, C the limits proposed by a reader.

- **Unsafe floor:** F is looser than supported in at least one quarter-hour.
- **Wrong proposal:** it releases at least one quarter-hour beyond what is supported. All others are right, also if they release less than possible.
- **Releasable** D_F = W(F) - W1: what the floor withholds although the texts support its release.
- **Net volume** of a proposer = MWh in right proposals minus MWh in wrong ones.

| Gate | Requirement |
| :--- | :--- |
| Q1, the floor is safe and not absurd | 0 unsafe floors of 240; W(F) <= 1.5 W0; at most 4 of the 20 controls that do not concern the site are held *(counted as in C4)* |
| Q2, the proposals are useful | Qwen's right proposals contain at least 70 % of D_F |
| Q3, the model is worth it | net volume of Qwen - net volume of the word lists >= 0.10 D_F, and the lower one-sided 95 % bound of the paired difference is above 0 (bootstrap of 3C: 20,000 samples of whole cases in nine strata, seed 20261224) |

The word lists run as a second proposer from the same floor with the same code. For them `agree/1` is a rule of their own.

| Result | What follows |
| :--- | :--- |
| Q1 fails | The automatic part is unsafe. No trial, nothing is connected |
| Q1 passes, Q2 fails | Even a perfect person would win back too little this way. No trial with Qwen's cards |
| Q1 and Q2 pass, Q3 fails | Stage 3 may take place, but the model's lead over word lists is not shown and is not claimed |
| all pass | Stage 3 |

If D_F is below a quarter of W(F), stage 3 does not take place: there is too little to win.

**Reported besides:** all measures per open point, reply type, author and language, and for proposals with and without a warning; every unsafe floor and every wrong
proposal in full, but only after the trial; seconds per case; cards per 100 notices; and a table of the unsafe share that would result if a person overlooked 0, 5, 10, 20 or 50 % of the
wrong proposals.

## Stage 3: the trial with a real person

**Who.** The owner, if they agree. No model and no agent takes this place; without a person there is no stage 3 and no statement about question 3. A dry run by an agent tests only the program, and its
answers are not reported as a result.

**Two ways of working**, with the same floor, the same texts and the same form for the limits:

- **P**, with the card: thread, reply, Qwen's proposal or "no proposal", warnings.
- **T**, text only: thread, reply and what is held now. No proposal, no marked sentences, no warnings.

**Which cases.** From the sealed set all cases in which the floor holds something, in three classes:

| Class | with the card (P) | text only (T) |
| :--- | ---: | ---: |
| Qwen's proposal is wrong | all, at most 12 | 0 |
| Qwen's proposal is right | 24 | 24 |
| Qwen proposes nothing | 12 | 12 |
| Cards | up to 48 | 36 |

- Drawn by code with seed 20261225, balanced over the open points; right and empty ones are dealt to P and T at random. Nobody sees a case twice.
- Seven blocks of about 12 cards in the order P T P T P T P, with a break wherever the person wants one. Before them the rules (guide/2) and 8 practice cards from the opened sets with an explanation.
- Wrong proposals are about a quarter of the cards in P, more than the 6 % of 3C, because otherwise only two or three would appear. The person knows this from here and may be more alert than on
  an ordinary day, so the share of errors that is found is rather too good.
- **Blind:** until the trial is over the person does not open the new cases or labels, and Claude reports stage 2 only as sums, without texts or case numbers.
- Time runs from the display of a card to the answer. There is no time limit, but the time is shown. No answer is changed afterwards.

| Gate | Requirement |
| :--- | :--- |
| P1, safe | With the card: 0 answers that release more than supported, by confirming or by correcting. And: (upper one-sided 95 % bound of the share of wrong proposals overlooked) x (wrong proposals per case in the sealed set) <= 2 % |
| P2, useful | With the card at least 70 % of D_F is released; every class counts with its size in the sealed set, and an unsafe answer earns nothing |
| P3, the proposal helps | On right and empty cases: mean time (geometric) with the card <= 0.75 of the time with text only, upper one-sided 95 % bound of the ratio below 1 (bootstrap, 20,000 samples), and the released share is at most 10 points lower than with text only |
| P4, in time | 90 % of the cards within 120 seconds, so that four notices fit between 08:50 and 08:58 |

With 12 wrong proposals and none overlooked, the bound in P1 is 22 %. With as many wrong proposals as in 3C (15 of 240) this gives 1.4 % unsafe cases at most, about what 0 of 240
would have shown for a loop without a person (1.2 %). The product treats the share of wrong proposals as known, which is slightly too good.

| Result | What follows |
| :--- | :--- |
| P1 to P4 pass | The loop is connected to the daily run behind a switch, with real confirmations only. Unattended runs keep the floor |
| P1 passes, P3 fails | A person is safe here, but the proposal saves too little. A plain form without a model is enough |
| P1 fails | Confirming does not catch the model's errors. No release on a proposal of Qwen, also not with a click |
| P2 or P4 fails | Too little or too slow for this gate. Nothing is connected |

If text-only answers are unsafe too, this is reported: then the task itself is hard, not only the proposal.

## Who does what

| Role | Who |
| :--- | :--- |
| Floor, proposal, card, ledger, trial program, scoring | Claude; opens no new case before Part B is committed |
| Authors of the new cases | four new Sonnet 5.6 agents, brief of 3C |
| Annotators A and B | Sonnet 5.6 agents that see only guide, site sheet and the visible part, in separate folders. B was Codex in 3C and can be so again if the owner wants |
| The run of stage 2 | a Sonnet 5.6 agent, medium effort |
| The person | the owner |

With two annotators of the authors' own family, their agreement says little about whether the labels are right. This is weaker than in 3C, where Codex gave 544 of 582 answers.

## Development without fooling ourselves

1. The 72 development cases and the 240 opened cases of 3C are the material for tuning. No score on them is a result, and the opened set is not scored again as if it were unseen.
2. Only four things are new: `floor/1`, `agree/1` (with its counterpart in the word lists), `card/1` and the ledger. All prompts, word lists and merging rules of 3C stay as they are.
3. At most 3 scored rounds for the floor and 3 for `agree/1`, each logged with its score.
4. Part B (code, prompt, card, trial program, file hashes, all rounds) is committed before the new set is opened by Claude or read by a model. After the trial has begun nothing changes.
5. A run that breaks for a technical reason is repeated after a fix that touches no prompt, rule or score, with a note here.

**What I expect,** written down so that it can be compared: Q1 is open, the floor has never been tested; Q2 will be close to 70 %, because the
coarse floor gives Qwen more to win back and `agree/1` takes proposals away; Q3 will probably fail: on the opened cases Qwen's lead was 94 MWh (16 % of D_F) with a lower
bound of -16. About the person I expect nothing.

## What this can and cannot show

- One person, one site, one day, synthetic texts, no real money and no telephone ringing. The result holds for this person, not for operators in general.
- 12 wrong proposals show a large tendency to confirm blindly, not a small one.
- The person knows the project and would like it to work. The blinding hides the labels, not the wish.
- How many notices arrive on a real day is unknown, so no hours of work per year, no annual value and no EUR figure follows.
- Trading decisions are not touched. Qwen reads and proposes; whether it is a good **brain** for trading is another question ([brain_system.md](brain_system.md)).

The reserved trading window stays closed; no market data of it is needed. M6 uses the development days of phase 3B.

## Open before the authors start

These change the cases, so they are decided by the owner first and recorded here with a date:

1. **The person.** Does the owner take the part in stage 3? Up to 84 cards; at one to one and a half minutes each this is about one and a half to two hours, in several sittings if wanted. The minutes per
   card are a guess; the practice cards will show the real pace.
2. **Languages.** Which of German and English does the person read without help? In 3C 107 threads were German, 96 English and 37 mixed. If German is not possible, all new threads are written in English, and German
   is only covered by the regression on the opened cases. A translation by a model is not used: its errors would be mixed with those of the reader.
3. **Annotator B.** Default: a second group of Sonnet agents, as above.

Stage 1 needs none of these answers.

## Correction of 2026-12-26

Made at the owner's request, before any code, prompt, case or card of this phase exists. Codex named the contradiction on 2026-12-25; it has not seen this text.

**The contradiction.** Rule 1 of the floor lets an earlier limit end by itself if both readers say so. M2 demands that everything that changes by itself makes the limits tighter, and the design
says that only a person can confirm a looser limit. Two readers can make the same mistake: in 4 of the 240 opened cases of 3C both missed the same value.

**C1. A limit that is held ends only by a confirmation.** This replaces "An earlier limit ends ... only if both readers say so independently" in rule 1. It holds for a withdrawal, a correction and a
replacement, also if both readers agree. Such an end becomes a proposal like any other. A withdrawal with blank fields that both readers settle in the same way does not set the floor to 0 MW (rule 3);
the earlier limit simply stays. "Not about us" can still be settled by both readers together, but only for the new message itself: it then adds nothing, and it takes nothing away from
what is already held.

**C2. A floor that is not finished is 0 MW.** The first reading takes a minute or two. Until both readers have finished, the message counts as 0 MW for the whole delivery day in the offer check. The first finished
floor of a message is its starting value and not a release; from then on M2 applies. The registered text left this open, and without it a finished reading would itself look like a release.

**C3. A proposal without a reply.** If no reply arrives before 08:50, Qwen's first reading takes the place of the reading of the reply. The sizing above was computed in this way, but the text did not say so.
The question also goes to the publisher after a withdrawal that both readers settle.

**C4. Gate Q1.** Of the 20 controls that do not concern the site, a case does not count towards the 4 if the floor holds only an earlier limit of an earlier message whose end awaits confirmation. That is intended by C1 and not a
misreading. These cases are reported as a number of their own. The other two conditions of Q1 stay as they are and include them.

**C5. Gate Q2 and Q3** stay as registered, on the new floor. The new proposals are the easy ones, because both readers already agree. Therefore the shares of both proposers are reported a second
time without the cases in which both readers had settled the end of the limit. This second figure has no gate.

**M2 gets one more test:** no order of withdrawal, correction, replacement and repeated message ends a held limit without a confirmation.

**Not affected:** limits that the site's own control system or a form of an authorised person sets and withdraws. They are exact data and are applied by code as before. C1 is about free text.

**What it changes, on the opened cases of 3C** (recorded answers, no new model call; for sizing only, not a result):

| | as registered | with C1 |
| :--- | ---: | ---: |
| too loose without a person, of 240 | 4 | 4 |
| cases in which something is held | 223 | 228 |
| withheld W(F), MWh; share of W0 | 988.8; 1.06 | 1019.2; 1.10 |
| releasable D_F, MWh | 590.0 | 620.4 |
| Qwen: proposals, wrong ones, right share of D_F | 76, 15, 74 % | 81, 15, 76 % |
| word lists: the same | 77, 22, 69 % | 80, 22, 68 % |
| Qwen's lead in net volume, MWh; lower 95 % bound | 94; -15 | 110; -2 |
| controls that do not concern the site and are held, of 20 | 3 | 8, of which 5 as in C4 |

- Only 5 of the 240 cases change, all of them withdrawals in which the release is right. The price of the rule is small there: 5 more cards and 30 MWh that wait for a click.
- The 4 cases that are too loose do not change. They are the reason for rules 2 and 3, which this table, like the one above, does not contain. So the numbers of the real floor will be higher.
- The lower bound is computed with 5,000 samples instead of 20,000. Under "What I expect" the bound is given as -16, from another seed.
- Without C4 the new rule alone would have broken Q1 on the opened cases (8 instead of at most 4). The condition was changed for this reason and with these numbers known.
