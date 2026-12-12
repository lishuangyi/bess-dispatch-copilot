# Where the agent stands after experiments 1 to 5, and what comes next (2026-12-11)

Discussed with Codex (thread 01a2662e-e442-7fd0-bce3-623ddd29ac64). The owner's rule: the agent is the project's main
plan; learners and rules can only be tools, comparators or the floor.

## Results so far (development periods; the trading test 2026-07-01 to 11-22 is sealed)

| Exp | Decision | Agent vs bess (EUR/day) | Best non-agent | Doc |
| :--- | :--- | ---: | :--- | :--- |
| 1 | day-end storage level | +4.70 | rule +2.13 | `brain_experiment.md` |
| 2 | intraday trades above the floor | oracle 0.00 | none: no room | `intraday_experiment.md` |
| 3 | aFRR capacity quotes (5-shift menu) | +2.23 | learner +15.76 | `bidding_experiment.md` |
| 4 | same, learner as a tool | +10.38 (−5.38 vs learner) | learner | `bidding_tool_experiment.md` |
| 5 | learner on 2025 / 2026 Q1 | n/a | learner +2.86 / +3.57, not robust | `learner_bids_experiment.md` |

Hindsight headroom exists (aFRR quotes: +59 EUR/day), but nothing tested so far, agent or not, predicts it at gate
time from public tabular data.

## Diagnosis

- **Information.** The agent's brief is tabular data a learner also sees. An agent can only win where it reads or
  checks something a tabular model cannot.
- **Agent design.** Each day was one call with a fixed table. The model could not test a proposal, see a check and
  revise. Anthropic's guidance (below) puts ground truth from the environment and tool checks at the centre.
- **Model.** Qwen3.5-4B produced valid output every day but weak judgement (needless cuts of the tool's quotes).
  Model size has not been isolated as the cause.
- **Decision.** Routine aFRR quoting is close to unpredictable beyond bess's quantile model; a further run of it
  has low priority.

## Agent architecture to build (Anthropic: workflows with a bounded agent, tools, journal)

- A deterministic gate workflow (clock, floor, validator, approvals) around one bounded agent. bess is the solver
  and the default plan; the agent decides whether to keep it, propose a change, or escalate.
- Three typed tools: `query_asof` (time-stamped evidence as of the gate), `compare_plans` (bess MILP feasibility and
  scenario P&L of a proposal against the default, with acceptance estimates and their uncertainty),
  `backtest_settled` (paired results on settled days).
- Two calls on an eligible event: propose and request a check, then revise or select a checked plan. Weak evidence
  or time out: bess's plan.
- An append-only journal (evidence, hypotheses, checks, decisions, outcomes). Offline reflection proposes lessons
  that are kept only after a tool checks them on several settled cases; a few relevant, expiring notes are
  retrieved. Reflection is tested separately from the journal.
- A separate 09:00 snapshot for the tools (the planner's replay uses later data that belongs to scoring only).

## Success claims (to be chosen by the owner)

1. Improves trading P&L: paired replay uplift over `fcr_share`, sealed 95 % interval above 0, positive without the
   best week.
2. Improves robustness at comparable P&L: a pre-registered non-inferiority margin (e.g. lower bound above −5
   EUR/day) plus a measured gain on exceptions; report how often the agent deferred, changed the plan or was vetoed.

## Next experiments (proposed, not yet registered)

- **A. Exception decisions.** 40 fresh scenarios from the development failure families (ambiguous notices,
  revisions, unanswered escalations, derates), expected outcomes fixed before inference; agent with tools against
  the current rules + bess workflow on the same inputs. Gate: zero unsafe outcomes or missed binding limits, at
  least 20 % fewer avoidable escalations, no more avoidable NO_BID. About 2 GPU-hours.
- **B. Notice-conditioned bidding** (only after A, and only if an archive of real pre-gate notices with publication
  times supports it: at least 20 actionable events over two development periods). Full ledger on all days, +5
  EUR/day over `fcr_share` and the strongest comparator, both periods, without the best week, fill 2 %.

## Sources

- Anthropic: [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents) (2024-12),
  [Writing tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents) (2025-09),
  [Effective context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
  (2025-09), [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
  (2025-11), [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
  (2026-01), [Managed agents](https://www.anthropic.com/research/managed-agents) (2026-04),
  [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory) (2026-11).
- Battery and auction agents: [arXiv 2406.00974](https://arxiv.org/abs/2406.00974) (LLM adjusts a CVaR-DRL bidder in
  FCAS, override only if a rolling backtest agrees; GPT-4 class), [arXiv 2603.08477](https://arxiv.org/html/2603.08477)
  (daily thought-action-reflection-journal loop; measures deviation from DP, not profit),
  [TinyAgent, arXiv 2409.00608](https://arxiv.org/abs/2409.00608) (small local models with tool calling).

## Can the agent beat pure bess on P&L? (analysis without new experiments, 2026-12-12, with Codex)

Two meanings of "pure bess": the frozen backtest (`fcr_share` replay, perfect operations) and bess run live without
a human. An optimiser's own optimum cannot be beaten on the same objective and information; bess's replay can,
because bess solves a forecast-based problem.

| Channel | Verdict | Planning range, EUR/day (not additive) |
| :--- | :--- | :--- |
| 1. Routine daily decisions on public tables (exp 1, 3, 4) | implausible as a repeatable edge | budget 0 (−5 to +5) |
| 2. New information from notices and rule changes | plausible, sparse | 0 to 2 |
| 3. Live operations: avoided losses on exceptions | plausible; the strongest route against live bess | 0 to 8 |
| 4. Agent as offline researcher: proposes and tests changes to bess's models and rules | plausible; best route against the frozen backtest | 0 to 5 |
| 5. Online switching among bess variants | implausible with current signals | −12 to 0 |
| 6. A broader decision set (reserve sizing against DA/ID opportunity cost) | unpriced; screen first | 0 until screened |

No published case was found of a local LLM agent beating an optimiser of bess's strength on held-out power-market
P&L. Adjacent: an LLM adjusting a DRL bidder (GPT-4 class, FCAS), RL about +6 % over MPC (CAISO data), AlphaEvolve
and CheckMate (search with an automatic evaluator beats engineered heuristics and solvers). FINSABER: LLM trading
gains shrink over long, broad holdouts.

Success criteria proposed: (1) trading claim: one frozen agent system vs frozen `fcr_share` on the sealed period, at
least +5 EUR/day, 95 % lower bound above 0, positive without the best week and at fill 2 %, with a same-tools
control before claiming an online-agent edge; (2) live claim: replay non-inferiority (lower bound above −5 EUR/day)
plus positive net avoided losses against bess with ordinary fallbacks, incident classes and valuation pre-registered.

Sources added: [FINSABER](https://arxiv.org/abs/2505.07078),
[AlphaEvolve](https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/),
[CheckMate](https://arxiv.org/abs/2605.31049), [AutoEnergyDesign](https://arxiv.org/abs/2610.35160),
[TDMOpt](https://arxiv.org/html/2611.15012v1), [Australian notice holdout](https://arxiv.org/abs/2611.04354),
[ALPACA go-live](https://www.regelleistung.net/en-us/News/Detail/16078/alpaca-bestaetigung-des-go-live-datums),
[GB battery availability](https://modoenergy.com/research/English/gb-battery-energy-storage-availability-online-downtime-2026),
[Gridmatic](https://www.gridmatic.com/blog/impact-of-location-and-optimization-on-maximizing-bess-revenue/index.html).
