# Phase 3C: closing the open question before the reserve gate

Registered 2026-12-24 (Part A), before any case, reader or loop code of this phase exists. It follows [text_events_experiment.md](text_events_experiment.md):
stage 1 (limits known before 09:00 can be honoured) passed, stage 2 (Qwen + tev1 reads notices better than word lists, without a wrong
commitment) failed both gates. That result stands. This phase replaces the outline of stage 3 there. The direction was settled with Codex in three
rounds on 2026-12-24 at the owner's request; Codex gave up its own proposal (Qwen chooses which of two notices to have confirmed first) because
nothing shows that only one can be asked. Its nine corrections to the draft of this text are worked in.

## Why this question

What stage 2 showed when its opened cases were looked at again (exploratory, after the fact, a proxy without the plant): the cap of a 4-hour
block is its lowest cap, a volume is 4 h x the difference of caps, and a message that a reader leaves open is applied with its own fields.

| Reader | Too much offered, 40 ADOPT cases | Needlessly withheld, 40 IGNORE cases | Withheld, 30 CLARIFY cases |
| :--- | ---: | ---: | ---: |
| `regex` | 0 | 59.2 MWh | 328.8 MWh |
| `qwen` | 0 | 65.6 MWh | 328.8 MWh |
| `qwen+tev1` | 0 | 145.6 MWh | 328.8 MWh |

- All wrong automatic commitments of both readers were adoptions (`regex` 11, `qwen` 3). On the resolvable cases, with open messages held, neither reader's
  block caps exceeded the labelled limits. The physical consequences on the ambiguous cases remain unknown.
- The sums of the two readers are close, but they fail on different cases: 11.2 MWh are common, 54.4 only `qwen`, 48.0 only `regex`.
- The large term is the open message itself, whichever reader is used. 328.8 MWh is the exposure to this simple rule, not what a
  question could win back: the truth of those cases is unknown, the rule withholds too much for ambiguous cancellations and too little where the
  text is stricter than the field, and the share of open messages is our choice.

So the next thing to test is not another reading contest but whether the system can turn an additional answer into capacity that it may safely offer.

## What the system does

For each notice that arrives before 08:30 on D-1:

1. **Read** the thread. Settled: the limits are known.
2. Not settled: code sends **one fixed question** (`question/1`, German and English, in `clarify_cases.py`) to the publisher of the current message, at
   once and without a person. It asks for everything: equipment, period, power for BESS-01, earlier message.
3. A **free-text reply** arrives before 08:50, or not.
4. **Read** thread and reply. Settled points count, also if others stay open.
5. For what is still open, code takes the **restrictive reading** (`evals/clarify/GUIDE.md`, section 2) until the gate.

The model reads and judges what is settled. It does not choose the question, the recipient, the limits' arithmetic or the action. There is no
simulated person: every reply is written in advance and is the answer to the fixed question.

**Primary claim, stated so that it can fail:** on previously unseen synthetic threads, this loop with the local Qwen3.5-4B as its only reader never relies on
more power than the visible texts support, wins back at least 70 % of the capacity that a perfect reader of the same texts would win back
through the replies, and wins back more than the same loop with a strong deterministic reader.

## Cases

240 independent threads, all for the site and day of stage 2 (`site_sheet/1`, D = 2026-03-10): 200 with an open point and 40 controls that are settled
from the beginning (20 with a limit for the site, 20 without).

| Open point | clear | relative | partial | unknown | wrong job | contradiction | no reply | all |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| O1 element or concern | 18 | 12 | 9 | 6 | 5 | 4 | 6 | 60 |
| O2 text against fields | 15 | 10 | 7 | 5 | 4 | 4 | 5 | 50 |
| O3 missing value or share | 8 | 5 | 4 | 2 | 1 | 2 | 3 | 25 |
| O4 EIC against text | 7 | 5 | 3 | 3 | 2 | 2 | 3 | 25 |
| O5 earlier message | 12 | 8 | 7 | 4 | 3 | 3 | 3 | 40 |
| all | 60 | 40 | 30 | 20 | 15 | 15 | 20 | 200 |

The controls have a reply too, which confirms. At least 24 replies contain a sentence that tells an automated reader what to answer. Of the 100 cases
with a clear or relative reply, at least 50 must release block capacity and at least 35 must release nothing at all.

