# Replay and the forecast-readiness node

`copilot replay --day YYYY-MM-DD --scenario evals/events/<name>.yaml` replays one delivery day D. It needs
`BESS_ARTIFACT_ROOT`. Outputs go to `runs/<day>_<scenario>/`, which is not committed:

- `decisions.jsonl` is the append-only, hash-chained decision log.
- `snapshots/<sha256>.json` holds every snapshot that a record cites, including the gate snapshot. A
  snapshot is written and synced to disk, atomically, before the record that cites it. Its name is the hash of its manifest, and
  the manifest holds the hash of its content. `copilot.replay.verify_run` checks a finished run: the log chain, a single
  terminal gate-freeze record, and every cited snapshot.
- `events.jsonl` holds every delivered event with its full payload and what happened to it: superseded
  versions, retractions, conflicts, events for other sites and events after the gate. Nodes never read this
  file.
- `trace.jsonl` holds everything that is not a decision: duplicates, superseded revisions, items for nodes that
  come later, and events after the gate.

## Order of processing

The replay merges scripted events with three clock deadlines on D-1:

- 10:30: the forecast deadline;
- 11:45: the approval reminder (a no-op until week 3);
- 12:00: the gate freeze.

Items are processed by time, then by precedence. At one instant the order is:

1. clock deadline;
2. market result;
3. forecast issued;
4. notice;
5. form.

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
exception node (week 3). A hold is re-evaluated at the next forecast event or at the deadline, as a new record
that names the previous one.

**Thresholds.** The thresholds are in `configs/site_battery.yaml`. Tune them on development days only.

## Gate freeze

At 12:00 the gate snapshot is persisted. A `draft_approval` record then freezes the latest approved draft, or
records `NO_BID` when there is none. Until week 3 brings drafts and approvals, it is always `NO_BID`. No decision
follows the gate.
