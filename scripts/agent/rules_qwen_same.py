"""Check V1 of the addendum in docs/rules_qwen_experiment.md: the daily run with `rules+qwen` is the protocol of step 1.

    python scripts/agent/rules_qwen_same.py [--end 2026-06-30] [--step1 results/agent/phase3a/frozen]

The battery follows the rules chain, as in step 1. On every sampled day the whole day is first run with rules+qwen from
the recorded replies, without booking it, and its 08:30 point is compared with condition P2 of the step 1 trace:
requests, answers, rejections, repair and final decision. No model is needed; the day-end point has no recording there
and takes its fallback, which is not compared.
"""

import argparse
import json
import tempfile
from pathlib import Path

from copilot.agent.advised import AdvisedQwenBrain
from copilot.agent.brain import RulesBrain
from copilot.agent.frozen import END, INFO_TIME, START, is_sample
from copilot.agent.plant import PlantClient
from copilot.agent.run import Orchestrator, Trace


def read(path: Path) -> dict[str, list[dict]]:
    days: dict[str, list[dict]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        days.setdefault(r["day"], []).append(r)
    return days


def step1(rows: list[dict]) -> dict:
    """What condition P2 did on a day, from the trace of step 1."""
    mine = [r for r in rows if r["payload"].get("cond") in (None, "P2")]
    calls = [r["payload"]["request_sha256"] for r in mine if r["kind"] == "model_call"]
    given = [r["payload"] for r in mine if r["kind"] in ("answer", "repair")]
    final = next(r["payload"] for r in mine if r["kind"] == "decision")
    return {
        "requests": calls,
        "answers": [(p["answer"], p["rejected"], p["cards"], p["recommendation"], p["reference"]) for p in given],
        "final": final["choice"],
        "by_model": final["source"] != "fallback",
    }


def daily(rows: list[dict]) -> dict:
    """The same from the trace of the daily run."""
    at = [r for r in rows if r["clock"] == "08:30"]
    answers = []
    for r in at:
        p = r["payload"]
        if r["kind"] in ("decide", "repair"):
            a = p["answer"]
            old = {
                "choice": f"{a['choice']['strategy']}:{a['choice']['constraint']}",
                "evidence_for": a["evidence"],
                "evidence_against": a["evidence_against"],
                "risk": a["risk"],
                "handling": a["mitigation"],
                "reason": a["reason"],
            }
            answers.append((old, p["rejected"], p["cards"], p["recommendation"], p["reference"]))
    fallback = next((r["payload"]["choice"] for r in at if r["kind"] == "fallback"), None)
    last = fallback and f"{fallback['strategy']}:{fallback['constraint']}"
    return {
        "requests": [r["payload"]["request_sha256"] for r in at if r["kind"] == "model_call"],
        "answers": answers,
        "final": last or answers[-1][0]["choice"],
        "by_model": fallback is None,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--end", default=END)
    ap.add_argument("--step1", type=Path, default=Path("results/agent/phase3a/frozen"))
    a = ap.parse_args()
    old = read(a.step1 / "frozen_trace.jsonl")
    plant = PlantClient(START, a.end, 0.0, INFO_TIME)
    different, n = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        chain = Orchestrator(RulesBrain(), plant, Trace(Path(tmp) / "rules.jsonl"), START)
        model = AdvisedQwenBrain(a.step1 / "recording.jsonl", "replay")
        both = Orchestrator(model, plant, Trace(Path(tmp) / "both.jsonl"), START, energy=chain.energy)
        try:
            for d in plant.days:
                if d >= START and is_sample(d):
                    both.model_failures = 0  # the day-end calls that were never recorded
                    both.day(d, book=False)
                chain.day(d)
        finally:
            plant.close()
        new = read(Path(tmp) / "both.jsonl")
    for d in sorted(x for x in new if x != "-"):
        n += 1
        x, y = step1(old[d]), json.loads(json.dumps(daily(new[d])))
        wrong = [k for k in x if x[k] != (y[k] if k != "answers" else [tuple(z) for z in y[k]])]
        if wrong:
            different.append(d)
            print(d, "differs in", ", ".join(wrong))
    print(json.dumps({"states": n, "different": len(different), "repairs": both.stats.get("repairs", 0)}))
    raise SystemExit(bool(different) or not n)


if __name__ == "__main__":
    main()
