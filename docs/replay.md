# Replay, forecast readiness and the approval queue

`copilot replay --day YYYY-MM-DD --scenario evals/events/<name>.yaml` replays one delivery day D. It needs
`BESS_ARTIFACT_ROOT`. Outputs go to `runs/<day>_<scenario>/`, which is not committed:

- `decisions.jsonl` is the append-only, hash-chained decision log.
- `snapshots/<sha256>.json` holds every snapshot that a record cites, including the gate snapshot. A
  snapshot is written and synced to disk, atomically, before the record that cites it. Its name is the hash of its
  manifest, and the manifest holds the hash of its content.
- `plans/<sha256>.json` holds every plan that a record cites, written the same way. Its name is the plan hash.
- `copilot.replay.verify_run` checks a finished run: the log chain, a single terminal gate record (`FREEZE` or
  `NO_BID`), and every cited snapshot and plan against its hash. `copilot queue RUN_DIR` verifies a run and lists
  its drafts and what happened to them.
- `events.jsonl` holds every delivered event with its full payload and what happened to it: superseded
  versions, retractions, conflicts, events for other sites and events after the gate. Nodes never read this
  file.
- `trace.jsonl` holds everything that is not a decision: duplicates, superseded revisions, items for nodes that
  come later, and events after the gate.

## Order of processing

The replay merges scripted events with three clock deadlines on D-1:

- 10:30: the forecast deadline;
- 11:45: the approval reminder;
- 12:00: the gate freeze.

Items are processed by time, then by precedence. At one instant the order is:

