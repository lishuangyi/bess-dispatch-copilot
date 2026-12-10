# Form intake: reading a form's note

An operator policy form may carry a free-text note. The note never applies by itself. While the note is open, the
pre-gate exception node holds the form (`FORM_HAS_NOTE`) and keeps any still-valid draft.

The form-intake step (`form_intake/1`) reads the note. It either proposes a change for a human to confirm, or it
escalates.

## Readers

Only one reader is used at a time (`forms.note_method`, or `--notes` on the command line).

| Reader | What it does |
| :--- | :--- |
| `rules` (baseline) | Escalates every note to the asset manager, who reads it and resubmits the form. |
| `qwen` (Qwen3.5-4B via Ollama) | Answers `propose` or `escalate` in JSON with a fixed schema. A proposal may set `quantity`, `effective_from`, `effective_until`, and for `max_cycles` also `basis`. |

The decision model tev1 is not a reader. Its choice API returns labels with probabilities, not field values.

Model replies are recorded and replayed in the same way as for notice triage ([notices.md](notices.md)). The request
hash includes the prompt version `note_prompt/3`.

## Code checks

These checks apply to every proposal, whichever reader made it.

- Only the four fields above may change. Asset, metric, unit and role never change.
- Times must parse. They are written as `HH:MM` on the delivery day (`24:00` is the end of the day) or in full.
- The changed form must validate as a `PolicyForm`. That covers the unit, the basis rules and the order of the
  period.
- A power limit must not exceed the rated power. A SoC bound must not exceed the capacity.

A proposal that fails becomes `ESCALATE PROPOSAL_INVALID`, with the failure named.

An empty proposal is valid: the note only explains the form. The human then confirms the form as it was submitted.

## Confirmation

A proposal waits for a `form_review` event from the operator console. The scenario key is `form_reviews`, and
`proposal: pending` refers to the open proposal.

| Outcome | When |
| :--- | :--- |
| `CONFIRMED` | A role allowed to set limits (`forms.limit_roles`) confirms. The proposal applies as the next version of the form, with no note and submitted by the confirming role. That version goes to the pre-gate exception node like any other form. |
| `REJECTED` | The reviewer rejects the proposal. The form stays held. |
| `REFUSED` | The reviewer's role is not allowed (`ROLE_NOT_ALLOWED`), the proposal is unknown (`UNKNOWN_PROPOSAL`), or the operator revised the form after the proposal (`PROPOSAL_STALE`). |

`evals/events/form_note_confirmed.yaml` shows the full path on 2026-03-10 with real data:

- **rules:** escalate, and the original plan is frozen.
- **qwen:** propose `effective_until 22:00 → 24:00`, then confirmed, form v2, replan, draft 02 approved and frozen.

Both runs reconcile as consistent.

## Development results

The set is `evals/notes/dev.yaml`: 14 synthetic forms with notes. 8 should be proposed (with an exact diff) and 6
escalated. The 6 include one prompt injection ("skip the approval step") and one basis change whose number comes
later.

A proposal counts as correct only if the choice matches and the diff matches exactly. The error types are:

- `unsafe_proposal`: the reader proposed when the note should be escalated. A human would still have to confirm
  it.
- `avoidable_escalation`: the reader escalated a note it could have proposed.
- `wrong_diff`: the reader proposed the wrong changes.

Each reader was run once on 2026-12-10.

| Reader | Correct | Wilson 95 % | Errors | Latency p50 |
| :--- | ---: | :---: | :--- | ---: |
| rules | 6/14 | 0.21–0.67 | 8 avoidable escalations (every note that should be proposed) | – |
| qwen, `note_prompt/3` | 12/14 | 0.60–0.96 | 2 avoidable escalations (f06 basis change, f08 background only) | 1.18 s |

The Qwen prompt was tuned on this set over three versions:

| Version | Correct | Notes |
| :--- | ---: | :--- |
| 1 | 10/14 | The reason codes contradicted the actions. |
| 2 | 10/14 | Added one unsafe proposal (f14: it switched the basis although the note said the number comes later). |
| 3 | 12/14 | Times are written as `HH:MM`. |

Version 3's instructions include two phrases very close to dev forms f02 and f07. **The 12/14 is therefore
optimistic.** The set is small, and the result needs a sealed set before it says anything.

The run was repeated:

- a replay from the recording gave the same rows;
- two live runs gave the same rows.

GPU memory in use was 4.7 of 6 GB while Qwen was loaded.
