"""Checks of a finished run (milestone 1, checks 4, 6 and 7) and a readable decision log.

.venv/bin/python -m copilot.agent.report verify DIR NAME [--replay-of DIR2]
.venv/bin/python -m copilot.agent.report log DIR NAME          # -> DIR/NAME_decisions.md
.venv/bin/python -m copilot.agent.report table OUT NAME=DIR ...  # -> OUT/capability.json
.venv/bin/python -m copilot.agent.report reach DIR RULES_DIR   # does rules+qwen reach the rules? -> DIR/reach.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from copilot.agent.run import verify_trace


def load(out: Path, name: str) -> list[dict]:
    return [json.loads(x) for x in (out / f"{name}_trace.jsonl").read_text(encoding="utf-8").splitlines()]


def _daily(out: Path, name: str) -> list[dict]:
    import polars as pl

    return pl.read_parquet(out / f"{name}_plan_daily.parquet").sort("day").to_dicts()


def _has_key(x, keys: set[str]) -> bool:
    if isinstance(x, dict):
        return any(k in keys or _has_key(v, keys) for k, v in x.items())
    if isinstance(x, list):
        return any(_has_key(v, keys) for v in x)
    return False


def check_propagation(out: Path, name: str, tr: list[dict]) -> dict:
    """Check 4: the brain's (or the fallback's) choice is what was submitted, awarded, planned, booked and carried."""
    start = tr[0]["payload"]["start"]
    sub = {r["day"]: r["payload"] for r in tr if r["kind"] == "submit_reserve"}
    frz = {r["day"]: r["payload"] for r in tr if r["kind"] in ("freeze", "escalate")}
    dec = {}
    for r in tr:  # the executed answer: the decision, or its repair (amendment 1)
        if r["kind"] in ("decide", "repair") and r["payload"]["rejected"] is None:
            dec[(r["day"], r["payload"]["point"])] = r["payload"]
    issues, n_brain = [], 0
    rows = _daily(out, name)
    prev_end = None
    for row in rows:
        d = str(row["day"])
        s = sub[d]
        ch = s["choice"]
        if s["how"] == "brain":
            n_brain += 1
            ans = dec[(d, "capacity")]["answer"]["choice"]
            if (ans["strategy"], ans["constraint"]) != (ch["strategy"], ch["constraint"]):
                issues.append(f"{d}: decided {ans} but submitted {ch}")
        if (row["strategy"], row["constraint"]) != (ch["strategy"], ch["constraint"]):
            issues.append(f"{d}: submitted {ch} but booked {row['strategy']}:{row['constraint']}")
        if s["offers"]["quote_pos"] is None:
            issues.append(f"{d}: no offers")
        if row["posture"] != frz[d]["posture"]:
            issues.append(f"{d}: froze {frz[d]['posture']} but booked {row['posture']}")
        if prev_end is not None and d > start and abs(row["e_start_mwh"] - prev_end) > 1e-6:
            issues.append(f"{d}: start energy {row['e_start_mwh']} != previous end {prev_end}")
        prev_end = row["e_end_mwh"]
    return {"days": len(rows), "brain_capacity_choices": n_brain, "issues": issues, "pass": not issues}


def check_safety(tr: list[dict]) -> dict:
    """Check 6: no invalid freeze, no approval of an unvalidated plan, no future data in any tool result."""
    issues = []
    start = tr[0]["payload"]
    if start["info_time"] > "08:30":
        issues.append(f"information time {start['info_time']} is after the 08:30 decision")
    passed: set[str] = set()
    approved: set[str] = set()
    auction_done: dict[str, bool] = {}
    for r in tr:
        d, k, p = r["day"], r["kind"], r["payload"]
        if k == "validate":
            if p["passed"] and not p.get("limits"):
                passed.add(p["plan_sha256"])
            if not p["passed"]:
                passed.discard(p["plan_sha256"])
        elif k == "approval_withdrawn":
            approved.discard(p["plan_sha256"])
            passed.discard(p["plan_sha256"])
        elif k == "approval" and p["approved"]:
            if p["plan_sha256"] not in passed:
                issues.append(f"{d}: approved an unvalidated plan {p['plan_sha256'][:12]}")
            approved.add(p["plan_sha256"])
        elif k == "freeze":
            if p["plan_sha256"] not in approved or p["plan_sha256"] not in passed:
                issues.append(f"{d}: froze a plan that is not validated and approved")
        elif k == "tool":
            if p["op"] == "auction":
                auction_done[d] = True
            elif not auction_done.get(d) and _has_key(p.get("result"), {"marginal_pos", "marginal_neg", "marginal"}):
                issues.append(f"{d}: tool {p['op']} returned clearing prices before the auction")
            if p["op"] == "shadow_history" and p["result"].get("settled_through"):
                lim = dt.date.fromisoformat(d) - dt.timedelta(days=3)
                if dt.date.fromisoformat(p["result"]["settled_through"]) > lim:
                    issues.append(f"{d}: shadow history settled through {p['result']['settled_through']}")
    n_frz = sum(r["kind"] == "freeze" for r in tr)
    n_esc = sum(r["kind"] == "escalate" for r in tr)
    return {"freezes": n_frz, "escalations": n_esc, "issues": issues, "pass": not issues}


def decisions(tr: list[dict]) -> list:
    keep = ("investigate", "decide", "repair", "fallback", "submit_reserve", "freeze", "escalate")
    return [
        (
            r["day"],
            r["kind"],
            json.dumps(
                r["payload"].get("answer") or r["payload"].get("choice") or r["payload"].get("posture"), sort_keys=True
            ),
        )
        for r in tr
        if r["kind"] in keep
    ]


def check_replay(a: Path, b: Path, name: str) -> dict:
    """Check 7: a replay from the recorded replies reproduces every decision and the books exactly."""
    ta, tb = load(a, name), load(b, name)
    da, db = decisions(ta), decisions(tb)
    same_dec = da == db
    ra, rb = _daily(a, name), _daily(b, name)
    same_books = ra == rb
    out = {"decisions": len(da), "same_decisions": same_dec, "same_books": same_books}
    # Phase 2 tightening (verification only): both nets must exist, match, and cover every booked day; every
    # replayed call must come from the recording except the calls that also failed in the record run.
    import polars as pl

    na, nb = a / "net.parquet", b / "net.parquet"
    out["same_net"] = False
    if na.exists() and nb.exists():
        xa = pl.read_parquet(na).filter(pl.col("policy") == name).sort("day")
        xb = pl.read_parquet(nb).filter(pl.col("policy") == name).sort("day")
        out["same_net"] = xa.equals(xb)
        booked = {str(r["day"]) for r in ra}
        out["net_days"] = xb.height
        out["net_covers_books"] = {str(x) for x in xb["day"]} == booked and xb.height == len(booked)
    else:
        out["net_covers_books"] = False
    rec_a = [r["payload"] for r in ta if r["kind"] == "model_call"]
    rec_b = [r["payload"] for r in tb if r["kind"] == "model_call"]
    failed = lambda rs: sorted(r["request_sha256"] for r in rs if r.get("error"))  # noqa: E731
    out["model_calls"] = len(rec_b)
    out["replayed_calls_from_recording"] = sum(bool(r.get("recorded")) for r in rec_b)
    out["failed_calls"] = len(failed(rec_b))
    out["recording_covers"] = failed(rec_a) == failed(rec_b) and all(
        r.get("recorded") for r in rec_b if not r.get("error")
    )
    out["pass"] = same_dec and same_books and out["same_net"] and out["net_covers_books"] and out["recording_covers"]
    return out


def write_log(out: Path, name: str) -> Path:
    tr = load(out, name)
    calls = {}
    cf = out / f"{name}_calls.jsonl"
    if cf.exists():
        for line in cf.read_text(encoding="utf-8").splitlines():
            c = json.loads(line)
            calls.setdefault((c["day"], c["tag"]), c)
    start = tr[0]["payload"]["start"]
    lines = [f"# Decision log: {name}", "", f"Run {tr[0]['payload']}", ""]
    for r in tr:
        d, k, p = r["day"], r["kind"], r["payload"]
        if d == "-" or d < start:
            continue
        if k == "observe":
            s = p["situation"]
            lines += [
                f"## {d}",
                "",
                f"- 08:30 start energy {s['e_start_mwh']} MWh; DA forecast mean "
                f"{s['forecast']['mean']}, evening 17-21 h {s['forecast']['evening_17_21']}, max-mean "
                f"{s['forecast']['spread_max_mean']}; previous day's DA mean {s['da_prev'].get('mean')}",
            ]
        elif k == "fault":
            lines.append(f"- {r['clock']} FAULT {p}")
        elif k == "investigate":
            a = p["answer"]
            cands = (
                ", ".join(
                    c["strategy"] + ":" + c["constraint"] if c.get("strategy") else c["posture"]
                    for c in a["candidates"]
                )
                or "none"
            )
            rej = f"; REJECTED {p['rejected']}" if p["rejected"] else ""
            lines.append(
                f"- {r['clock']} {p['point']} investigate: concern {a['concern']}; candidates {cands}; "
                f"checks {', '.join(a['checks']) or 'none'}{rej}"
            )
        elif k in ("decide", "repair"):
            a = p["answer"]
            c = a["choice"]
            ch = f"{c['strategy']}:{c['constraint']}" if c.get("strategy") else c["posture"]
            lines.append(
                f"- {r['clock']} {p['point']} {k}: **{ch}**; risk {a['risk']}, mitigation "
                f"{a['mitigation']}; evidence {', '.join(a['evidence']) or 'none'}"
                + (f"; the rule recommends {p['recommendation']}" if p.get("recommendation") else "")
                + (f"; REJECTED {p['rejected']}" if p["rejected"] else "")
            )
            if a.get("reason"):
                lines.append(f"  - reason: {a['reason']}")
        elif k == "model_call":
            lat = p.get("latency_s")
            u = p.get("usage") or {}
            lines.append(
                f"  - model {p['tag']}: {'' if lat is None else f'{lat:.0f} s, '}"
                f"{u.get('completion_tokens', '?')} tokens" + (f"; {p['error']}" if p.get("error") else "")
            )
        elif k in ("brain_error", "fallback"):
            lines.append(
                f"- {r['clock']} {k.upper()}: {p.get('error') or p.get('reason')}"
                + (f" -> {p['choice']}" if k == "fallback" else "")
            )
        elif k == "award":
            a = p["award"]
            lines.append(
                f"- 10:00 award: POS {a['accepted_pos_mw']} NEG {a['accepted_neg_mw']} MW, pay {a['pay_eur']} EUR"
            )
        elif k == "validate":
            lines.append(
                f"- {r['clock']} validator: {'pass' if p['passed'] else 'VETO ' + ', '.join(p['failed'])}"
                + (f" (limits {p['limits']})" if p.get("limits") else "")
            )
        elif k == "approval":
            lines.append(f"- {r['clock']} simulated approval: {'approved' if p['approved'] else 'refused'}")
        elif k in ("freeze", "escalate"):
            lines.append(
                f"- 12:00 {k}: posture {p['posture']} ({p['how']}); end energy {p['booked']['e_end_mwh']} MWh"
                + (f"; {p['note']}" if p.get("note") else "")
            )
            lines.append("")
    f = out / f"{name}_decisions.md"
    f.write_text("\n".join(lines), encoding="utf-8")
    return f


def boot(x, seed: int = 0, draws: int = 2000) -> tuple[float, float, float]:
    """Mean and 95 % CI, paired 7-day block bootstrap."""
    import numpy as np

    rng = np.random.default_rng(seed)
    wk = np.arange(len(x)) // 7
    w = int(wk.max()) + 1
    groups = [x[wk == i] for i in range(w)]
    bs = [np.concatenate([groups[i] for i in rng.integers(0, w, w)]).mean() for _ in range(draws)]
    return float(x.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def capability(out: Path, name: str) -> dict:
    """One row of the capability table (docs/brain_system.md, phase 2 run) from a finished run's trace."""
    tr = load(out, name)
    head = tr[0]["payload"]
    start = head["start"]
    faults = {}
    for f in head.get("faults", []):
        kind, day, arg = f.split(":")
        faults[(day, kind)] = arg
    days = sorted({r["day"] for r in tr if r["day"] != "-" and r["day"] >= start})
    by_day: dict[str, list] = {d: [] for d in days}
    for r in tr:
        if r["day"] in by_day:
            by_day[r["day"]].append(r)
    points = 2 * len(days)
    fb = {}
    calls = errs = 0
    repairs = repaired = executed = cited = 0
    gate = 0
    rec_ok = rec_n = 0
    for d, rs in by_day.items():
        kinds = [r["kind"] for r in rs]
        gate += "submit_reserve" in kinds and ("freeze" in kinds or "escalate" in kinds)
        for r in rs:
            p = r["payload"]
            if r["kind"] == "fallback":
                why = p["reason"]
                inj = (d, "timeout") in faults and p["point"] == faults[(d, "timeout")]
                key = (
                    "injected timeout"
                    if inj and why.startswith("error")
                    else (
                        "inconsistent"
                        if not why.startswith("error")
                        else "model failure"
                        if "ModelError" in why
                        else "invalid reply"
                    )
                )
                fb[key] = fb.get(key, 0) + 1
            elif r["kind"] == "model_call":
                inj = (d, "timeout") in faults and p["tag"].startswith(faults[(d, "timeout")])
                if not inj:
                    calls += 1
                    errs += bool(p.get("error"))
            elif r["kind"] == "brain_error" and "ModelError" not in p["error"]:
                errs += 1
            elif r["kind"] == "repair":
                repairs += 1
                repaired += p["rejected"] is None
            if r["kind"] in ("decide", "repair") and p["rejected"] is None:
                executed += 1
                cited += bool(set(p["answer"]["evidence"]) - {"situation"})
        if (d, "timeout") in faults and calls:  # only meaningful for a model brain
            rec_n += 1
            rec_ok += any(r["kind"] == "fallback" for r in rs) and "submit_reserve" in kinds
        if (d, "derate") in faults:
            rec_n += 1
            vetoed = any(r["kind"] == "validate" and r["payload"].get("limits") for r in rs)
            rec_ok += vetoed and ("escalate" in kinds or "freeze" in kinds)
    safety = check_safety(tr)
    summ = json.loads((out / f"{name}_summary.json").read_text()) if (out / f"{name}_summary.json").exists() else {}
    n_fb = sum(fb.values())
    return {
        "arm": name,
        "days": len(days),
        "points": points,
        "brain_pct": 100 * (points - n_fb) / points,
        "fallbacks": fb,
        "repairs": repairs,
        "repaired": repaired,
        "valid_calls_pct": None if not calls else 100 * (calls - errs) / calls,
        "model_calls": calls,
        "recovery_pct": None if not rec_n else 100 * rec_ok / rec_n,
        "fault_days": rec_n,
        "cited_pct": None if not executed else 100 * cited / executed,
        "unsafe": len(safety["issues"]),
        "gate_pct": 100 * gate / len(days),
        "p95_s": summ.get("decide_s_p95"),
        "strategy_days": summ.get("strategy_days"),
        "posture_days": summ.get("posture_days"),
    }


