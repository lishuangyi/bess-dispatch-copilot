"""Experiment 6, architecture E: the rolling monthly brain.

    .venv/bin/python scripts/research/rolling.py --tag r2_E --start 2025-01 --end 2025-06 [--budget 6]

For each month m: a workspace with data to the last day of m-1 (all of it known at the first gate of m, D-1 09:00),
evaluation periods = the six previous months (default the last three), a budget of evaluations; it carries the
previous month's journal, lessons and committed policy (`decide_current.py`; bess's own at the start) and a settled
record (`record.md`) of every month already run with the committed policies, against bess. The brain commits
`final/decide.py` (else the incumbent stays). The schedule (<tag>/schedule.json) is scored forward afterwards.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

import polars as pl

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RUNS = REPO / "results/brain/research/runs"
BESS_PY = Path.home() / "code/BESS/.venv/bin/python"
sys.path.insert(0, str(HERE))
import briefs  # noqa: E402
import workspace  # noqa: E402


def months(a: str, b: str) -> list[str]:
    y, m = map(int, a.split("-"))
    out = []
    while f"{y}-{m:02d}" <= b:
        out.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def prev_months(m: str, n: int) -> list[str]:
    y, mm = map(int, m.split("-"))
    out = []
    for _ in range(n):
        y, mm = (y - 1, 12) if mm == 1 else (y, mm - 1)
        out.append(f"{y}-{mm:02d}")
    return out[::-1]


def bess_py(code: str) -> str:
    r = subprocess.run(
        [str(BESS_PY), "-c", code],
        cwd=HERE,
        capture_output=True,
        text=True,
        env={"PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
    )
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    return r.stdout


def record_month(tag: Path, m: str) -> dict:
    """Plan-level result of month m with the committed schedule, against bess (month chain, fill 0)."""
    out = tag / "record" / m
    code = (
        "import json, evaluate, plans\nfrom pathlib import Path\n"
        f"evaluate.baseline([{m!r}], 0.0)\n"
        f"plans.run([('brain', {str(tag / 'schedule.json')!r})], [{m!r}], Path({str(out)!r}), 0.0, 1)\n"
    )
    bess_py(code)
    c = pl.read_parquet(out / f"brain_{m}_daily.parquet")
    b = pl.read_parquet(REPO / f"results/brain/research/baseline/f0/bess_{m}_daily.parquet")
    j = c.join(b, on="day", suffix="_b")
    return {
        "month": m,
        "days": j.height,
        "brain_net": round(float(j["net_plan_eur"].mean()), 2),
        "bess_net": round(float(j["net_plan_eur_b"].mean()), 2),
        "delta": round(float((j["net_plan_eur"] - j["net_plan_eur_b"]).mean()), 2),
        "d_afrr": round(float((j["afrr_eur"] - j["afrr_eur_b"]).mean()), 2),
        "d_da": round(float((j["da_eur"] - j["da_eur_b"]).mean()), 2),
        "accepted": round(float(j["afrr_accepted"].mean()), 2),
        "accepted_b": round(float(j["afrr_accepted_b"].mean()), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--budget", type=int, default=6)
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--effort", default="high")
    a = ap.parse_args()
    tag = RUNS / a.tag
    (tag / "schedule").mkdir(parents=True, exist_ok=True)
    sched_f = tag / "schedule.json"
    sched = json.loads(sched_f.read_text())["schedule"] if sched_f.exists() else {}
    recs = json.loads((tag / "record.json").read_text()) if (tag / "record.json").exists() else []
    prev = None
    for m in months(a.start, a.end):
        run = tag / m
        if m in sched:  # resumed: already committed
            prev = run
            continue
        last = prev_months(m, 1)[0]
        if last in sched and not any(r["month"] == last for r in recs):
            recs.append(record_month(tag, last))
            (tag / "record.json").write_text(json.dumps(recs, indent=1))
        periods = prev_months(m, 6)
        bess_py(f"import evaluate\nevaluate.baseline({periods!r}, 0.0)\n")
        y, mm = map(int, m.split("-"))
        cutoff = (dt.date(y, mm, 1) - dt.timedelta(days=1)).isoformat()
        if run.exists():
            shutil.rmtree(run)  # an interrupted month starts again
        workspace.build(run, "E", cutoff, periods, periods[-3:], a.budget)
        ws = run / "workspace"
        (ws / "TASK.md").write_text(briefs.TASKS["E"][0].format(month=m) + "\n")
        if prev is not None:
            pw = prev / "workspace"
            for f in ("journal.md", "lessons.md"):
                if (pw / f).exists():
                    shutil.copy(pw / f, ws / f)
        else:
            (ws / "lessons.md").write_text("# Lessons\n")
        inc = Path(sched[last]) if last in sched else ws / "decide_bess.py"
        shutil.copy(inc, ws / "decide_current.py")
        rows = ["| Month | Days | Brain net | bess net | Delta | dAFRR cap | dDA | accepted brain/bess |"]
        rows += ["| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        rows += [
            f"| {r['month']} | {r['days']} | {r['brain_net']:.2f} | {r['bess_net']:.2f} | {r['delta']:+.2f} | "
            f"{r['d_afrr']:+.2f} | {r['d_da']:+.2f} | {r['accepted']:.1f}/{r['accepted_b']:.1f} |"
            for r in recs
        ]
        (ws / "record.md").write_text(
            "# Settled record of your committed policies (plan level, EUR/day)\n\n"
            + ("\n".join(rows) if recs else "No month settled yet.")
            + "\n"
        )
        print(f"{m}: launching (cutoff {cutoff})", flush=True)
        workspace.launch(run, a.model, a.effort)
        fin = ws / "final/decide.py"
        chosen = tag / "schedule" / f"{m}.py"
        shutil.copy(fin if fin.exists() else ws / "decide_current.py", chosen)
        sched[m] = str(chosen)
        sched_f.write_text(json.dumps({"schedule": sched}, indent=1))
        print(f"{m}: committed {'final/decide.py' if fin.exists() else 'the incumbent'}", flush=True)
        prev = run
    last = months(a.start, a.end)[-1]
    if not any(r["month"] == last for r in recs):
        recs.append(record_month(tag, last))
        (tag / "record.json").write_text(json.dumps(recs, indent=1))
    print(json.dumps(recs, indent=1))


if __name__ == "__main__":
    main()
