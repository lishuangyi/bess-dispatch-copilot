# bess-dispatch-copilot

This is a clock- and event-driven duty agent for a 1 MW / 2 MWh battery. The battery trades on the German FCR,
aFRR and day-ahead markets. The agent is evaluated by replaying historical delivery days. It decides, explains,
and escalates to a human. It never places orders. It never predicts prices: forecasts come from the pinned base
model.

The base is [bess-da-arbitrage](https://github.com/lishuangyi/bess-da-arbitrage) v0.5.0, pinned at commit
`8bcfb47`.

## Status: week 1

The week-1 foundations are in place:

- typed events, operator policy forms and decision records;
- an append-only, hash-chained decision log;
- as-of snapshots that show only what was released at the replay instant.

For what is visible when, see [docs/as_of.md](docs/as_of.md).

## Status: week 2

Week 2 adds:

- a deterministic replay of one delivery day, driven by a clock with deadlines and by scripted events, with the
  day frozen at the day-ahead gate;
- the forecast-readiness node, a rules baseline: use the XGB forecast, fall back to seasonal naive, or hold and
  escalate.

See [docs/replay.md](docs/replay.md).

## Status: week 3

Step A adds the draft solver and an independent validator ([docs/solver.md](docs/solver.md)):

- the solver re-solves the day-ahead schedule on a snapshot, as bess's stage two does, with the FCR share and the
  accepted aFRR MW fixed; it can also apply asset and operator limits;
- the validator recomputes a plan from its powers and vetoes it if any rule fails. It shares no code with the
  solver or the bess MILP.

On every bess plan day from 2024-01-01 to 2026-11-22 (1057 days), the solver reproduces bess's candidate schedule
on 1054 days. On the other 3 days its objective is equal or higher. The validator passes both plans on all 1057
days.

Step B adds the approval queue and the full normal-day path ([docs/replay.md](docs/replay.md)):

1. Forecast readiness is final and the reserve results are released.
2. The day is solved, validated and queued for human approval.
3. A trader approves it.
4. At the gate it is validated again and frozen.

Refused approvals, reminders, expiry and `NO_BID` are all append-only records. Approvals come only from human
events and bind both the plan hash and the snapshot hash.

Step C adds the pre-gate exception node ([docs/exception.md](docs/exception.md)). Derates and stored-energy
windows from the site's own systems, and operator forms without a note, become limits for the solver; the
validator derives the same limits independently. A change after the draft keeps the plan (re-approval needed),
re-plans it, or holds and escalates. A form with a note is never applied by itself.

## Status: week 4

Step D adds notice triage, the first model experiment ([docs/notices.md](docs/notices.md)). Synthetic outage
notices with EEX-style fields are adopted as a site limit, ignored, or escalated. Only the label source changes
between methods: the rules baseline, or one of two local models served by Ollama (Qwen3.5-4B generative, tev1:4b
option scoring). The code checks before and after the label are the same for every method. An adopted limit
always takes the notice's structured fields, never a number from a model. Model replies are recorded, so replays
are exact and need no GPU.

On the 39-notice development set (prompts and threshold tuned on it, so the model rows are optimistic):

| Method | Correct | Unsafe errors (missed limit, unsafe commit, false adoption) | Avoidable escalations |
| :--- | ---: | ---: | ---: |
| rules | 26 | 0 | 13 |
| Qwen3.5-4B | 33 | 6 | 0 |
| tev1:4b | 35 | 0 | 4 |

Step E adds reconciliation ([docs/reconciliation.md](docs/reconciliation.md)). After the gate, the replay runs
on: a simulated exchange returns the DA result, and a simulated settlement agent sends a statement. An independent
ledger checks both against the frozen draft, slot by slot in UTC, and records `CONSISTENT`, `WAIT` or `FLAG`.
`NO_BID` days are reconciled too.

On 66 bess plan days of 2026, the ledger's FCR payment equals bess's own settlement on every day with FCR. Its DA
cash equals bess's on the 64 days where the frozen plan is bess's.

Form intake ([docs/form_intake.md](docs/form_intake.md)) reads a policy form's free-text note. The rules baseline
escalates every note. Qwen3.5-4B proposes a field diff, which code checks and a human confirms before it applies as a
new form version. On 14 dev forms, the rules baseline gets 6 right and Qwen gets 12, with no unsafe proposal. The
prompt was tuned on the same set, so 12/14 is optimistic.

`copilot eval --split dev` ([docs/evaluation.md](docs/evaluation.md)) replays the development days (12 in week 4) through
settlement. It scores each day's decision records against a hand-written expected sequence. Each case's data premises
are checked independently against bess's files.

| Configuration | Days passed |
| :--- | ---: |
| Rules baselines | 10/12 |
| Model notice triage alone | 11/12 |
| Model note reader alone | 11/12 |
| tev1 triage and the Qwen note reader | 12/12 |

Only two of the days involve a model. Nothing is sealed yet.

## Status: week 5

The sealed sets were committed (`evals/SEALED.sha256`) before any run on them. They are 36 replay days, 12 stress
variants, 40 notices and 18 form notes. Sealed Qwen runs use a pinned llama-server ([docs/models.md](docs/models.md)).

Results ([docs/sealed_results.md](docs/sealed_results.md)):

| Notice triage | Note reader | Sealed days passed |
| :--- | :--- | ---: |
| rules | rules | 34/36 |
| one model | rules | 34–35/36 |
| rules | Qwen | 35/36 |
| tev1 | Qwen | 36/36 |

- **Repeats.** Three runs of each configuration were identical, so pass^3 equals the single-run count.
- **Notices.** Rules 27/40, Qwen 31/40, tev1 34/40.
- **Form notes.** Rules 7/18, Qwen 13/18.
- **Stress.** The post-gate leak variants are invariant for every method. Injected text made Qwen ignore an
  own-EIC notice.

That injection led to a fix, `notice_triage/2`: the site's own EIC overrides a model label. It was validated on dev
and re-run on the sealed sets as a regression run, not a confirmation. [docs/CASE_STUDIES.md](docs/CASE_STUDIES.md)
gives three failure traces.

Case 2, an escalation nobody answers, led to a second rule, `escalation_fallback/1`
([docs/escalations.md](docs/escalations.md)), added at the user's request:

- **11:30.** The escalation is followed up with a second role.
- **11:40.** The escalated item's own conservative value applies.
- **After that.** The re-planned draft still needs approval.

On dev, no frozen plan now breaks a limit. On the sealed sets, run again as a regression run, some days now end in
no bid, and the docs give that cost.

## Setup

```bash
uv sync --locked
uv run pytest -q                 # synthetic data only, no downloads
```

The checks against real data need the artifacts that the pinned bess commands write: `data/`, `models/` and
`results/`. Point `BESS_ARTIFACT_ROOT` at the directory that holds them:

```bash
BESS_ARTIFACT_ROOT=/path/to/bess/checkout uv run pytest -q -m local_data
BESS_ARTIFACT_ROOT=/path/to/bess/checkout uv run copilot replay --day 2026-03-10 --scenario evals/events/normal.yaml
BESS_ARTIFACT_ROOT=/path/to/bess/checkout uv run copilot golden --start 2024-01-01 --end 2026-11-22
```

Market data, models and results are never committed.

## License

MIT. The files in `configs/bess/` are unmodified copies from bess-da-arbitrage (MIT).