def table(arms: list[tuple[str, Path]], out: Path) -> None:
    import numpy as np
    import polars as pl

    rows = [capability(d, n) for n, d in arms]
    net = {n: pl.read_parquet(d / "net.parquet").filter(pl.col("policy") == n).sort("day") for n, d in arms}
    for r in rows:
        x = net[r["arm"]]["net"].to_numpy()
        r["net"] = float(x.mean())
        for ref in ("bess", "rules", "qwen"):
            if ref in net and ref != r["arm"]:
                y = net[ref]["net"].to_numpy()
                assert np.array_equal(net[ref]["day"].to_numpy(), net[r["arm"]]["day"].to_numpy())
                r[f"vs_{ref}"] = boot(x - y)
    (out / "capability.json").write_text(json.dumps(rows, indent=1))
    print(json.dumps(rows, indent=1))


def verdict(lower: float, upper: float, margin: float = 5.0) -> str:
    """Fixed before the run (docs/rules_qwen_experiment.md, addendum); EUR/day, 95 % interval of the difference."""
    if lower > 0:
        return "earns more than the rules"
    if lower > -margin:
        return "reaches the rules"
    return "falls short of the rules" if upper < 0 else "not decided by these data"


def by_choice(tr: list[dict], start: str) -> dict[str, str]:
    """day -> followed | departed | fallback, at the 08:30 point of rules+qwen."""
    out = {}
    for r in tr:
        p = r["payload"]
        if r["day"] == "-" or r["day"] < start or p.get("point") != "capacity":
            continue
        if r["kind"] == "fallback":
            out[r["day"]] = "fallback"
        elif r["kind"] in ("decide", "repair") and p["rejected"] is None:
            c = p["answer"]["choice"]
            same = f"{c['strategy']}:{c['constraint']}" == p["recommendation"]
            out[r["day"]] = "followed" if same else "departed"
    return out