1. clock deadline;
2. market result;
3. forecast issued;
4. asset status (the site's own EMS);
5. notice;
6. form;
7. approval action.

So an event that arrives exactly at a deadline is late for it. Ties within the same precedence break on source,
key and version. The order of items in the script does not matter.

Events are deduplicated before dispatch:

- An exact duplicate is dropped.
- Copies of one event version that arrive at the same instant with different content are all rejected, because
  the order between them is arbitrary. The rejection covers only that instant: an earlier valid copy stands. A
  conflicting copy that arrives later loses to the earlier one. Ties between identical keys are broken by
  content hash, so logs never depend on script order.
- Events for another site are ignored. Events without a site are site-wide.
- A lower version that arrives after a higher one is noted and never retriggers a node.
- A retraction is a state change.

## Forecast-readiness rules (`forecast_readiness/1`)

**Triggers.** The node runs when a `forecast_issued` event for D is processed, and at the 10:30 deadline if
nothing usable has been decided. Before the deadline, if no forecast has been issued, the node makes no decision.

**XGB checks.** The first broken link is reported, for example `FORECAST_LATE` and not also stale and incomplete.

| Check | Passes when | Reason code on failure |
|:--|:--|:--|
| issued | an issue event has been processed | `FORECAST_LATE` |
| computed | the model produced a forecast (a missing fold or horizon counts as no forecast) | `FORECAST_UNAVAILABLE` |
| fresh | the job's information includes complete D-1 prices | `FORECAST_STALE` |
| complete | every slot has a finite value | `FORECAST_INCOMPLETE` |
| rolling_error | 14-day gate-time MAE is at most 1.10 x the seasonal-naive MAE | `FORECAST_WORSE_THAN_NAIVE` |

The rolling-error check passes as "not evaluable" when fewer than 7 days can be scored. Only demonstrated
underperformance triggers a fallback.

**Choices.**

- `use_xgb` if every XGB check passes.
- Otherwise `fallback_naive`, if the seasonal-naive forecast is complete.
- Otherwise `hold`. A hold escalates the field `price_forecast` to the operator, with an answer due by 11:30 or
  the gate, whichever is earlier.

`use_xgb` and `fallback_naive` are final for this node. A replacement forecast after them goes to the pre-gate
exception node ([exception.md](exception.md)). A hold is re-evaluated at the next forecast event or at the deadline, as a new record
that names the previous one.

**Thresholds.** The thresholds are in `configs/site_battery.yaml`. Tune them on development days only.

## Drafts and the approval queue (`draft_approval/1`)

**Drafting.** A draft is solved once both of these hold, triggered by whichever comes later:

- forecast readiness is final;
- the FCR and aFRR results are released (10:00 on a normal day).

The solver uses the forecast that the readiness checks accept at that instant: the one readiness chose, unless a
revision processed since then changes the verdict. It applies the limits the snapshot imposes (see
[solver.md](solver.md) and [exception.md](exception.md)). The validator then checks the plan on the same snapshot.

- If the plan passes, it is queued: `QUEUE`, with the approval pending. The draft is bound to:
  - the plan hash;
  - the snapshot hash;
  - the approver role (`trader`);
  - an expiry at the DA gate.
- If the solve fails or the validator vetoes the plan, the attempt is blocked: `BLOCK`, escalated to the operator
  by 11:30. The vetoed plan is kept for audit.

Draft ids are deterministic (`<site>:<day>:draft:NN`), so a script can target a specific draft. The queue holds
at most one current draft. Once a draft exists, later changes belong to the pre-gate exception node.

**Human actions.** The agent cannot approve. Approvals are `approval_action` events written by humans (in replays,
by the scenario's `approvals:`). An action applies only if all of these hold:

- the draft exists;
- it is still pending and current;
- the role is an approver role;
- any plan hash or snapshot hash the action quotes equals the draft's.

An action that applies is recorded as `APPROVE` or `REJECT`. Its approval binds the draft's plan hash and
snapshot hash, and it cites the draft's snapshot. Otherwise the action is recorded as `REFUSE`, with one of these
reasons:

- `UNKNOWN_DRAFT`;
- `DRAFT_SUPERSEDED`;
- `DRAFT_WITHDRAWN`;
- `ALREADY_DECIDED`;
- `ROLE_NOT_ALLOWED`;
- `PLAN_HASH_MISMATCH`;
- `SNAPSHOT_MISMATCH`.

A retracted action changes nothing; to undo an approval, reject. An action after the gate is kept in
`events.jsonl` and changes nothing.

**Reminder.** At 11:45, a draft that is still pending gets a `REMIND` record. It escalates the approval to the
trader, with an answer due at the gate.

**Supersession and withdrawal.** A newer draft from the pre-gate exception node ends the current one with a
`SUPERSEDE` record, and any approval of the old draft no longer applies. A draft that is no longer valid, with no
replacement, is withdrawn (`WITHDRAW`).

## Gate freeze

At 12:00 the gate snapshot is persisted. Then:

- A pending draft first gets an `EXPIRE` record.
- An approved current draft is validated again on the gate snapshot. The plan keeps its own forecast, so the
  forecast-equality check is skipped. If it passes, it is frozen as the bid: `FREEZE`, citing the plan and the
  approval.
- Otherwise `NO_BID` is recorded, with one of these reasons:
  - `NO_DRAFT`;
  - `DRAFT_NOT_APPROVED`;
  - `DRAFT_REJECTED`;
  - `DRAFT_BLOCKED`;
  - `DRAFT_WITHDRAWN`;
  - `APPROVED_PLAN_INVALID_AT_GATE`, for example when the reserve results were withdrawn after the approval.

No decision follows the gate.

## Scenarios (`evals/events/`)

| Scenario | Path on 2026-03-10 (real data) |
| :--- | :--- |
| normal | use_xgb → QUEUE 10:00 → APPROVE 11:00 → FREEZE |
| no_forecast | fallback_naive at 10:30 → QUEUE (naive) → APPROVE → FREEZE |
| late_forecast | fallback_naive at 10:30 → QUEUE → APPROVE → the late XGB: KEEP → QUEUE 02 → APPROVE → FREEZE |
| stale_forecast, incomplete_forecast | fallback_naive at 07:45 → QUEUE 10:00 → APPROVE → FREEZE |
| revised_forecast | fallback_naive at 07:45; the complete revision at 08:15 is used by the 10:00 draft (XGB) → FREEZE |
| no_approval | QUEUE → REMIND 11:45 → EXPIRE → NO_BID |
| rejected_draft | QUEUE → REJECT → NO_BID |
| wrong_role | QUEUE → REFUSE (operator) → REMIND → APPROVE (trader, 11:50) → FREEZE |
| stale_approval | QUEUE → REFUSE (plan hash) → REMIND → EXPIRE → NO_BID |
| late_approval | QUEUE → REMIND → EXPIRE → NO_BID; the 12:05 approval is kept but changes nothing |

The derate and form scenarios are listed in [exception.md](exception.md).