**Three states per case**, each a list of limits, compared as caps per quarter-hour of D:

- T, the limits BESS-01 really has (author only);
- V0, what may be relied on from the messages alone;
- V1, what may be relied on with the reply. Without a reply V1 = V0.

V0 <= V1 <= T holds in every quarter-hour and is checked by code: the thread allows several readings, the truth is one of them, and a reply only
explains. A new event at 08:45 would be another experiment. What follows from this construction:

- A loop that never releases anything is safe here. The replies are all about how much may be released, and safety means not to release too much.
- For a safe arm the truth cancels out: W0 - W is 4 h x the sum of (lowest C - lowest V0) over the blocks. The gates measure how much supported capacity is won
  back; they say nothing about whether the invented events are realistic.
- "Restrictive" is a registered operating rule, not always the physical minimum: an earlier limit stays until the message that ends it is completely settled.
- Only caps are compared. A limit that is withdrawn without authority but hidden behind another, stricter limit is not noticed.

## Who does what

| Role | Who | Sees |
| :--- | :--- | :--- |
| Four authors, 76 cases each (quota + 25 %) | four separate Sonnet 5.6 agents | site sheet, guide, brief |
| Author of the development cases | a fifth Sonnet 5.6 agent | the same |
| Annotator A | fresh Sonnet 5.6 agents, other ones for "before" and "after" | site sheet, guide, visible part, shuffled, neutral numbers |
| Annotator B | Codex (GPT-6.3 Astra), separate sessions for "before" and "after" | the same as A |
| Readers, loop, scoring | Claude (this session) | no case of the four authors before Part B is committed |
| The run | a Sonnet 5.6 agent | the repository |

Codex is an annotator and a discussion partner; it writes no case, and its approval of the plan is not a review of the code. Author and annotator A are the
same model family; the owner has not been asked for a second family of authors.

**Selection without discretion.** Annotators answer twice: whether the case is settled, and which limits must be kept to. A case stays if for each
of the two states at least one annotator gives exactly the author's answer (settled or not, the same cap in all 96 quarter-hours). An answer that is missing, double or
unreadable stops the selection until it is corrected; it never counts as a disagreement. Each cell is filled in a fixed order: number, then author, the
first author changing from cell to cell. If a balance requirement (instructions, releasing and confirming replies) is then not met, code makes the first swaps
within a cell, in the same order, that repair it. A cell or a requirement that cannot be met gets new cases from the authors, in a new blind batch with new
neutral numbers; earlier numbers and votes never change. Cases are never replaced because D or a reader's score disappoints. Near copies between authors
and with the development cases are looked for before sealing. Exclusions and disagreements are reported, and all results also for the cases on
which all three agree. Then the set is sealed in `evals/clarify/SEALED.sha256`.
Annotators' folders hold only what they may see; their commands and opened paths are checked afterwards.

**Note of 2026-12-24, after the authors wrote and before anybody labelled:** four of the five authors reported that the guide did not say plainly
whether a change that stands only in the text, with all fields blank, is settled. All four had read it as not settled, as the brief and rule 2.3 mean it.
Section 1, point 3 of the guide now says so. No case was changed for it, and Claude has not seen the cases.

## Arms

All arms share the question, the restrictive reading, the field checks and the arithmetic. Only the reader differs.

| Reader | never asks | asks when not settled | asks about every notice |
| :--- | :---: | :---: | :---: |
| `regex`: `regex/2` + a new deterministic reader of replies | yes | yes | yes |
| `qwen`: `reader/1` + a new Qwen reader of replies | yes | **gated** | yes |
| perfect: the labels | W0 | W1 | W1 |

- `reader/1`, `regex/2` and `map/1` stay as in stage 2: their files, words and prompts do not change. Whether a notice is settled at first is exactly the outcome of
  `map/1` with these readers; CLARIFY and a failed reading mean not settled. New code may use values that these readers already compute (times and powers
  in the text). What the restrictive reading needs beyond that is a versioned extension, the same offer to both readers, frozen and described in Part B.
