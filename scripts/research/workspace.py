"""Experiment 6: build a researcher's run (workspace + tools) and launch the headless agent.

    .venv/bin/python scripts/research/workspace.py build --run results/brain/research/runs/r1_A --arch A \
        --cutoff 2024-12-31 --periods 2024Q2,2024Q3,2024Q4 --budget 40
    .venv/bin/python scripts/research/workspace.py launch --run results/brain/research/runs/r1_A

Layout: <run>/config.json, state.json, tools/{eval,pyrun}, candidates/, out/, transcript.jsonl (outside the workspace);
<run>/workspace/ (BRIEF.md, INTERFACE.md, TASK.md, data/, evals/, journal.md, final/). The agent's tools: read, write,
edit, glob and grep in the workspace, and the two tool wrappers; no web, no other shell, no MCP servers, no settings.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RES = REPO / "results/brain/research"
BESS_PY = Path.home() / "code/BESS/.venv/bin/python"
sys.path.insert(0, str(HERE))
import briefs  # noqa: E402
import family  # noqa: E402

PROMPT = (
    "Read TASK.md, BRIEF.md and INTERFACE.md in this directory and carry out the task. Work autonomously until you "
    "have written your final submission; nobody will answer questions. Use only the tools described in BRIEF.md."
)


def build(run: Path, arch: str, cutoff: str, periods: list[str], default: list[str], budget: int) -> None:
    run = run.resolve()
    if run.exists():
        raise SystemExit(f"{run} exists")
    ws = run / "workspace"
    for d in (ws / "data/bess", ws / "evals", ws / "final", run / "tools", run / "candidates"):
        d.mkdir(parents=True)
    cut = dt.date.fromisoformat(cutoff)
    pl.read_parquet(RES / "ctx.parquet").filter(pl.col("day") <= cut).write_parquet(ws / "data/ctx.parquet")
    pl.read_parquet(RES / "auctions.parquet").filter(pl.col("day") <= cut).write_parquet(ws / "data/auctions.parquet")
    base = RES / "baseline/f0"
    for p in periods:
        for k in ("daily", "products"):
            f = base / f"bess_{p}_{k}.parquet"
            if not f.exists():
                raise SystemExit(f"baseline missing: {f} (run the evaluator's baseline first)")
            x = pl.read_parquet(f)
            assert x["day"].max() <= cut, f"{f} goes past the cutoff"
            x.write_parquet(ws / f"data/bess/{p}_{k}.parquet")
    tools = run / "tools"
    (tools / "eval").write_text(
        f'#!/bin/bash\ncd {ws}\nexec env PYTHONDONTWRITEBYTECODE=1 {BESS_PY} {HERE / "evaluate.py"} --run {run} "$@"\n'
    )
    (tools / "pyrun").write_text(
        f'#!/bin/bash\ncd {ws}\nexec {REPO / ".venv/bin/python"} {HERE / "pyrun.py"} {ws} "$@"\n'
    )
    for t in ("eval", "pyrun"):
        (tools / t).chmod(0o755)
    task, tail = briefs.TASKS[arch]
    fmt = dict(
        eval=tools / "eval",
        pyrun=tools / "pyrun",
        budget=budget,
        periods=", ".join(periods),
        default=", ".join(default),
        cutoff=cutoff,
        task_tail=tail,
    )
    (ws / "BRIEF.md").write_text(briefs.BRIEF.format(**fmt))
    (ws / "INTERFACE.md").write_text(briefs.INTERFACE)
    (ws / "TASK.md").write_text(task + "\n")
    (ws / "journal.md").write_text("# Journal\n")
    (ws / "decide_bess.py").write_text(
        '"""bess\'s own decide: its quote, its sizing."""\n\n\ndef decide(ctx, state):\n'
        '    out = {"POS": {"quote": [0.0] * 6}, "NEG": {"quote": [0.0] * 6}}\n'
        '    for p in ctx["products"]:\n        out[p["dir"]]["quote"][p["block"]] = p["bess_quote"]\n    return out\n'
    )
    if arch == "B":
        (ws / "family.md").write_text(
            "# The policy family\n\n"
            + family.__doc__
            + "\nDefaults (= bess):\n\n```json\n"
            + json.dumps(family.DEFAULT, indent=1)
            + "\n```\n\nThe rendered policy:\n\n```python\n"
            + family.TEMPLATE.split("P = {params}")[1].strip()
            + "\n```\n"
        )
    cfg = {
        "arch": arch,
        "workspace": str(ws),
        "cutoff": cutoff,
        "allowed_periods": periods,
        "default_periods": default,
        "budget": budget,
        "fills": [0.0, 0.02],
        "mode": "params" if arch == "B" else "code",
        "n_procs": 3,
        "created": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    }
    (run / "config.json").write_text(json.dumps(cfg, indent=1))
    (run / "state.json").write_text(json.dumps({"used": 0}))
    print(f"built {run}")


def launch(run: Path, model: str, effort: str) -> None:
    run = run.resolve()
    ws = run / "workspace"
    tools = run / "tools"
    allowed = ["Read(./**)", "Edit(./**)", "Glob", "Grep", "TodoWrite"]
    allowed += [f"Bash({tools / 'eval'}:*)", f"Bash({tools / 'pyrun'}:*)"]
    cmd = ["claude", "-p", PROMPT, "--model", model, "--effort", effort, "--permission-mode", "dontAsk"]
    cmd += ["--setting-sources", "", "--strict-mcp-config", "--settings", json.dumps({"autoMemoryEnabled": False})]
    cmd += ["--allowedTools", *allowed, "--disallowedTools", "WebFetch", "WebSearch", "Agent", "Task"]
    cmd += ["--output-format", "stream-json", "--verbose"]
    (run / "launch.json").write_text(json.dumps({"cmd": cmd, "cwd": str(ws)}, indent=1))
    with open(run / "transcript.jsonl", "w") as out, open(run / "agent.err", "w") as err:
        r = subprocess.run(cmd, cwd=ws, stdout=out, stderr=err, stdin=subprocess.DEVNULL)
    print(f"agent exited {r.returncode}; transcript {run / 'transcript.jsonl'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--run", required=True, type=Path)
    b.add_argument("--arch", required=True, choices=sorted(briefs.TASKS))
    b.add_argument("--cutoff", required=True)
    b.add_argument("--periods", required=True)
    b.add_argument("--default")
    b.add_argument("--budget", type=int, required=True)
    la = sub.add_parser("launch")
    la.add_argument("--run", required=True, type=Path)
    la.add_argument("--model", default="claude-opus-5-5")
    la.add_argument("--effort", default="high")
    a = ap.parse_args()
    if a.cmd == "build":
        ps = a.periods.split(",")
        build(a.run, a.arch, a.cutoff, ps, a.default.split(",") if a.default else ps, a.budget)
    else:
        launch(a.run, a.model, a.effort)


if __name__ == "__main__":
    main()
