# LLM Agent for Battery Dispatch with Independent Safety Checks

**An AI agent that runs a grid battery: it reads the situation, picks a strategy, and explains why.**

A 1 MW / 2 MWh battery can earn money on three German electricity markets: two that pay it to stand ready to
stabilise the grid (FCR and aFRR) and the day-ahead energy market. Every day someone has to decide how to split the
battery between them before fixed deadlines.

This project puts a small language model, Qwen3.5-4B on a local 6 GB GPU, in that seat.

- **The model decides.** It looks at the facts, asks for a check, and picks one of a few prepared strategies.
- **Ordinary code does the maths.** An optimizer turns the strategy into a schedule. The model never predicts prices or
  writes code.
- **Safety is separate.** An independent validator can veto any offer or plan, and a rules-based fallback takes over if
  the model is late or inconsistent.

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

To add a power limit, describe it in a file and pass `--events limits.yaml`. This one leaves 0.6 MW from 10:00 to 14:00
(German time) on 2 April, and is known the evening before the decision:

```yaml
- source: site-ems
  dedupe_key: transformer-work
  version: 1
  asset_id: BESS-01
  available_at: "2026-03-31T18:00:00+02:00"
  effective_at: "2026-04-02T10:00:00+02:00"
  effective_until: "2026-04-02T14:00:00+02:00"
  payload: {kind: asset_status, available_mw: 0.6}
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

To let the rules advise Qwen, use `--brain rules+qwen` and start on the first day of a month.

Expect one to two and a half minutes per decision on an RTX 2060. Replies are recorded, so `--mode replay` repeats a run
exactly, without a GPU.

</details>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/architecture-rules-qwen-dark.png">
  <img src="docs/figures/architecture-rules-qwen.png" alt="How one trading decision is made. A snapshot of what is known goes to the Qwen model. The rules suggest a strategy to it at 08:30 and take over if its answer is late or invalid. Qwen asks planning tools for facts. An independent validator checks its reserve offers for the aFRR auction and its plan for the day-ahead market; the plan also needs an approval. The settled day feeds the next one. A notice reader was tested but is not connected.">
</picture>

The figure shows the system with `--brain rules+qwen`: **the rules are a tool of the agent.** At 08:30 they suggest a strategy.
Qwen may follow it, or choose another one if at least one earnings comparison favours it. The run can also use Qwen without
this advice (`--brain qwen`) or the rules without a model (`--brain rules`, the default of the command line).

The model answers in two short steps. First it **investigates**: it names its concern and up to two strategies to
compare. Then it **decides**, using only options the tools have evaluated. Every step is written to a tamper-evident log.

**One trading day**, all on the day before delivery:

| Time | What happens | Who |
| :--- | :--- | :--- |
| 08:00 | If a known power limit leaves the FCR share no valid schedule, cut the share | code |
| 08:30 | Look up the known power limits, then choose how much capacity to offer, and at what price | code, then LLM |
| 08:59 | Look up the limits again and validate the offers; if they fail, use the baseline offer, or none | code |
| 09:00 | Submit the aFRR offers | code |
| 10:00 | Receive the auction result | simulated exchange |
| 10:02 | Choose how full the battery should end the day | LLM |
| 10:05 | Build the schedule, validate it, approve it | code |
| until 12:00 | Plan again whenever a limit changes; if no valid plan exists, escalate to a person | code |
| 12:00 | Freeze the plan for the day-ahead market | code |

A **power limit** says that the battery may use only part of its power for some hours, for example during work on its
transformer. Limits are given to a run as exact data (`--events`). The system does not read them from messages; see
[below](#is-the-model-good-at-reading-text).

## Results

### Does it run reliably?

Yes. We ran 546 consecutive delivery days (January 2025 to June 2026) without supervision, and injected 36 faults.

| | Qwen with the rules' advice | Qwen, no advice |
| :--- | ---: | ---: |
| Decisions made by the model, not the fallback | 92.0 % | 97.7 % |
| Unsafe actions | **0** | **0** |
| Injected faults handled as specified | 36 of 36 | 36 of 36 |
| Market deadlines met | 100 % | 100 % |
| Days reproduced exactly from the recording | 546 of 546 | 546 of 546 |

The offer check and the power limits were added after the run without advice. Days without a limit are unchanged: all 546 days of the
rules brain and of the baseline, and 90 replayed days of the Qwen brain, give the same books as before.

### Can it handle a power limit?

Yes, if it knows about the limit before the offers go out at 09:00. We put 6 different limits on 24 days, each arriving
at different times:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/limits-dark.png">
  <img src="docs/figures/limits.png" alt="Stacked bars, 288 runs each. Limit known before 09:00: 262 approved plans, 26 escalated to a person. Known after 09:00: 22 approved plans, 266 escalated.">
</picture>

The 26 early escalations are days on which the FCR share, fixed at 08:00, no longer fits under the limit. Once
the offers are sent they can no longer be changed, so most late limits need a person. Another 288 runs in which the limit
was withdrawn all ended with an approved plan. No invalid plan was ever frozen.

Since that test, a limit known before 08:00 also cuts the FCR share. The same 144 combinations of limit and day then all ended with
an approved plan ([details](docs/confirm_release_experiment.md#result-of-stage-1-2026-12-26)).

Both tests used the rules' choices, not the Qwen brain ([details of the first](docs/text_events_experiment.md)).

### Does it earn more?

**No.** On its own, Qwen earns about the same as the baseline. With the rules' advice it earns as much as the rules, but we
could not show that it earns more than they do.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/cumulative-dark.png">
  <img src="docs/figures/cumulative.png" alt="Line chart from January 2025 to June 2026. The rules climb to 12,185 EUR above the baseline. Qwen with the rules' advice runs just above them and ends at 13,238 EUR. Qwen without advice stays close to the baseline and ends 411 EUR above.">
</picture>

| Who decides | Net per day | Compared with the baseline (95 % interval) |
| :--- | ---: | ---: |
| Baseline (`bess`: always the same strategy) | 493 EUR | |
| **Qwen, no advice** | **494 EUR** | +0.75 [-2.38, +3.53] |
| Rules only | 516 EUR | +22.32 [+15.28, +29.36] |
| **Qwen with the rules' advice** | **518 EUR** | +24.24 [+17.52, +31.24] |

**With advice,** Qwen is 1.93 EUR per day ahead of the rules, with an interval of [-0.59, +4.78]. That meets the target we set
before the run, to reach the rules, and no more:

- The lead comes from January to March 2025, when the rules had little history to work with. After that the two are level.
- One extra line in the rules, without any model, earned 519 EUR per day. We wrote it after seeing the first two months, so it
  proves nothing about the future, but it shows that the lead does not need an LLM.
- Qwen followed the advice on 398 days and departed on 61. On 87 days the rules took over: 69 inconsistent answers and 18
  injected timeouts. There were no unsafe actions.

**Without advice,** one likely reason for the weak result is our own safeguard. Qwen's first answer was often to carry
energy overnight, which paid off in 2025. The consistency check rejected many of those answers, and the repair step turned
121 of them back into the baseline strategy. In 90 of these cases a consistent carry option was available.

Before the long run with advice we tested its protocol on 72 recorded situations. It failed three of its four criteria,
mostly because Qwen filled in its answer wrongly, and 65 of the 72 decisions just repeated the advice
([details and results](docs/rules_qwen_experiment.md)).

### Is the model good at reading text?

It reads better than simple rules, but not safely enough to act alone. Every test set here was sealed before any run.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/reading-dark.png">
  <img src="docs/figures/reading.png" alt="Stacked bars. Outage notices, 40: rules 27 right and 13 asked a person; Qwen 31 right, 1 asked, 8 unsafe; tev1 34 right, 5 asked, 1 unsafe. Operator notes, 18: rules 7 right and 11 asked; Qwen 13 right and 5 asked.">
</picture>

When the rules are unsure they ask a human, so all 13 of their notice errors were harmless. Of Qwen's 9 notice errors, 8
were unsafe: it missed a limit or acted when it should not have. That is why code checks every model answer.

Three later tests asked whether Qwen could help turn messages into power limits. All three failed, so **none of this is
connected to the system**:

| Test | Qwen | Improved rules | Needed |
| :--- | :--- | :--- | :--- |
| Read a notice (80 clear ones, 30 unclear) | 54 of 80 right, 2 wrong actions | 68 of 80 right, 11 wrong actions | 60 of 80, 8 more than the rules, 0 wrong actions |
| Ask the sender, then read the reply (240 cases) | 18 unsafe, 82 % of the possible capacity recovered | 26 unsafe, 74 % | 0 unsafe, at least 70 %, and a clear lead over the rules |
| Hold every possible limit, let Qwen propose which to release (240 new cases) | 69.97 % of the releasable capacity rightly proposed, 13 of 87 proposals wrong | 59.5 %, 17 of 74 wrong | at least 70 % and a clear lead over the rules; 0 unsafe holds, but there was 1 |

In the first test tev1, a second small model, checked Qwen's answers. In the second, replies that contradict themselves
were the hardest: Qwen took one half as the answer in 7 of 15. In the third, a person was meant to confirm each release.
The test ended before that step, so nobody has tried it with a real person. Details:
[reading notices](docs/text_events_experiment.md), [asking the sender](docs/clarification_experiment.md),
[proposing a release](docs/confirm_release_experiment.md).

### Keep in mind

- The 546 days are **development data**. They show how the system behaves, not what it would earn in future.
- The exchange and the approvals are simulated in the long run.
- In the 546-day run the faults test stopping safely, not recovery: on days with a power limit that version escalated and
  submitted no day-ahead plan. Planning under a limit came later and has not been run with the Qwen brain.
- The messages in the three later reading tests were written by a language model. Real ones may be clearer or worse.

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
