# Reconciliation

After the DA gate, the replay runs on through the simulated DA result and settlement. The reconciliation node checks
both against the frozen draft with its own ledger. Use `--until gate` to stop at the gate.

## The simulated world (`copilot/world.py`)

This module plays the exchange and the settlement agent. It is outside the duty agent, and nothing it reads reaches
a pre-gate snapshot.

**DA result.** By default it is published at D-1 13:00.

- The frozen bid (net MW per slot) is filled at the realised clearing prices of D.
- A `NO_BID` day has no awards.
- A scenario can inject a partial fill (`da_result.fill`) or a wrong reported price (`da_result.price_error`).
- A scenario can also delay the result (`at`) or omit it.

**Settlement statement.** By default it arrives on D+1 at 10:00.

- **Day-ahead slots:** awarded energy, delivered energy, clearing price and cash.
- **Reserve lines:** FCR MW (share × P_VL) and accepted aFRR MW per block.
- **Capacity payments:** bess's own daily settlement of its plan (`rl_fqi_daily.parquet`).
- **Injections:** a delivery shortfall, a cash error, an FCR payment delta, a delay, or an omitted statement.

## The node (`reconciliation/1`)

**Triggers.**

- The DA result or the statement arrives.
- A deadline passes: DA result by D-1 13:30, statement by D+1 12:00. A missing input then records `WAIT`, and data
  that arrives later is reconciled on arrival.

**Late snapshot.** The node sees a late snapshot (`copilot/late_snapshot.py`), separate from the pre-gate
snapshots. It holds:

- the frozen bid;
- D's clearing prices once published;
- the reserve commitments and FCR results;
- the latest DA result and statement.

**Ledger.** The ledger is the node's own arithmetic. It shares no code with the simulator or the bess backtest; a
test checks its imports. Slots are matched by their UTC start.

| Stage | Check | Reason code if it fails |
| :--- | :--- | :--- |
| both | slots line up with the bid | `SLOTS_MISALIGNED` |
| both | nothing awarded on a `NO_BID` day | `NO_BID_AWARD` |
| both | award (or settled energy) = bid (or the DA award) | `AWARD_MISMATCH` |
| both | price = published clearing price | `PRICE_MISMATCH` |
| settlement | cash = price × awarded energy | `CASH_MISMATCH` |
| settlement | delivered = awarded | `DELIVERY_SHORTFALL` |
| settlement | FCR MW = share × P_VL, aFRR MW = accepted MW, per block | `RESERVE_MISMATCH` |
| settlement | FCR pay = Σ share × P_VL × block price | `FCR_PAY_MISMATCH` |

The node chooses one of three outcomes:

- `CONSISTENT` when every check passes;
- `FLAG` when a check fails. It escalates the failed checks to the asset manager;
- `WAIT` when the data is missing.

Two things are deliberately left unchecked:

- **The forecast price.** A forecast that differs from the clearing price is normal.
- **The aFRR capacity payment.** It is pay-as-bid at bess's own bid prices, which the agent never sees, so it is
  reported but not recomputed.

## Check against bess

The independent ledger was compared with bess's own daily settlement of its plan. The sample was every fifth bess
plan day of 2026, 66 days, run on 2026-12-10 with `evals/events/normal.yaml`:

| Item | Result |
| :--- | :--- |
| Reconciliation outcome | all 66 days `CONSISTENT` at both stages |
| FCR pay | equal to bess on all 23 days with FCR (to 1e-14 EUR) |
| DA cash | equal to bess on 64 days (largest gap below 1e-6 EUR) |

The other 2 DA days, 2026-07-30 and 2026-08-09, are days where forecast readiness fell back to the seasonal-naive
forecast, so the frozen plan is not bess's. The ledger values the plan that was actually frozen:

| Day | Frozen plan's DA cash | bess's DA cash |
| :--- | ---: | ---: |
| 2026-07-30 | 55.12 EUR | 53.97 EUR |
| 2026-08-09 | 156.71 EUR | 159.48 EUR |

Two days are not evidence about the fallback either way.

`tests/test_bess_local.py` repeats the check on four days, including both daylight-saving transition days.