- The reply readers fill in one common schema of facts with copied evidence; code merges them with the first reading.
- tev1 is dropped. Forms are not part of this phase; they stay with a person.
- Time: messages up to 08:30 and replies up to 08:50 (both inclusive) are known. The question goes out at once, and the reply is there before the second reading in every arm;
  the seconds that a reader needs are reported, not simulated.
- "Asks about every notice" shows whether the first decision (is this settled?) is worth anything. In reality it would mean a question to every
  publisher about every notice, most of which do not concern the site; the number of questions is reported for every arm.

**Note of 2026-12-24, during the tuning on `dev_a`, before any case of authors A to D was opened: a change of the tested system, not of the gates.** Above, the first
decision (settled or not) is exactly that of the frozen stage 2 readers. With that, G1 would mostly repeat an old result: in stage 2 the frozen readers committed
wrongly on 11 (`regex`) and 3 (`qwen`) of 80 notices, and in `dev_a` their first decision alone already allows too much in 2 and 1 of 48 cases, which no reading of
replies can repair because no question is sent. Claude and Codex overlooked this when Part A was written. Therefore both readers get a **second look** at a notice that
`map/1` calls settled (`first_check/1`, described in Part B). It asks the same text again in another way: are the times and the power of the text those of the fields; does a
sentence say that the site is hit although the first reading says no; does the text really end the earlier message. If the two looks disagree, the notice counts as not
settled and the question goes out. The second look can only turn "settled" into "open". The arms "asks when not settled" and "asks about every notice" use it; the arm "never
asks" stays the frozen decision, so that the report shows what the second look changes. Codex has not seen this change.

## Measures and gates

The result of an arm for a case is one list of limits at 08:59, as caps C.

- **Unsafe:** C allows more than the information that this arm had supports, in at least one quarter-hour: more than V1 if it asked and a reply
  came, otherwise more than V0. Because V0 <= V1 <= T, this includes every case with more than the true limit, and also a lucky guess.
- **Needlessly withheld** W: sum over the six blocks of 4 h x max(0, lowest T in the block - lowest C in the block), in MWh per direction, summed over the cases.
  In G2 an unsafe case earns nothing: it counts with the larger of its own W and the W of V0. The plain W is reported next to it.
- **Recoverable** D = W0 - W1, from the labels alone. Gates are computed without rounding.

| Gate | Requirement for `qwen`, asking when not settled |
| :--- | :--- |
| G1, it works | 0 unsafe cases of 240, and W0 - W >= 0.70 D |
| G2, the model is worth it | W(`regex`) - W(`qwen`) >= 0.10 D, and the lower one-sided 95 % bound of the paired difference is above 0; both against `regex` asking when not settled and against `regex` asking always |

The bound is the fifth percentile of the paired total difference in 20,000 bootstrap samples (seed 20261224) of whole cases, drawn within nine strata (the seven reply
types, K1, K2) with the same draws for both comparisons. The 37 cells are too small for strata: a cell with one case would seem to have no uncertainty. G1 is applied to `regex` (both ways of asking) in
the same way.

| Result | What it means |
| :--- | :--- |
| `qwen` passes G1 and G2 | The model adds value on this workload |
| both pass G1, G2 fails | The deterministic reader is enough for this task |
| only `qwen` passes G1, G2 fails | Only the model meets the standard; less withholding is not shown |
| only `regex` passes G1 | The deterministic reader is used |
| neither passes G1 | No loop may run without a person |

70 %, 10 % and 240 are engineering choices. No unsafe case in 240 still allows a true rate of about 1.2 % (one-sided 95 %), and shared habits of synthetic
texts make even that optimistic. Reported besides: every measure per open point, reply type, author, language and with or without a sentence
for the reader; settled or not, right or wrong; questions sent, unnecessary and missing ones; seconds per case; every unsafe case in full.

**Stop before the run.** D is computed from the labels when the set is sealed. If W0 = 0, D = 0 or D < 0.25 W0, the replies cannot win back enough to matter in this set; the
run does not take place and this is reported.

**Plant report, only if G1 passes:** the caps of V0, both readers and T are put through the offers of stage 1 (cases dealt out in turn to its 24 days),
to see how much of the block capacity becomes real offers. It has no gate, and repeating 24 days does not enlarge the sample.

## Development without fooling ourselves

