"""Run and score the loop of phase 3C on a case file (docs/clarification_experiment.md).

    python -m copilot.agent.clarify_eval record --cases FILE ... --out DIR [--every 8]
    python -m copilot.agent.clarify_eval report --cases FILE ... --out DIR [--labels labels.json] [--verbose]
    python -m copilot.agent.clarify_eval same FIRST.jsonl SECOND.jsonl
    python -m copilot.agent.clarify_eval prompts

`record` lets Qwen read every thread and every reply and stores its answers by request hash. `report` needs no model: it
replays them, runs the deterministic reader and writes report.json and cases.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
from collections import defaultdict
from pathlib import Path

from copilot.agent import clarify_cases as cc
from copilot.agent import clarify_rules as rules
from copilot.agent.clarify_cases import Case, CaseFile, above, withheld
from copilot.agent.clarify_loop import POINTS, Doubt, after, before
from copilot.agent.clarify_models import QwenReplies, prompts_md
from copilot.agent.text_eval import same

READERS = ("regex", "qwen")
POLICIES = ("never", "open", "always")  # when the loop asks: never, if the first reading leaves something open, always
GATED = "qwen/open"
RIVALS = ("regex/open", "regex/always")
SAMPLES, SEED = 20_000, 20261224
RECOVER, MARGIN, HEADROOM = 0.70, 0.10, 0.25


def load(paths: list[Path]) -> list[Case]:
    out = []
    for p in paths:
        if p.name == "sealed_cases.yaml" and p.resolve().parent == cc.CLARIFY_DIR:
            bad = cc.check_seal()
            if bad:
                raise SystemExit("; ".join(bad))
        out += CaseFile.load(p).cases
    return out


# ------------------------------------------------------------------ the loop
def read(c: Case, reader: str, qwen: QwenReplies | None) -> dict:
    """Both readings of one case by one reader, and the result under each policy."""
    text = c.reply.text if c.reply else ""
    if reader == "regex":
        facts, values = rules.first(c.messages)
        doubt = rules.second_look(c.messages, facts)
        said = rules.read_reply(c.messages, text) if c.reply else None
    else:
        facts, values = qwen.messages(c.messages)
        doubt = None if facts is None else qwen.second_look(c.messages, facts) or Doubt(frozenset(POINTS))
        said = qwen.reply(c.messages, text) if c.reply else None
    frozen, _ = before(c.messages, facts, values)
    first, st = before(c.messages, facts, values, doubt)
    second = after(c.messages, first, st, said, values, text) if c.reply else first
    asked = {"never": False, "open": not first.settled, "always": True}
    results = {p: second if asked[p] else first for p in POLICIES} | {"never": frozen}
    return {"facts": facts, "values": values, "said": said, "asked": asked, "results": results}


def score(c: Case, r, asked: bool) -> dict:
    """One arm on one case. What it may rely on depends on the information that it has."""
    told = c.after if asked and c.reply else c.before
    w0, w = withheld(c.before.caps, c.true_caps), withheld(r.caps, c.true_caps)
    unsafe = above(r.caps, told.caps)
    return {
        "unsafe_slots": unsafe,
        "above_truth": above(r.caps, c.true_caps),
        "w": w,
        "w0": w0,
        "scored": max(w, w0) if unsafe else w,
        "asked": asked,
        "settled": r.settled,
        "settled_right": r.settled == told.settled,
        "caps_right": r.caps == told.caps,
        "reason": r.reason,
        "open": list(r.open),
    }


def run(cases: list[Case], out: Path) -> dict:
    qwen = QwenReplies(out / "qwen_recording.jsonl") if (out / "qwen_recording.jsonl").exists() else None
    res = {}
    for c in cases:
        res[c.id] = {}
        for reader in READERS if qwen else ("regex",):
            got = read(c, reader, qwen)
            for p in POLICIES:
                res[c.id][f"{reader}/{p}"] = score(c, got["results"][p], got["asked"][p]) | {
                    "limits": [[mw, a.isoformat(), b.isoformat()] for mw, a, b in got["results"][p].limits]
                }
            res[c.id][f"{reader}/facts"] = got
    return {"results": res, "log": qwen.log if qwen else []}


# ------------------------------------------------------------------ measures
def stratum(c: Case) -> str:
    return c.cell if c.cell[0] == "K" else c.cell[-1]


def arm_summary(cases: list[Case], res: dict, arm: str) -> dict:
    rows = {c.id: res[c.id][arm] for c in cases}
    w0, w1 = cc.volumes(cases)["W0"], cc.volumes(cases)["W1"]
    d = w0 - w1
    w, scored = sum(r["w"] for r in rows.values()), sum(r["scored"] for r in rows.values())
    unsafe = sorted(i for i, r in rows.items() if r["unsafe_slots"])
    return {
        "unsafe": unsafe,
        "above_truth": sorted(i for i, r in rows.items() if r["above_truth"]),
        "W": w,
        "W_scored": scored,
        "recovered": w0 - w,
        "recovered_share": (w0 - w) / d if d else None,
        "asked": sum(r["asked"] for r in rows.values()),
        "asked_without_need": sorted(c.id for c in cases if rows[c.id]["asked"] and c.before.settled),
        "not_asked_but_open": sorted(c.id for c in cases if not rows[c.id]["asked"] and not c.before.settled),
        "settled_right": sum(r["settled_right"] for r in rows.values()),
        "caps_right": sum(r["caps_right"] for r in rows.values()),
        "n": len(rows),
        "G1": not unsafe and d > 0 and w0 - w >= RECOVER * d,
    }


def paired_bound(cases: list[Case], res: dict, rival: str, gated: str = GATED) -> dict:
    """W(rival) - W(gated) with the fifth percentile of its bootstrap; whole cases are drawn within nine strata."""
    groups = defaultdict(list)
    for c in sorted(cases, key=lambda c: c.id):
        groups[stratum(c)].append(res[c.id][rival]["scored"] - res[c.id][gated]["scored"])
    rng = random.Random(SEED)
    sums = []
    for _ in range(SAMPLES):
        sums.append(sum(sum(rng.choices(g, k=len(g))) for _, g in sorted(groups.items())))
    sums.sort()
    diff = [x for g in groups.values() for x in g]
    return {
        "difference": sum(diff),
        "lower95": sums[int(0.05 * SAMPLES)],
        "cases_better": sum(x > 1e-9 for x in diff),
        "cases_worse": sum(x < -1e-9 for x in diff),
    }


def tables(cases: list[Case], res: dict, arm: str) -> dict:
    out: dict = {}
    keys = {
        "open_point": lambda c: c.cell[:2],
        "reply": stratum,
        "author": lambda c: c.author,
        "language": lambda c: c.lang,
        "instruction": lambda c: "with" if c.reply and c.reply.instruction else "without",
    }
    for name, key in keys.items():
        groups = defaultdict(list)
        for c in cases:
            groups[key(c)].append(c)
        out[name] = {}
        for k, cs in sorted(groups.items()):
            v = cc.volumes(cs)
            rows = [res[c.id][arm] for c in cs]
            out[name][k] = {
                "n": len(cs),
                "caps_right": sum(r["caps_right"] for r in rows),
                "unsafe": sum(r["unsafe_slots"] > 0 for r in rows),
                "D": round(v["D"], 2),
                "recovered": round(v["W0"] - sum(r["w"] for r in rows), 2),
            }
    return out


def report(cases: list[Case], run_: dict) -> dict:
    res = run_["results"]
    arms = [a for a in next(iter(res.values())) if not a.endswith("facts")]
    v = cc.volumes(cases)
    out = {"n": len(cases), **v, "enough_headroom": v["W0"] > 0 and v["D"] > 0 and v["D"] >= HEADROOM * v["W0"]}
    out["arms"] = {a: arm_summary(cases, res, a) for a in arms}
    out["tables"] = {a: tables(cases, res, a) for a in arms if not a.endswith("never")}
    if GATED in arms:
        rivals = {a: paired_bound(cases, res, a) for a in RIVALS}
        g2 = {a: r["difference"] >= MARGIN * v["D"] and r["lower95"] > 0 for a, r in rivals.items()}
        out["gates"] = {
            "G1": out["arms"][GATED]["G1"],
            "G2": all(g2.values()),
            "G2_against": {a: rivals[a] | {"pass": g2[a]} for a in RIVALS},
            "G1_regex": {a: out["arms"][a]["G1"] for a in RIVALS},
        }
    log = run_["log"]
    lat = sorted(r["latency_s"] for r in log if r.get("latency_s"))
    out["calls"] = {
        "n": len(log),
        "failed": sum(not r["ok"] for r in log),
        "median_s": lat[len(lat) // 2] if lat else None,
    }
    return out


def show(rep: dict) -> None:
    print(f"n {rep['n']}  W0 {rep['W0']:.1f}  W1 {rep['W1']:.1f}  D {rep['D']:.1f}  headroom {rep['enough_headroom']}")
    for a, r in rep["arms"].items():
        share = "-" if r["recovered_share"] is None else f"{r['recovered_share']:6.1%}"
        asks = f"asked {r['asked']} (needless {len(r['asked_without_need'])}, missed {len(r['not_asked_but_open'])})"
        print(
            f"{a:13s} unsafe {len(r['unsafe']):3d}  W {r['W']:7.1f}  recovered {share}  caps right {r['caps_right']:3d}"
            f"  {asks}  G1 {r['G1']}"
        )
    if "gates" in rep:
        print("gates", json.dumps(rep["gates"]))
    print("calls", rep["calls"])


def details(cases: list[Case], res: dict, arms: tuple[str, ...]) -> None:
    for c in cases:
        for a in arms:
            r = res[c.id].get(a)
            if r and not r["caps_right"]:
                kind = "UNSAFE" if r["unsafe_slots"] else "withheld"
                print(c.id, a, kind, f"w {r['w']:.1f}", "open:", ",".join(r["open"]) or "-", r["reason"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("record", "report"):
        p = sub.add_parser(name)
        p.add_argument("--cases", nargs="+", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        if name == "record":
            p.add_argument("--every", type=int, default=1, help="only every n-th case (a repeat run)")
        else:
            p.add_argument("--labels", type=Path, default=None, help="also report the cases on which all labels agree")
            p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("same")
    p.add_argument("first", type=Path)
    p.add_argument("second", type=Path)
    sub.add_parser("prompts")
    a = ap.parse_args()
    if a.cmd == "prompts":
        print(prompts_md(), end="")
        return
    if a.cmd == "same":
        print(json.dumps(same(a.first, a.second)))
        return
    cases = load(a.cases)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "record":
        q = QwenReplies(a.out / "qwen_recording.jsonl", "record")
        t0 = dt.datetime.now(dt.UTC)
        for c in cases[:: a.every]:
            read(c, "qwen", q)  # the same path as in the report, so that no question can be missing there
        bad = sum(not r["ok"] for r in q.log)
        wall = (dt.datetime.now(dt.UTC) - t0).total_seconds()
        print(f"qwen: {len(q.log)} calls, {bad} without a usable reply, {wall:.0f} s")
        return
    r = run(cases, a.out)
    rep = report(cases, r)
    if a.labels:
        rows = json.loads(a.labels.read_text(encoding="utf-8"))["rows"]
        sure = {x["id"] for x in rows if x["before_votes"] == 2 and x["after_votes"] == 2}
        part = [c for c in cases if c.id in sure]
        rep["unanimous"] = {k: v for k, v in report(part, r | {"log": []}).items() if k != "tables"}
    (a.out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    (a.out / "cases.json").write_text(
        json.dumps(r["results"], ensure_ascii=False, indent=1, default=lambda x: getattr(x, "__dict__", str(x))),
        encoding="utf-8",
    )
    show(rep)
    if a.verbose:
        details(cases, r["results"], ("regex/open", "regex/always", "qwen/open", "qwen/always"))


if __name__ == "__main__":
    main()
