"""Experiment 6, architecture D: program evolution (FunSearch / AlphaEvolve style) of `decide`.

    .venv/bin/python scripts/research/evolve.py --run results/brain/research/runs/r2_D --generations 8 --children 5

Needs a run built with --arch A (code candidates). An archive starts with bess's own decide. Each generation the
harness samples parents from the archive (the best by mean plan-level delta over the folds, plus a random member for
diversity), and the LLM (headless Claude Code, no tools) writes one child per call: a full `decide` with a one-line
idea, given the parents' code, their per-fold scores and the brief. Each child is evaluated with the run's evaluator
(one evaluation each); children that fail keep their error in the archive. Code size is capped (8 KB). The best
member by mean delta whose every fold is positive (else the best mean) is written to workspace/final/decide.py.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import time
from pathlib import Path

CAP = 8000

PROMPT = """You improve a Python function `decide(ctx, state)` that prices a battery's 12 daily aFRR capacity offers
(and optionally the value used to size them). The brief and interface follow, then parent programs with their
evaluation (plan-level EUR/day against bess on three folds; higher is better; bess itself scores 0 on every fold).

Write ONE new program that you expect to beat the parents on all folds, for a reason grounded in the market (not by
fitting the particular folds). Change one idea at a time. Reply with exactly:
IDEA: <one line>
```python
<the complete module, under 8000 characters>
```

=== BRIEF ===
{brief}

=== INTERFACE ===
{interface}

=== PARENTS ===
{parents}
"""


def score(entry: dict) -> float:
    return entry["mean"] if entry.get("mean") is not None else float("-inf")


def parent_text(e: dict) -> str:
    folds = ", ".join(f"{k}: {v:+.2f}" for k, v in (e.get("folds") or {}).items())
    return f"--- {e['id']} (mean {score(e):+.2f}; {folds}) idea: {e['idea']}\n```python\n{e['code']}\n```\n"


def ask(prompt: str, model: str, cwd: Path, log: Path) -> str:
    """One headless call; retried (up to 4 times, with back-off) when it fails or returns no code block."""
    cmd = ["claude", "-p", prompt, "--model", model, "--effort", "high", "--permission-mode", "dontAsk"]
    cmd += ["--setting-sources", "", "--strict-mcp-config", "--settings", json.dumps({"autoMemoryEnabled": False})]
    cmd += ["--tools", ""]
    out = ""
    for k in range(4):
        try:
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
            out, err, rc = r.stdout, r.stderr, r.returncode
        except subprocess.TimeoutExpired:
            out, err, rc = "", "timeout", -1
        with log.open("a") as f:
            f.write(f"\n===== try {k} rc {rc}\n{out}\n--- stderr\n{err[-2000:]}\n")
        if rc == 0 and "```python" in out:
            return out
        time.sleep(60 * (k + 1))
    return out


def evaluate(run: Path, f: Path, note: str) -> tuple[float | None, dict, str]:
    r = subprocess.run([str(run / "tools/eval"), str(f), "--note", note], capture_output=True, text=True)
    folds = {
        m.group(1): float(m.group(2))
        for m in re.finditer(r"\| (\d{4}Q\d) \| \d+ \| [\d.-]+ \| [\d.-]+ \| ([+-][\d.]+) \|", r.stdout)
    }
    m = re.search(r"mean delta ([+-]?\d+\.\d+)", r.stdout)
    err = "" if m else (r.stdout + r.stderr)[-500:]
    bad = [(int(x), int(y)) for x, y in re.findall(r"invalid outputs on (\d+) days, (\d+) errors", r.stdout)]
    if any(x or y for x, y in bad):
        err = "invalid outputs or errors: " + str(bad)
    return (float(m.group(1)) if m else None), folds, err


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--generations", type=int, default=8)
    ap.add_argument("--children", type=int, default=5)
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    run = a.run.resolve()
    (run / "replies").mkdir(exist_ok=True)
    ws = run / "workspace"
    arch_f = run / "archive.json"
    rng = random.Random(a.seed)
    brief, interface = (ws / "BRIEF.md").read_text(), (ws / "INTERFACE.md").read_text()
    if arch_f.exists():
        archive = json.loads(arch_f.read_text())
    else:
        archive = [
            {
                "id": "g0_bess",
                "idea": "bess's own quotes and sizing",
                "code": (ws / "decide_bess.py").read_text(),
                "mean": 0.0,
                "folds": {},
            }
        ]
    gen0 = 1 + max(int(e["id"].split("_")[0][1:]) for e in archive)

    def spent() -> bool:
        st, cfg = json.loads((run / "state.json").read_text()), json.loads((run / "config.json").read_text())
        return st["used"] >= cfg["budget"]

    for g in range(gen0, gen0 + a.generations):
        if spent():
            break
        for c in range(a.children):
            if spent():
                break
            ranked = sorted([e for e in archive if e["code"]], key=score, reverse=True)
            parents = ranked[:2] + ([rng.choice(ranked[2:])] if len(ranked) > 2 else [])
            cid = f"g{g}_c{c}"
            prompt = PROMPT.format(brief=brief, interface=interface, parents="\n".join(map(parent_text, parents)))
            reply = ask(prompt, a.model, ws, run / "replies" / f"{cid}.txt")
            m = re.search(r"IDEA:\s*(.+)", reply)
            code = re.search(r"```python\n(.*?)```", reply, re.S)
            if not code or len(code.group(1)) > CAP or "def decide" not in code.group(1):
                archive.append({"id": cid, "idea": "(invalid reply)", "code": "", "mean": None, "folds": {}})
                arch_f.write_text(json.dumps(archive, indent=1))
                continue
            f = ws / "children" / f"{cid}.py"
            f.parent.mkdir(exist_ok=True)
            f.write_text(code.group(1))
            mean, folds, err = evaluate(run, Path("children") / f.name, (m.group(1) if m else "")[:80])
            archive.append(
                {
                    "id": cid,
                    "idea": m.group(1).strip() if m else "",
                    "code": code.group(1),
                    "mean": mean,
                    "folds": folds,
                    "error": err,
                    "parents": [p["id"] for p in parents],
                }
            )
            arch_f.write_text(json.dumps(archive, indent=1))
            print(f"{cid}: {mean if mean is None else f'{mean:+.2f}'} {folds} {err[:80]}", flush=True)
    ok = [e for e in archive if e.get("mean") is not None and e["folds"] and not e.get("error")]
    allpos = [e for e in ok if all(v > 0 for v in e["folds"].values())]
    best = max(allpos or ok, key=score)
    (ws / "final").mkdir(exist_ok=True)
    (ws / "final/decide.py").write_text(best["code"])
    (ws / "final/RATIONALE.md").write_text(
        f"# {best['id']}\n\n{best['idea']}\n\nmean {best['mean']:+.2f}, {best['folds']}\n"
    )
    print(f"best {best['id']} {best['mean']:+.2f} {best['folds']}")


if __name__ == "__main__":
    main()