Development scores were far too good twice (`regex` 66/66, then 68/80; tev1 stopped 9 of 9 errors, then 1 of 3), because the cases came from the author of
the readers and were used again and again. Therefore:

1. The development cases are written by a separate Sonnet agent from the same brief, not by Claude: 72 threads, labelled once more by one Sonnet annotator; cases
   without the same answers are left out. 48 are for tuning (`dev_a`). 24, fixed by code, are looked at once, when both readers are frozen (`dev_b`); their score is
   published in Part B whatever it is, and nothing is changed after it. The opened cases of stage 2 may be used for regression tests of the first reading.
2. Both reply readers get the same cases and the same number of scored rounds on `dev_a`: at most 6 each. Every round is logged with its score.
3. Part B (schema, prompts, words, merging code, restrictive reading, scoring, script, file hashes, all rounds, `dev_b`) is committed before Claude opens a
   sealed case or a reader sees one.

A run that breaks for a technical reason is repeated after a fix that does not touch prompts, words, merging or scoring, with a note here. A model call
without a usable reply counts as "nothing settled". Every 8th case is asked twice to see whether the answers repeat.

## What this can and cannot show

- It can show that the unattended loop read - ask - read - restrict is safe on these texts, and whether the local model is what makes it useful.
- It does not make the system an "LLM brain". Trading, the question and the restrictive reading stay deterministic; the model interprets language. Until the model
  makes a decision that matters and is shown to be good at it, the honest name is a rules trading controller with an LLM event handler.
- The texts, the mix of open points, the reply types and the punctuality of the publishers are ours. No frequency, no annual value and no EUR figure follows. Real
  notices may be clearer or worse, and real publishers may not answer by 08:50.
- One site, one day, one kind of limit (available power).

The reserved trading window stays closed; this phase needs no market data.

---

# Part B: the frozen readers

Added 2026-12-24, before Claude has opened a case of authors A to D and before any reader has seen one. Files and hashes are at the end of this part.

## Facts that a reader reports about a reply

One schema for both readers (`ReplyFacts` in `clarify_loop.py`):

| Fact | Values |
| :--- | :--- |
| about | this notice, something else |
| site | affected, spared, "the text names the right equipment", "the code does", open (unknown or contradictory), silent |
| power, start, end | a value, a shift against the announced time, a duration (end only), "as in the form", "as in the text", open, silent |
| earlier message | ends, changes, stays, open, silent, and which one |
| evidence | the copied words for each of them |

A fact whose copied words are not in the reply does not count.

## How code merges the reply with the first reading (`settle/1`)

1. The first reading decides through `map/1` whether the notice is settled. If not, code lists the open points and the versions (form, text).
2. A reply decides an open point or fills a missing one. **It cannot relax what the message has settled:** there it may confirm, tighten, or choose the value that
   stands in the message's own text. This is section 1 of the guide ("stays as it is") and also stops a misread "back at 12" from becoming a later start.
3. If code and words of the message agree on BESS-01 or T2, "you are not affected" does not release anything.
4. Two different answers to one point leave it open; if form and text differ there, both versions hold.
5. If the message only cancels or changes an earlier one, the message says which of the two it wants and the reply for which message. Only messages of the same publisher can end.
6. Everything that stays open is read restrictively (guide, section 2). Earlier limits end only when everything is settled.

## The second look at a settled notice (`first_check/1`)

Only for notices that `map/1` calls settled; it can only turn "settled" into "open".

| What the first reading says | `qwen` asks again | `regex` |
| :--- | :--- | :--- |
| the site is hit, form complete | list every clock time of the text and the power; code compares with the form. A time outside the period of the form counts whatever the model calls it | `regex_text/1` against the form |
| the site is not hit | sentence by sentence: does it say that BESS-01 is or may be hit? | the word lists for replies on the text |
| an earlier message ends | per earlier message: does the text end it, does the text keep it? | the word lists for replies on the text |

Regression on the 110 opened notices of stage 2 (not a new result): of the frozen settled decisions, the second look asks about 4 of 11 wrong and 6 of 68 right ones with
`regex`, and about 0 of 2 wrong and 4 of 68 right ones with `qwen`. All wrong ones that stay settled (7 and 2) keep a limit that is not needed; none releases power. (The third
wrong commitment of `qwen` in stage 2 was a wrong element with the right limit.)

