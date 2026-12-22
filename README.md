# bess-dispatch-copilot

**An AI agent that runs a grid battery: it reads the situation, picks a strategy, and explains why.**

A 1 MW / 2 MWh battery can earn money on three German electricity markets: two that pay it to stand ready to
stabilise the grid (FCR and aFRR) and the day-ahead energy market. Every day someone has to decide how to split the
battery between them before fixed deadlines.

This project puts a small language model, Qwen3.5-4B on a local 6 GB GPU, in that seat.

- **The model decides.** It looks at the facts, asks for a check, and picks one of a few prepared strategies.
- **Ordinary code does the maths.** An optimizer turns the strategy into a schedule. The model never predicts prices or
  writes code.
- **Safety is separate.** An independent validator can veto any plan, and a rules-based fallback takes over if the model
  is late or inconsistent.

It is a research project. Everything runs on **replayed historical days**: it places no real orders. The goal is a
working, traceable LLM-driven system, not a higher profit than existing methods.

## Quick start

**You need** Linux or WSL, [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/getting-started/installation/).
uv installs Python 3.12 and all packages.

```bash
git clone https://github.com/lishuangyi/bess-dispatch-copilot.git
cd bess-dispatch-copilot
uv sync --locked
uv run pytest -q          # synthetic data: no downloads, no GPU
```

What else you need depends on what you want to run:

| I want to... | Market data | GPU and model |
| :--- | :---: | :---: |
| run the tests | no | no |
| replay a day with rules | yes | no |
| let the LLM decide | yes | yes, about 4 GB of GPU memory |

<details>
<summary><b>Replay a real day with rules</b></summary>

The market data comes from the base project,
[bess-da-arbitrage](https://github.com/lishuangyi/bess-da-arbitrage). Check out its commit `8bcfb47`, set it up, and build
its data and models as its README describes. Then point this project at it:

```bash
export BESS_ARTIFACT_ROOT=/path/to/bess-da-arbitrage
export BESS_PYTHON=$BESS_ARTIFACT_ROOT/.venv/bin/python

# one day, from forecast check to settlement
uv run copilot replay --day 2026-03-10 --scenario evals/events/normal.yaml

# three days of the full system, with the rules brain
uv run python -m copilot.agent.run --start 2026-04-01 --end 2026-04-03 --brain rules --out results/demo
```

</details>

<details>
<summary><b>Let the LLM decide</b></summary>

1. Build llama.cpp and prepare the model file. [docs/models.md](docs/models.md) gives the exact versions.
2. Start the server:

   ```bash
   llama-server -m qwen3.5-4b-q4_k_m-text.gguf -a qwen3.5-4b-text -c 12288 -ngl 99 \
     -np 1 -nocb --no-cache-prompt --cache-reuse 0 --cache-ram 0 -s 0 \
     --reasoning auto --host 127.0.0.1 --port 8081
   ```

3. Run the system with the Qwen brain, after setting the two variables from the section above:

   ```bash
   uv run python -m copilot.agent.run --start 2026-04-01 --end 2026-04-03 \
     --info-time 08:30 --brain qwen --out results/demo-qwen
   ```

Expect one to two and a half minutes per decision on an RTX 2060. Replies are recorded, so `--mode replay` repeats a run
exactly, without a GPU.

</details>

## How it works

![Inputs pass through an as-of snapshot to the LLM brain, which asks plant tools for facts. Its decision goes through a validator and an approval step to the market gates, then to a settlement ledger that feeds the next day. A rules fallback replaces late or invalid answers.](docs/figures/architecture.png)

The model answers in two short steps. First it **investigates**: it names its concern and up to two strategies to
compare. Then it **decides**, using only options the tools have evaluated. Every step is written to a tamper-evident log.

**One trading day**, all on the day before delivery:

| Time | What happens | Who |
| :--- | :--- | :--- |
| 08:30 | Choose how much capacity to offer, and at what price | LLM |
| 09:00 | Submit the aFRR offers | code |
| 10:00 | Receive the auction result | simulated exchange |
| 10:02 | Choose how full the battery should end the day | LLM |
| 10:05 | Build the schedule, validate it, approve it | code |
| 12:00 | Freeze the plan for the day-ahead market | code |

## Results

### Does it run reliably?

Yes. We ran 546 consecutive delivery days (January 2025 to June 2026) without supervision, and injected 36 faults.

| | Qwen brain |
| :--- | ---: |
| Decisions made by the model, not the fallback | 97.7 % |
| Unsafe actions | **0** |
| Injected faults handled as specified | 36 of 36 |
| Market deadlines met | 100 % |
| Days reproduced exactly from the recording | 546 of 546 |

### Does it earn more?

**No.** It earns about the same as the baseline, and simple rules do better.

![Line chart from January 2025 to June 2026. The rules brain climbs to about 12,200 EUR above the bess baseline, while the Qwen brain stays close to it and ends 411 EUR above.](docs/figures/cumulative.png)

| Who decides | Net per day | Compared with the baseline (95 % interval) |
| :--- | ---: | ---: |
| Baseline (`bess`: always the same strategy) | 493 EUR | |
| **Qwen brain** | **494 EUR** | +0.75 [-2.38, +3.53] |
| Rules brain | 516 EUR | +22.32 [+15.28, +29.36] |

One likely reason is our own safeguard. Qwen's first answer was often to carry energy overnight, which paid off in 2025.
The consistency check rejected many of those answers, and the repair step turned 121 of them back into the baseline
strategy. In 90 of these cases a consistent carry option was available. Testing this is the next planned experiment.

### Is the model good at reading text?

Better than rules, but not always safely. These test sets were sealed before any run.

![Bar chart. Outage notices: rules 27 of 40 correct, Qwen 31, tev1 34. Operator form notes: rules 7 of 18, Qwen 13.](docs/figures/sealed.png)

When the rules are unsure they ask a human, so all 13 of their notice errors were harmless. Of Qwen's 9 notice errors, 8
were unsafe: it missed a limit or acted when it should not have. That is why code checks every model answer.

### Keep in mind

- The 546 days are **development data**. They show how the system behaves, not what it would earn in future.
- The exchange and the approvals are simulated in the long run.
- The faults test stopping safely, not recovery: on days with a power limit the system escalated and submitted no
  day-ahead plan.

Full method and caveats: [docs/brain_system.md](docs/brain_system.md) and
[docs/sealed_results.md](docs/sealed_results.md).

## Find your way around

| Path | What is inside |
| :--- | :--- |
| `src/copilot/agent/` | the LLM brain, the rules brain and the orchestrator |
| `src/copilot/` | snapshots, solver, validator, approvals, settlement |
| `scripts/agent/` | plant tools and the long-run launcher |
| `evals/` | development and sealed test cases |
| `docs/` | design and results of every experiment, including the failed ones |

Good places to start: [the LLM-brain system](docs/brain_system.md), [three failure case studies](docs/CASE_STUDIES.md) and
the [build history](docs/milestones.md).

## License

MIT. The files in `configs/bess/` are unmodified copies from bess-da-arbitrage (MIT). Market data, models and raw
results are not part of this repository.
