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