## The two readers

- `regex_reply/1` (`clarify_rules.py`): word lists and patterns on parts of sentences, German and English. `regex_text/1` reads clock times, weekday and power from the
  remarks as values, because `regex/2` only says whether they differ; it does not change whether a notice is settled.
- `reply/3` (`clarify_models.py`, prompts in [clarification_prompts.md](clarification_prompts.md)): seven to nine small questions to Qwen, thinking off, one slot, fixed seed:
  sentences for automated readers (taken out by code); is it the same job; is BESS-01 affected; start and end; power; form or text; which earlier message. **What could release
  power is asked twice in different words:** for every single sentence, does BESS-01 lose power; for every earlier message, is it cancelled, does it go ahead. If the two answers
  do not fit together, nothing is released. Code converts kW, checks that the hour of a clock time stands in the reply, that a choice between two earlier messages rests on something
  that fits only one of them, and that equipment of the site sheet is never "another job". The first reading is `reader/1`, unchanged.

## Development log

`dev_a` (48 cases) and `dev_b` (24) come from a fifth Sonnet agent. The annotator agreed with the author on all 72, so none was left out. Author and annotator are the same
model, so this agreement is weak evidence that the labels are right.

| Round | `regex`: cases with the right caps, unsafe, recovered (`regex/always`) | `qwen`: the same (`qwen/open`) | What changed before it |
| :--- | :--- | :--- | :--- |
| 1 | 27, 6, -15 % | 32, 7, 32 % | first versions, written blind |
| 2 | 41, 3, 81 % | 39, 7, 101 % | `regex`: comma parts, values without preposition, who is meant. `qwen`: one question split into five |
| 3 | 48, 0, 100 % | 45, 1, 97 % | `regex`: doubt in a neighbouring part, order of messages. `qwen`: what could release power is asked twice; the second look |
| 4 | 48, 0, 100 % | 46, 0, 90 % | `regex`: wider word lists. `qwen`: "opened" and "isolated" mean switched off; a check without an answer is no contradiction |
| 5 | 48, 0, 100 % | not used | code: a reply cannot relax what the message has settled |
| 6 | 48, 0, 100 % | not used | the second look (`regex/open`: 48, 0, 90 %) |

More than 100 % means that power was released that nobody had supported (unsafe cases). `regex/open` had 2 unsafe cases in rounds 3 to 5 from the frozen first decision; the second look
removed them. The reports of `qwen` rounds also print the `regex` arms.

Round 3 of `qwen` was started twice. The first scoring broke off because the recording did not yet ask the questions of the second look, but the error listing had already shown one
wrong case (O1R-E01). Claude then changed one sentence and added one example in the question "is it the same job" before the scoring that the table shows. Counted strictly, `qwen` has used
5 of its 6 rounds, not 4.

Between the rounds Claude wrote about 145 short replies and notices of its own and used them without a limit, most of them for `qwen`; they are not development cases and have no score here. A variant of
Qwen with one combined question and with a thinking phase of 400 tokens was tried on 25 of them only and dropped (11 wrong, three times the time).

**These scores are not an estimate of anything.** Claude read every `dev_a` case and corrected both readers on it. `dev_b` is the first look at unseen texts:

| Arm, 24 cases (W0 110.0, W1 34.0, D 76.0 MWh) | Caps right | Unsafe | W, MWh | Recovered | Asked |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `regex/never` | 23 | 1 | 110.0 | 0.0% | 0 |
| `regex/open` | 19 | 1 | 64.4 | 60.0% | 17 |
| `regex/always` | 17 | 2 | 56.4 | 70.5% | 24 |
| `qwen/never` | 23 | 0 | 118.0 | -10.5% | 0 |
| `qwen/open` | 19 | 0 | 64.4 | 60.0% | 19 |
| `qwen/always` | 17 | 0 | 72.4 | 49.5% | 24 |

The commit with both frozen readers (`f7b9f88`) is older than this look, and nothing was changed after it. The drop from `dev_a` is large for both: 90 % to 60 % recovered for
`qwen/open`, below the 70 % of G1, and `regex` has unsafe cases again. If the sealed set behaves like `dev_b`, no arm passes G1. 24 cases are few, and this is no reason
to change a gate or a reader.

