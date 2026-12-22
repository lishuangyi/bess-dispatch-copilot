# bess-dispatch-copilot

An LLM-brain system (Qwen3.5-4B, local) that operates a 1 MW / 2 MWh battery on replayed German FCR, aFRR and day-ahead
markets. The deliverable is a working, traceable architecture; P&L is reported as a comparison, never as a pass/fail gate.
Design and results: `docs/brain_system.md`. Build history: `docs/milestones.md`.

## Checks before a commit

CI runs the same commands:

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -q
```

Tests marked `local_data` and every replay need `BESS_ARTIFACT_ROOT` (a bess-da-arbitrage checkout with its artifacts).
The plant tools run in that project's interpreter: `BESS_PYTHON`, default `~/code/BESS/.venv/bin/python`.

## Rules of the research

- Register an experiment in `docs/` and commit it before writing its code or running it. Report failures as they are, and
  correct a registered text with a dated note, not a silent edit.
- Sealed files (listed in `evals/SEALED.sha256`) never change: the results on them would lose their meaning. A new version
  needs a new sealed set.
- The trading window 2026-07-01..2026-11-22 is reserved and has never been scored. Do not open it without the owner's
  explicit decision.
- `scripts/research/` is frozen experiment code whose file hashes are recorded. Do not reformat or edit it.
- Recorded model replies are matched by a hash of the request, so changing a prompt or schema invalidates recordings. Give
  a changed prompt a new version string.
- `data/`, `models/`, `results/` and `runs/` stay out of git. Figures for the README are built by `docs/figures/build.py`.
