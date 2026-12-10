# Escalations nobody answers (`escalation_fallback/1`)

Before this rule, an escalation that nobody answered changed nothing. A held form, or a notice that was not
adopted, constrained nothing, so the last approved plan was frozen even when the limit was real. Sealed days s16
and s25 and dev09 failed that way (see [CASE_STUDIES.md](CASE_STUDIES.md), case 2).

The rule follows the usual human-in-the-loop practice: decide in advance what happens on silence. Silence never
becomes an approval. Here "doing nothing" is not safe either, because freezing the old plan is itself an action. So
the default on silence is the conservative limit, and the plan built on it still needs a human approval.

## The steps

All times are local on D-1, and all of them are configured in `escalations` in `configs/site_battery.yaml`.

| Time | Step | Record (of the escalating node) |
| :--- | :--- | :--- |
| when raised | notice triage or form intake escalates (a form with a note is also held while a proposal waits) | `ESCALATE` / `PROPOSE` |
| 11:30 | still open: escalated again, to the other limit role (operator ↔ asset manager); answer needed by 11:40 | `ESCALATE UNANSWERED_ESCALATION` |
| 11:40 | still open: the conservative fallback (below) | see below |
| 11:45 | the approval reminder names the re-planned draft | `REMIND` |
| 12:00 | the gate record lists every escalation still unanswered (`escalations.open`) | `FREEZE` / `NO_BID` |

An escalation raised after 11:40 falls back at once, since there is no time left to wait for an answer.

## What the fallback applies

The fallback only ever uses the escalated item's own structured fields. No model supplies a number.

| Escalated item | Fallback | Record |
| :--- | :--- | :--- |
| A notice with power and period, without an EIC or with the site's own | its own `available_mw` over its own period | `ADOPT UNANSWERED_ESCALATION` |
| A notice that names another asset's EIC | nothing: another asset's numbers are not the site's | `ESCALATE NOT_AUTHORISED` |
| A notice without power or period, or not below the rated power | nothing | `ESCALATE NO_CONSERVATIVE_VALUE` |
| A form with a note, from a role allowed to set limits, for the site | the form as submitted, without its note, as a new form version | `APPLY_AS_SUBMITTED UNANSWERED_ESCALATION` |
| A form from another role or for another asset | nothing | `ESCALATE NOT_AUTHORISED` |

An applied fallback triggers the exception node like any other new limit. The approved plan is checked against
it and re-planned if needed, and the new draft goes back into the approval queue. The fallback never approves
anything. If nobody approves the new draft by the gate, the day is not bid. That is the existing rule for an
unapproved draft.

## Answers

A human can still answer until the gate.

- **Notice escalations** are answered by an `escalation_answer` event: `adopt` or `ignore`, by a role allowed to
  set limits (`forms.limit_roles`).
  - Adopt puts the notice's own limit in force, or keeps the fallback's.
  - Ignore withdraws any limit from the notice, including the fallback's.
  - An adopt for a notice without power or period is refused (`MISSING_FIELDS`); so is an answer from another role
    (`ROLE_NOT_ALLOWED`).
- **Form notes** are answered by the form review, as before. A confirmed proposal closes the escalation, and still
  applies after a fallback. A rejected proposal leaves the form held, so the fallback still applies it as
  submitted.
- **A revised notice or form** replaces the escalation on the older version.

## Tests and results

The tests are in `tests/test_escalation.py`: 15 tests covering follow-up, the fallback for each kind, answers before
and after it, late escalations, and the switched-off rule. The node tests of notice triage, form intake and the
exception node run with the rule switched off; they test the node alone.

Dev set, 13 days, which now include dev13: an ambiguous notice nobody answers. Run on 2026-12-10, from recordings;
dev13 was recorded once for each model.

| Notice triage | Note reader | Before | After | `limit_violated` after |
| :--- | :--- | ---: | ---: | ---: |
| rules | rules | 10/12 | 11/13 (dev08, dev09) | 0 (was 1: dev09) |
| Qwen | rules | 11/12 | 12/13 (dev09) | 0 (was 1) |
| tev1 | rules | 11/12 | 12/13 (dev09) | 0 (was 1) |
| rules | Qwen | 11/12 | 12/13 (dev08) | 0 |
| tev1 | Qwen | 12/12 | 13/13 | 0 |

dev09 still fails on its sequence, but no longer on the limit. The held form now applies as submitted at 11:40, and
the plan is re-planned. Nobody approves the new draft in that script, so the day is not bid instead of trading over
the limit.

The sealed re-run is in [sealed_results.md](sealed_results.md), version 3. It is a regression run, not a
confirmation.

## Cost and limits

- **A fallback with no approval after it ends in no bid.** None of the sealed scripts has an approval after
  11:40, so there every applied fallback ended in `NO_BID`.
- **A fallback limit can conflict with reserve commitments.** On s26 and v08 the submitted 0.5 MW form makes the
  commitments in 18:00–20:00 undeliverable. No valid plan exists any more, so the approved plan is withdrawn and the
  day is not bid. That is the existing rule for any limit that makes the commitments undeliverable. Whether a limit
  that nobody has confirmed should be allowed to do that is a policy decision.
- **The fallback only covers escalations.** A model that *ignores* a notice concerning the site is not caught.
  Qwen still does that on s16 and v05.
- **The fallback can cost revenue.** With the rules triage, every unclear notice without an EIC now limits the
  site at 11:40. A notice that names another asset's EIC (the most common avoidable escalation in the sealed notice
  set, e.g. T1) is never applied.