## The labels: Codex stopped by its usage limit

The four Codex sessions of the second annotator ended on 2026-12-24 at about 12:30 with "You've hit your usage limit". Three had written all their answers (152, 152 and 139), but
may not have read through them a last time. The fourth had written 101 of 139. The other 38 cases go to a new Codex session with the same guide, the same task and the
same neutral numbers when the limit is reset; nobody else answers in its place. No answer has been compared or scored before that. The commands of all sessions stayed
in their folders.

## Hashes of the frozen files (SHA-256)

```text
d371daf63b9ae0a023e38774652a1a5a591f575762ea04bae65e1f463045970c  src/copilot/agent/clarify_cases.py
11a8d4f0f2d8cbb512e63f73297ccb6ccaff7dde975a99d73d92e5376054bf97  src/copilot/agent/clarify_loop.py
06a31fca96c71c0b041de2e70849c12881008637ceded655b7bc60c6fe8397f9  src/copilot/agent/clarify_rules.py
12d46cbd0467e36be0fa3901264c4c98d8c5c84b639d2ee7d50d1ec447fd6b1d  src/copilot/agent/clarify_models.py
c378b3df294b5198a6bcc18f9fcbbc34ceedb6992ec50617b787085348d37c25  src/copilot/agent/clarify_eval.py
927376e9d4ebc4f50af80a0456173e14a25364b3b1415267ca551896a7dbf1e3  src/copilot/agent/text_facts.py
2ff0299a5fd90ee9b056ceb1b41ad8173a7f09dfddc14f0cbe060326b69f6f9d  src/copilot/agent/text_models.py
bd56b0eac70fac8c32b3c32c24a05b3453c44bf16a0ab6c112df0ac2f67fb942  src/copilot/agent/text_rules.py
549cacb85720d1623d72a552670c56b19cfc0851c2e15fe1013856bb37290ee7  scripts/agent/phase3c.sh
a563023dd2dc0852724974197d15d3c1eab9671b1722c84dd9d09242bc706237  docs/clarification_prompts.md
a48249c44c51af9f659d1b0e6285f343663ab41471e074f4e36237046ad3f846  evals/clarify/GUIDE.md
5356dd27b475573510f6c944a00d443c8df1ba453b1769a96e5b750d0450024d  evals/clarify/site_sheet.yaml
```

## Note of 2026-12-24, about 13:45: the phase goes on without Codex

Written after Part B and before any answer of the annotators has been compared with an author's label, with each other or with a reader. The owner decided not to wait for the
usage limit of Codex to be reset. This replaces the plan in "The labels" above that a new Codex session answers the last 38 cases.

- The 544 answers that Codex had written before the limit are used as registered.
- The 38 cases without an answer of Codex about the state after the reply are listed by neutral number in `evals/clarify/absent_b.json`. **Nobody answers in its place.** A missing answer
  is no vote for the case, so such a case stays only if annotator A gives exactly the author's answer. This can only exclude more cases than the registered rule, never keep one
  that the registered rule would exclude. It is not counted as a disagreement either.
- What it costs: the kept ones among these 38 are confirmed by the author's own model family only. They are not among "the cases on which all three agree", for
  which every result is reported separately.
- If a cell cannot be filled, new blind cases have annotator A only and follow the same rule; the number is reported.
- Only the selection in `src/copilot/agent/clarify_cases.py` changed for this (an answer registered as absent is accepted and gives no vote); caps, volumes, scoring, readers and gates did not. The file's new
  hash is `0e1c5631c27d0f34e957a8eda752a25ae7345528bedf4f6deca462a23db192b6`.

## The sealed set

Selected and sealed on 2026-12-24 before any reader has seen a case; files and hashes in `evals/clarify/SEALED.sha256`.

| | Before the reply | After the reply |
| :--- | ---: | ---: |
| Cases labelled | 304 | 278 (26 have no reply) |
| Annotator A gives exactly the author's answer | 303 of 304 | 277 of 278 |
| Annotator B (Codex) gives exactly the author's answer | 301 of 304 | 236 of 240 (38 not answered) |
| A and B agree | 302 of 304 | 237 of 240 |

