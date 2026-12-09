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

The solver, the validator, approvals, the other nodes, the local models and the evaluation have not been built
yet.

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
```

Market data, models and results are never committed.

## License

MIT. The files in `configs/bess/` are unmodified copies from bess-da-arbitrage (MIT).
