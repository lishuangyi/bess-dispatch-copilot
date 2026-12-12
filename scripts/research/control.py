"""Experiment 6: the equal-budget random-search control over the parameter family (no LLM).

    .venv/bin/python scripts/research/control.py --run results/brain/research/runs/r1_ctrl --n 40 --seed 0

Needs a run built with --arch B. Draws n parameter sets (family.sample), evaluates each with the run's evaluator (same
periods, same budget), and writes the best (highest mean plan-level delta over the default periods) to
workspace/final/params.json with a ranking in workspace/final/ranking.md.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import family  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    run = a.run.resolve()
    ws = run / "workspace"
    rng = random.Random(a.seed)
    scores = []
    for i in range(a.n):
        p = family.sample(rng)
        f = ws / f"c{i:03d}.json"
        f.write_text(json.dumps(p))
        r = subprocess.run([str(run / "tools/eval"), f.name, "--note", f"random {i}"], capture_output=True, text=True)
        m = re.search(r"mean delta ([+-]?\d+\.\d+)", r.stdout)
        s = float(m.group(1)) if m else float("nan")
        scores.append((s, i))
        print(f"{i:3d} {s:+.2f}", flush=True)
    ok = [x for x in scores if x[0] == x[0]]
    best = max(ok)[1]
    (ws / "final").mkdir(exist_ok=True)
    (ws / "final/params.json").write_text((ws / f"c{best:03d}.json").read_text())
    rank = "\n".join(f"- c{i:03d}: {s:+.2f}" for s, i in sorted(ok, reverse=True))
    (ws / "final/ranking.md").write_text(f"# Random search, seed {a.seed}\n\n{rank}\n")
    print(f"best c{best:03d} {max(ok)[0]:+.2f}")


if __name__ == "__main__":
    main()
