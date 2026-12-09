# Pre-gate exception node and limits

## Limits (`copilot.limits`, and independently `copilot.validator.derive_limits`)

Two kinds of input limit a draft:

- **Asset status** (`asset_status` events) comes from the site's own EMS or SCADA. It is structured and trusted.
  Third-party outage notices are different: they go through notice triage (week 4) first. An asset status can
  set:
  - `available_mw`, which caps charge and discharge;
  - `e_min_mwh` / `e_max_mwh`, which bound the stored energy at the end of each slot.

  The limits apply to every slot that overlaps the event's effective interval. A retraction removes them.
- **Operator policy forms** apply by code, never by a model, and only when:
  - the form is for this site;
  - it comes from an allowed role (`forms.limit_roles`: asset manager, operator);
  - it carries no note.

  The metrics map as follows:
  - `available_power` (MW) is a cap;
  - `soc_min` / `soc_max` (MWh) are stored-energy bounds over the form's interval;
  - `max_cycles` is a daily cap on `stored_charge` or `discharge`.

  Anything else is an issue to escalate:
  - `FORM_HAS_NOTE`: a note is never applied by itself (brief 3.4; reading notes comes in week 4);
  - `FORM_ROLE_NOT_ALLOWED`;
  - `FORM_OTHER_ASSET`;
  - `FORM_BASIS_UNSUPPORTED`.

Several limits on one slot combine to the tightest. The solver adds them as rows (see [solver.md](solver.md)).
Committed reserve occupies part of the available power: `p_dis + c+ + y P <= cap`. If the committed reserve alone
exceeds a cap, the commitment is undeliverable and no plan is attempted.

The validator derives the same limits with its own code, without importing `copilot.limits`. A test checks that
the two derivations agree on a set of mixed events.

## Rules (`pre_gate_exception/1`)

**Triggers.** Each of these must concern delivery day D:

- an asset status of the site;
- an operator form;
- a forecast revision, or a late forecast, after forecast readiness was final.

Before the first draft, a change is deferred: the first solve sees it. After a block or a withdrawal, a change
triggers a new drafting attempt.

**Inputs.** Everything is computed on the snapshot at the trigger:

| Input | What it is |
| :--- | :--- |
| keep | The current draft's plan, checked again by the validator against the limits the validator derives. The plan keeps its own forecast. |
| candidate | A fresh solve with the limits, on the forecast the readiness checks accept now (XGB if it passes them, else seasonal naive), validated. |
| free | The same solve without the limits. The difference to the candidate is the cost of the limits on the same snapshot (brief 3.6). |
| issues | Forms that cannot apply by themselves. |

**Rules.**

| Situation | Choice | What happens to the draft |
| :--- | :--- | :--- |
| Issues | `HOLD` | Escalated to the asset manager by 11:30. The current draft stays if it is still valid, and is withdrawn otherwise. |
| Current plan valid; candidate gains more than `min_uplift_eur` (25 EUR, placeholder to be locked on development days) | `REPLAN` | The new plan supersedes the draft and is queued. |
| Current plan valid otherwise | `KEEP` | The same plan, with the same plan hash, is queued on the new snapshot. It needs approval again, because the snapshot changed (brief 3.7). A rejected draft stays rejected. |
| Current plan invalid; candidate valid | `REPLAN` | The new plan supersedes the draft and is queued. |
| Current plan invalid; no valid candidate | `HOLD` | Escalated. The draft is withdrawn (`WITHDRAW`). The reason is one of: commitment undeliverable, timeout, infeasible, validator veto, no forecast. |

Each record lists:

- the options it evaluated, with the validator checks;
- the first failing check of the current plan, with its slot;
- the limit sources;
- the candidate's objective, the current plan's value on the same forecast, the threshold and the cost of the
  limits.

The explanation renders these as claims. Example from 2026-03-10 (real data, `derate_evening`):

> Replan: the current plan fails power_bounds on the new snapshot (9 slot(s), first slot 80: power outside
> [0, available]). Plan plan:a76afcdbf43efcc3 is queued as draft BESS-01:2026-03-10:draft:02; it needs approval
> before 2026-03-09T11:00:00Z. The limits cost 12.75 EUR of forecast-valued revenue (re-solved on the same
> snapshot without them).

## Scenarios on 2026-03-10 (real data)

On this day the bess plan sells most of the battery's power as aFRR capacity in blocks 0 to 4, and block 5
(20:00–24:00) holds no reserve.

| Scenario | Event | Path |
| :--- | :--- | :--- |
| derate_evening | 0.6 MW, 20:00–24:00, at 11:10 | REPLAN (power_bounds; limits cost 12.75 EUR) → draft 02 approved → FREEZE |
| derate_commitment | 0.6 MW, 16:00–20:00 (block 4 holds 0.776 MW of positive aFRR) | HOLD (commitment undeliverable) → WITHDRAW → NO_BID |
| derate_minor | e_max 1.5 MWh, 20:00–24:00, already respected | KEEP → draft 02 (same plan hash) approved → FREEZE |
| derate_early | 0.6 MW, 20:00–24:00, at 09:30 | deferred; the first draft respects it → FREEZE |
| derate_retracted | the evening derate, retracted at 11:25 | REPLAN → approved → KEEP (re-planning would gain 12.75 EUR, below 25) → draft 03 approved → FREEZE |
| form_cycles | max 1.0 cycle (stored charge) | REPLAN → draft 02 approved → FREEZE |
| form_with_note | the same form with an instruction-like note | HOLD (FORM_HAS_NOTE); the approved draft stays → FREEZE |
| late_forecast | XGB arrives at 10:45, after the naive draft | KEEP (the XGB plan gains less than 25 EUR) → draft 02 approved → FREEZE |