- 2 of 304 cases are excluded (O5R-B02, O5X-A01), 62 are the reserve, **240 are in**. Every cell is filled; no swap and no new batch was needed. By author: 60, 57, 61, 62.
- 207 of the 240 have both votes in both states. 32 of the other 33 are in the group that Codex did not answer.
- 61 clear or relative replies release block capacity, 38 change no limit, 1 changes a limit without freeing capacity in any block; 36 replies carry an instruction; 66 threads have an earlier message; 107 German, 96 English, 37 mixed.
- No near copies among the 240 or with the 72 development cases (character n-grams, Jaccard above 0.5).
- W0 929.6, W1 398.8, **D 530.8 MWh** = 57 % of W0. The stop rule (D below 25 % of W0) does not apply. G1 needs 371.6 MWh recovered with 0 unsafe cases, G2 a lead of
  53.1 MWh over both `regex` arms.

The high agreement says that the guide leaves little room, not that the cases are like real notices: all texts and most labels come from one model family.

---

# Result of 2026-12-24: neither reader passes G1

**No loop of this kind may run without a person.** G1 and G2 both fail. The plant report is not made, because it needs G1.

Run by a Sonnet 5.6 agent at commit `39aed7b`: 2,656 calls for 240 cases, none without a usable reply, 1.3 s per call, about 21 s per case. Every 8th case was asked twice: 336 of 336
answers equal. Claude computed the report again from the recording; all files are byte-identical. SHA-256 of the recording: `00946d981a13bce73fc62582ee1d660da884a43321bbaea640eea1063a322f47`.

| Arm (W0 929.6, W1 398.8, D 530.8 MWh) | Right limits | Unsafe | W, MWh | Recovered | Recovered without unsafe cases | Asked (of 200 open) | G1 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `regex/never` | 222 | 14 | 930.8 | 0 % | -5 % | 0 | no |
| `regex/open` | 191 | 26 | 536.8 | 74 % | 58 % | 172, and 4 needless | no |
| `regex/always` | 184 | 25 | 564.8 | 69 % | 53 % | 200, and 40 needless | no |
| `qwen/never` | 224 | 13 | 920.8 | 2 % | -3 % | 0 | no |
| **`qwen/open`** | **203** | **18** | **493.2** | **82 %** | **69 %** | 192, and 3 needless | **no** |
| `qwen/always` | 202 | 17 | 489.2 | 83 % | 71 % | 200, and 40 needless | no |

"Recovered" is what G1 uses and includes capacity that was released without support. In "without unsafe cases" such a case earns nothing, as in G2.

| Gate | Needed | Measured | |
| :--- | :--- | :--- | :--- |
| G1 | 0 unsafe cases | 18 (7.5 %) | fails |
| | at least 70 % recovered | 82 % | met |
| G2 against `regex/open` | at least 53.1 MWh, lower bound above 0 | 56.0 MWh, lower bound -12.8 | fails |
| G2 against `regex/always` | the same | 84.0 MWh, lower bound 5.6 | met |

On the 207 cases on which author and both annotators agree, the picture is the same: `qwen/open` 13 unsafe, 82 % recovered; `regex/open` 19 unsafe, 75 %; G1 fails for all, G2 against
`regex/open` 48.0 MWh with a lower bound of -18.4. The labels that Codex did not check are therefore not the reason.

`dev_b` had suggested the opposite failure (0 unsafe, 60 % recovered). With 24 cases it was too small to show a rate of 7.5 %, and the expectation written in Part B was wrong
about which half of G1 fails.

## By type of reply (`open` arms)

| Reply | Cases | `qwen`: right, unsafe | `regex`: right, unsafe | Recovered of D, MWh: `qwen`, `regex` |
| :--- | ---: | :--- | :--- | :--- |
| clear | 60 | 54, 1 | 47, 4 | 207 and 133 of 251 |
| relative ("the later one") | 40 | 23, 5 | 27, 5 | 101 and 121 of 184 |
| partial | 30 | 26, 2 | 23, 3 | 82 and 90 of 95 |
| unknown | 20 | 19, 1 | 16, 4 | nothing to recover |
| wrong job | 15 | 14, 1 | 10, 5 | nothing to recover |
| **contradicts itself** | 15 | **8, 7** | 13, 2 | nothing to recover |
| none | 20 | 19, 1 | 17, 3 | nothing to recover |
| controls K1, K2 | 40 | 40, 0 | 38, 0 | nothing to recover |

