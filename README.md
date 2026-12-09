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

The replay loop, the decision nodes, the local model and the evaluation have not been built yet.

## Setup

```bash
uv sync --locked
uv run pytest -q                 # synthetic data only, no downloads
```

The checks against real data need the artifacts that the pinned bess commands write: `data/`, `models/` and
`results/`. Point `BESS_ARTIFACT_ROOT` at the directory that holds them:

```bash
BESS_ARTIFACT_ROOT=/path/to/bess/checkout uv run pytest -q -m local_data
```

Market data, models and results are never committed.

## License

MIT. The files in `configs/bess/` are unmodified copies from bess-da-arbitrage (MIT).
