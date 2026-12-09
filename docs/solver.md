# Draft solver and independent validator

## Solver (`copilot.solver`)

bess plans a delivery day in two stages (`bess.planning.run_plan`):

1. At the reserve gates, one MILP chooses the FCR share and the aFRR offers.
2. At the DA gate, a second MILP re-solves the day-ahead schedule with the FCR share and the accepted aFRR MW
   fixed.

`solve_plan` is the second stage. Every input comes from the as-of snapshot:

| Input | Snapshot field | Visible from |
| :--- | :--- | :--- |
| Price forecast (XGB or seasonal naive, whichever the readiness node chose) | `forecast` / `naive` | Forecast issued |
| FCR share per block (of P_VL = P / 1.25) | `commitments.fcr_share` | FCR results, D-1 08:30 |
| Accepted aFRR MW per direction and block | `commitments.afrr_*_mw` | aFRR results, D-1 10:00 |
| Stored energy at the start of D | `targets.e_start_mwh` | Always before the gate (the end level of D-1's plan) |
| Day-end level | `targets.e_end_mwh` | FCR gate, D-1 08:00 (set by the plan's RL layer) |

The problem is assembled from bess's own building blocks: `LinearProgram`, `add_battery`, `DayAheadMarket`,
`FCRMarket` (split, PQ band of the day plus the 0.125 h planning margin) and `AFRRMarket`. It does not call
`solve_schedule`, so asset and operator limits can be added as extra rows:

- available power per slot; committed reserve occupies part of it;
- stored-energy bounds;
- a daily cycle cap.

With no limits, the problem is exactly bess's. bess's fallback for rounding at a binding energy limit, which
scales the committed MW by (1 - 1e-6), is kept and marked as `reserves_relaxed`.

**Outcomes.**

| Status | Meaning |
| :--- | :--- |
| `optimal` | A plan. |
| `timeout` | The time limit was hit, even if HiGHS had an incumbent. Unsolved is not the same as infeasible. |
| `infeasible` | No schedule satisfies the constraints. |
| `commitment_undeliverable` | The committed reserve alone exceeds the available power in some slot. Checked before solving. |
| `no_forecast` | The chosen forecast is missing or incomplete. |
| `reserves_pending` | A reserve result has not been released yet. |
| `no_targets` | The start level or the day-end level is not visible. |

**The plan (`copilot.plan.Plan`).** A plan holds:

- the powers per slot, with the forecast price each was optimised against;
- the stored-energy path;
- the commitments, the start and end levels, and the limits it was solved with;
- the forecast-valued day-ahead objective. Reserve pay is a constant once the commitments are fixed, so it is
  left out.

Its hash covers all of that. It does not include the snapshot, so the same schedule kept on a newer snapshot
keeps its plan hash. An approval binds both the plan hash and the snapshot hash. Solve time is not hashed.

## Validator (`copilot.validator`)

`validate_plan(plan, snapshot, battery, rules)` rebuilds the plan from its powers and returns one check per rule.
Any failed check vetoes the plan. The rules are listed in the module docstring.

| Check | What it compares |
| :--- | :--- |
| `day_slots` | The slots are exactly those of the local delivery day (23, 24 or 25 hours). |
| `forecast_matches_snapshot` | The prices are the snapshot's rows of the plan's forecast source. |
| `reserves_match_commitments` | The commitments equal the snapshot's released commitments. |
| `start_level`, `end_level` | The start and day-end levels equal the snapshot's targets. |
| `energy_path` | The stored energy, recomputed from the powers, equals the plan's path. |
| `power_bounds`, `no_simultaneous` | Each power is within [0, available], and no slot both charges and discharges. |
| `energy_bounds` | The battery's SoC range, plus operator limits. |
| `cycle_limit` | Stored charge and discharge are both computed; the limit applies on the battery's basis, and an operator cap on its own basis. |
| `reserve_power` | Trade plus committed FCR and aFRR stays within the available power. |
| `reserve_energy` | FCR band (PQ v1.04/1.05 0.25 h, v1.06 1/3 h from 2026-10-07) and the aFRR 60-minute energy, at both ends of every slot. |
| `objective` | The forecast-valued objective, recomputed. |

**Independence.** The validator does not import the solver, `bess.milp`, `bess.core.markets`, `bess.planning` or
scipy, and two tests enforce this: one reads the imports from the source, the other loads the module in a fresh
interpreter. It reads the battery from the vendored YAML as plain numbers. It restates the reserve rules in its own
settings instead of taking bess's constants: the FCR power factor, the band hours by PQ version, and the aFRR
energy hours. The delivery slots and FCR blocks come from the local calendar via `zoneinfo`. It checks the hard PQ
band, not the solver's planning margin.

**Limits.** In step A the snapshot carries no limit events. The validator derives limits from the snapshot itself
(`derive_limits`) rather than trusting the plan's, so asset-status events and accepted forms (step C) are checked
the same way.

## Golden check

`copilot golden --start ... --end ...` (needs `BESS_ARTIFACT_ROOT`) does the following for each day of bess's
candidate plan (`rl_fqi`):

1. Builds the snapshot at the DA gate, with the forecast issued at the FCR gate.
2. Solves the day.
3. Compares the schedule with bess's.
4. Validates both plans.

A day agrees when:

- the solve succeeds;
- both plans pass the validator;
- the schedules are equal (within 1e-6 MW), or our forecast-valued objective is at least bess's.

Result on 2024-01-01 .. 2026-11-22 (1057 days, 333 with FCR):

- All 1057 days agree.
- 1054 days have identical schedules. Every solve took under 0.1 s.
- No day needed the relaxed commitments.
- The validator passed both plans on every day.

The three days that differ:

| Day | Ours (EUR) | bess (EUR) | Why |
| :--- | ---: | ---: | :--- |
| 2025-10-05 | 1.543118 | 1.543118 | Two optimal schedules (difference 4e-7 EUR). |
| 2025-11-24 | 42.02 | 41.72 | bess kept its stage-one schedule, because every offer was accepted and nothing was floored. That schedule is feasible but not optimal for stage two. Why stage one stopped short (time limit or gap) was not checked. |
| 2025-11-26 | 142.16 | 140.59 | Same as 2025-11-24. |

`tests/test_bess_local.py` runs seven of these days, including the DST days, the first day of the v1.06 band, an
hourly day and the two kinds of difference.
