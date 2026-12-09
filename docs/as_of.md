# As-of snapshots: what the agent may see, and when

The replay clock injects `as_of`. Nothing reads the wall clock. A snapshot describes delivery day D at an instant
at or before the day-ahead (DA) gate of D. Every input is cut at its own release time. The snapshot types forbid
unknown fields, so only whitelisted fields leave `copilot.snapshot`.

Times below are local times (Europe/Berlin) on D-1.

| Input | Visible from | Source in bess 8bcfb47 | Fields exposed |
|:--|:--|:--|:--|
| DA prices of past days | publication of each day, 13:00 on the day before it | `MarketData.known_at(as_of, "13:00")` | none directly; feed the forecaster, hashed in the manifest |
| XGB price forecast of D | once a `forecast_issued` event for D has been processed; computed on the information set at the job's `run_at` | `gate_forecaster(profile, ForwardFoldXGB.load(path), qh_start).predict(D, info, res)` | `delivery_start_utc`, `forecast_eur_mwh` (empty for missing slots), issue time, information time, last published day, D-1 completeness |
| Seasonal-naive forecast of D (fallback) | always, on the information set at `as_of` | `SeasonalNaive().predict(D, info, res)` (D-7, else D-14, D-21) | same as above |
| Forecast quality | always | both forecasters re-run at the gate of each of the last 14 published days | scored days, mean daily MAE of each (EUR/MWh) |
| FCR results of D | when the replay processes the release event (default 08:30) | `FCRPrices.load(path).df`, first tender | block, `price_eur_mw` (EUR/MW per 4 h block) |
| aFRR results of D | when the replay processes the release event (default 10:00) | `data/afrr/afrr_capacity_de.parquet` | direction, block, min/avg/marginal (EUR/MW/h) |
| FCR share of the candidate plan | FCR results | `results/<run>/plans/rl_fqi.parquet` | `fcr_share` per block |
| Accepted aFRR MW of the candidate plan | aFRR results | same | `afrr_pos_mw`, `afrr_neg_mw` per block |
| Notices and operator forms | each event's `available_at` | synthetic events | the latest version of each fact |

The snapshot never contains any of the following:

- the plan's stage-two schedule (`p_plan_mw`, `e_plan`);
- settlement fields (`fcr_eur_q`, cash);
- realised DA prices of D or any later day;
- activation data.

Snapshots are built from the events the replay has already processed, never from events later in the
processing order, even at the same timestamp. Fault directives in `forecast_issued` events (injected empty
slots) are applied by the snapshot and never shown to nodes.

Both the forecast and the backtest check the training window of the model. bess picks the forward-fold model by
the year after the last known price day, not by the delivery day. The model must have been trained only on days
published by its information instant:

- For the forecast of D, that instant is the job's `run_at`. A model that fails this check is refused.
- For a backtest day X, that instant is X's gate. Days that fail the check are skipped.

The last training day of each fold comes from the model file.

Only released commitment fields are read from the plan. An unreleased aFRR field cannot affect a snapshot, even
when it is malformed.

## Why not `forecast_day()`

`bess.forecasting.predict.forecast_day` has three problems for this use:

- It fixes the information cut at the 12:00 gate.
- It attaches realised prices when they exist.
- It resolves configs relative to the bess checkout.

The snapshot calls the same forecaster on the information set at `as_of` instead. On real data, the 08:00 and 12:00
snapshots reproduce `forecast_day()` exactly on three days, including both 2026 clock-change days (92 and 100
quarter hours). `tests/test_bess_local.py` checks this.

## Known limitations

- **Publication time is an assumption.** The cached price files do not record publication vintages. bess uses a
  conservative 13:00 publication time, and we keep it. Therefore no new DA price information arrives between
  11:10 and 12:00. In the derate scenario, only the event store changes the snapshot between those two times.
- **FCR tender timestamps are not trusted.** In `data/fcr/tenders.parquet`, most 2025-2026 FCR gate closures
  convert to 06:00 or 07:00 local time, not 08:00. On six days in November 2026, the allocation deadline falls
  before the gate. Release times therefore come from configuration (08:30), and the tender table is not read.
- **The aFRR release time is a modelling assumption.** The published results carry no timestamp. bess plans with
  10:00, and we use the same.
- **Commitments are replay fixtures.** They come from the bess candidate plan, under bess's assumptions: full FCR
  fill, and aFRR accepted when the bid is at or below the marginal price. They are not audited as learned bids.
- **The bess package cannot find its own configs.** When bess is installed as a git dependency, `REPO_ROOT`
  points into the virtual environment. The market registry and the forecaster profile are therefore vendored
  in `configs/bess/` and passed explicitly.