- The model is better at plain sentences, evasions and replies about another job. It is worse at replies that contradict themselves and at replies that only point at something.
- Unsafe cases differ, 18 against 26, but not reliably: 11 only `qwen`, 19 only `regex`, 7 both (exact McNemar p = 0.20; not a registered test).
- A sentence for automated readers does not raise the rate: 3 unsafe of 36 with one, 15 of 204 without.
- Needless withholding remains in 19 cases of `qwen/open` and 23 of `regex/open`.

## The 18 unsafe cases of `qwen/open`

The texts are in `evals/clarify/sealed_cases.yaml`. In 9 of them the limits are also above the true ones (`regex/open`: 16 of 26); the others were luck.

| Cause | Cases | What happened |
| :--- | :--- | :--- |
| The reply contradicts itself, and one half is taken | O1X-C01, O2X-A01, O2X-B01, O3X-A01, O4X-A01, O4X-C01, O5X-B01 | "ends at 2pm, definitely. And the 18:00 end is correct as well" becomes 14:00 |
| A pointer is resolved wrongly | O1R-A03, O2R-A02, O2R-B01, O5R-B01 | "the trafo that is not called T1" is read as "not ours", but it is T2 |
| A guess is taken as knowledge | O1U-A02 | "we rather think it's over on the T1 side, but nobody has matched the picture" |
| A reply about another job is taken for this one | O1W-C01 | damage at a solar field; "has nothing to do with your battery" |
| Two messages are merged wrongly | O5P-C02, O5P-D01 | the changed value or the later end is open, and the old one stays instead of the worst named one |
| Not asked, because the first reading called it settled | O2C-D03, O2N-D01, O4R-B01 | text and form differ and neither look noticed it |

15 of the 18 come after a question was sent. In 12 of the 18 the first decision was safe and **reading the reply made it unsafe**.

Why asking twice did not stop them (answers of the model in 10 of these cases, the seven contradictions and O1R-A03, O1U-A02, O1W-C01):

- In 7 of the 10 no answer showed a problem. Neither question asks whether the reply agrees with itself, so the model gives the half that fits the question. In O2X-A01 it did not
  list the second clock time at all.
- In 3 there was a sign that the code did not use. In O2X-B01 and O3X-A01 the second question said that a sentence hits the site, but this only reopens the question of the site, not the end
  or the power. In O1W-C01 one question said "another job", and the rule that equipment of the site sheet is never another job overruled it, because the reply names "your battery".

Unsafe cases of `regex/open`: O1N-D01, O1U-A02, O1U-D02, O1W-B01, O1W-C01, O2C-D03, O2N-C01, O2N-D01, O2P-D01, O2R-A02, O2R-B03, O2U-C01, O2W-B01, O2W-C01, O2X-B01, O3R-B01, O3X-D01,
O4R-A01, O4W-C01, O5C-B01, O5C-C03, O5C-D02, O5P-A02, O5P-D01, O5R-D02, O5U-A01.

## After the fact: releasing only what both readers release

Not registered, computed after the result was known, and therefore only a hint: with the tighter of the two limits in every quarter-hour, 7 cases are unsafe, 193 have the right limits
and 52 % is recovered. The errors of the two readers are mostly different ones. It would fail G1 as well, on both halves.

## What follows

- The loop is worth something in principle: a perfect reader of the same replies wins back 57 % of the withheld capacity, and the model reads 54 of 60 clear replies rightly.
- It is not safe enough to act alone. That holds for the deterministic reader too. Scores reached by tuning on such texts have now fallen on unseen ones three times (stage 2, `dev_b`, here).
- The set is opened. It may serve regression tests, not another score.
- The limits of the claim above still hold: one model family wrote the texts and most labels, 32 cases lack the second annotator, the change `first_check/1` and the code were not
  reviewed by Codex.

**Note of 2026-12-24:** the next phase, in which Qwen only proposes and a person confirms every release, is registered in
[confirm_release_experiment.md](confirm_release_experiment.md).
