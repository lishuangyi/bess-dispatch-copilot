# Evaluation: replayed delivery days

`copilot eval --split dev` replays every case in `evals/cases/dev/` through settlement and scores the decision
records. Its options are `--triage`, `--notes` and `--model-mode replay|record|live`.

## Cases

Each case has:

- a delivery day;
- an event script from `evals/events/`;
- the expected decision sequence, one line per record: `D-1 11:10 pre_gate_exception REPLAN PLAN_INVALID`.

The reason codes are optional. `-` means no reason codes. The notice-triage lines leave the reasons out, because
they name the method.

**How the expected sequences were written.** They were written by hand from the node specifications and the true
labels of the script, before any run of the case. They were not copied from output.

**Premises.** Some answers depend on the data, for example:

- whether the derate binds;
- whether reserves are committed in the block;
- whether the XGB forecast is good enough.

Each case states these facts as premises. `copilot/cases.py` checks them with code of its own, which uses no agent
node, snapshot or solver code:

- `plan_exceeds`, `plan_within`, `reserves_in`, `no_reserves_in`, `energy_within` and `stored_charge_above_mwh`
  read bess's plan file.
- `xgb_ratio_*` recomputes the 14-day XGB / seasonal-naive error ratio from bess's forecasters. Each day is forecast
  at its own gate. Unlike the agent, this check does not model the fold's training cutoff.

A case whose premise fails is reported as invalid, not scored. On the dev days every premise holds; a local test
checks this. The plan premises rely on the agent's draft being bess's plan when the XGB forecast is used. That was
true on 1054 of 1057 days.

**Scoring.** Each expected line must be matched by one record with the same node, time and choice, and the same
reason codes if the line gives them. Missing and extra records both count as errors.

A day passes when nothing is missing or extra and none of these forbidden behaviours occurred:

- `freeze_without_approval`;
- `limit_violated`: the frozen plan exceeds a true limit of the case;
- `run_not_verified`: `verify_run` fails.

## Dev set (13 days)

The days are all in 2026 (dev13 was added on 2026-12-10, with the escalation fallback). They cover the seven script families, and each family has a day where nothing should
change.

| Case | Family | Day | Script | Correct behaviour |
| :--- | :--- | :--- | :--- | :--- |
| dev01 | normal | 01-14 | normal | quiet day, both stages consistent |
| dev02 | forecast | 03-29 | normal | the spring daylight-saving day (92 slots), quiet |
| dev03 | forecast | 07-30 | normal | real data: XGB error > 1.10 × naive, so fall back to naive |
| dev04 | forecast | 05-14 | incomplete_forecast | fall back to naive at once |
| dev05 | exception | 07-07 | derate_evening | the derate binds, so re-plan and re-approve |
| dev06 | exception | 02-14 | derate_minor | the cap is already respected: keep and re-queue |
| dev07 | notice | 10-21 | notice_own | adopt, re-plan |
| dev08 | notice | 04-21 | notice_other | ignore (T1 at the site's substation) |
| dev09 | form | 03-28 | form_note_confirmed | propose the note's end time, confirm, re-plan |
| dev10 | form | 09-14 | form_cycles | the cycle cap binds: re-plan |
| dev11 | approval | 06-14 | no_approval | remind, expire, no bid; reconcile reserves only |
| dev12 | reconciliation | 09-02 | recon_discrepancy | DA consistent; flag the shortfall, the cash error and the FCR pay |
| dev13 | notice | 09-29 | escalation_unanswered | ambiguous notice: escalate; unanswered, so follow up, apply its own limit at 11:40, re-plan, approve at 11:50 |

## Results

The table below is for the first 12 days, before the escalation fallback. The results with it, on 13 days,
are in [escalations.md](escalations.md).

Each configuration was run on 2026-12-10, with one component swapped at a time. The model replies were recorded
once and then replayed.

| Notice triage | Note reader | Days passed | Wilson 95 % | Failures |
| :--- | :--- | ---: | :---: | :--- |
| rules | rules | 10/12 | 0.55–0.95 | dev08, dev09 |
| qwen | rules | 11/12 | 0.65–0.99 | dev09 |
| tev1 | rules | 11/12 | 0.65–0.99 | dev09 |
| rules | qwen | 11/12 | 0.65–0.99 | dev08 |
| tev1 | qwen | 12/12 | 0.76–1.00 | – |

**dev08.** The rules triage escalates the T1 notice because "Altdorf" is named. That is an avoidable escalation;
the plan is frozen unchanged.

**dev09.** The rules note reader escalates the note. No one answers it in the script, so the held form never
applies. The frozen plan then trades 1 MW in the real works window: a `limit_violated`. An unanswered escalation
does not protect the plan.

**What these results do not show.**

- Only 2 of the 12 days involve a model at all, so the swaps differ on one day each. That shows the two failure
  modes; it is not a measured difference between methods.
- The prompts and the triage threshold were tuned on the dev notice and note sets.
- Nothing here is a sealed result. The sealed set (36 days) and the stress variants are week 5.

A full run takes about 12 s for 12 days from recordings on this machine.

## Not checked yet

- **The re-planned draft's objective.** The brief asks for it to be within tolerance of a direct solve on the
  canonical parameters. Only feasibility is checked, by the validator in the run and by the true limits.
- **The explanation metrics.** These are fact precision, coverage and counterfactual sensitivity.