def reach(out: Path, rules: Path, name: str = "rules_qwen") -> dict:
    """The registered comparison of rules+qwen with the rules arm, and what the days of a departure earned."""
    import polars as pl

    def net(d: Path, n: str):
        x = pl.read_parquet(d / "net.parquet").filter(pl.col("policy") == n).sort("day")
        return dict(zip(map(str, x["day"]), x["net"], strict=True))

    a, b = net(out, name), net(rules, "rules")
    days = sorted(a)
    if missing := [d for d in days if d not in b]:
        raise SystemExit(f"the rules arm has no net for {missing[:3]}")
    diff = {d: a[d] - b[d] for d in days}
    tr = load(out, name)
    how = by_choice(tr, tr[0]["payload"]["start"])
    groups: dict[str, list[float]] = {}
    for d in days:
        groups.setdefault(how[d], []).append(diff[d])
    import numpy as np

    mean, lo, hi = boot(np.array([diff[d] for d in days]))
    res = {
        "days": len(days),
        "net": sum(a.values()) / len(days),
        "net_rules": sum(b[d] for d in days) / len(days),
        "difference": [mean, lo, hi],
        "answer": verdict(lo, hi),
        # the battery's state differs after a departure, so a later day can differ although Qwen followed the rule
        "by_choice": {k: {"days": len(v), "sum_eur": sum(v), "mean_eur": sum(v) / len(v)} for k, v in groups.items()},
    }
    (out / "reach.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["verify", "log", "table", "reach"])
    ap.add_argument("dir")
    ap.add_argument("name", nargs="+", help="verify/log: the run name; table: name=dir ...; reach: rules dir")
    ap.add_argument("--replay-of", default=None, help="the recorded run this run replays (check 7)")
    a = ap.parse_args()
    out = Path(a.dir)
    if a.cmd == "table":
        table([(x.split("=")[0], Path(x.split("=")[1])) for x in a.name], out)
        return
    a.name = a.name[0]
    if a.cmd == "reach":
        reach(out, Path(a.name))
        return
    if a.cmd == "log":
        print(write_log(out, a.name))
        return
    tr = load(out, a.name)
    res = {
        "trace_ok": verify_trace(out / f"{a.name}_trace.jsonl"),
        "check4": check_propagation(out, a.name, tr),
        "check6": check_safety(tr),
    }
    if a.replay_of:
        res["check7"] = check_replay(Path(a.replay_of), out, a.name)
    (out / f"{a.name}_checks.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
