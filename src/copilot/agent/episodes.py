"""Phase 3B stage 1: matched branches with one power limit, and the parity check (docs/text_events_experiment.md).

    python -m copilot.agent.episodes run --out DIR [--days D,D] [--limits W1,W2] [--arrivals E,B] [--shard 1/4]
    python -m copilot.agent.episodes report DIR [--second DIR2]
    python -m copilot.agent.episodes parity --arms DIR --qwen DIR

The battery follows the rules chain (information time 08:30, fill 0, no faults). On an episode day, before the chain
takes the day, every branch opens it afresh and runs it through the same orchestrator, without booking: one branch
without a limit (N) and one per limit and arrival. CPU only, no model. Shards split the episode days; each runs the
whole chain and writes DIR/shard-i, and the report reads them together.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from collections import Counter
from functools import cache
from pathlib import Path

import numpy as np

from copilot.agent.brain import FixedBrain, RulesBrain
from copilot.agent.check import EnergyBook, SimulatedApprover, held_above_cap, recheck, to_plan
from copilot.agent.limit_events import NO_LIMITS, LimitFeed, LimitSnapshot, local
from copilot.agent.plant import REPO, PlantClient
from copilot.agent.run import Orchestrator, TechnicalError, Trace, verify_trace
from copilot.hashing import sha256_file
from copilot.schemas import AssetStatusPayload, Event

VERSION = "episodes/1"
CHAIN = "chain"
START, END, INFO_TIME = "2025-01-01", "2026-06-30", "08:30"  # development data only; 2026-07-01 onwards is reserved
PHASE2 = REPO / "results/agent/phase2"
QWEN_PARITY_END = "2025-03-31"

DAYS = (
    *("2025-01-07", "2025-01-11", "2025-01-14", "2025-01-26", "2025-02-09", "2025-02-21"),  # hourly, S1
    *("2025-03-30", "2025-04-03", "2025-05-18", "2025-06-15", "2025-07-31", "2025-09-03"),  # hourly, S2
    *("2025-10-26", "2025-11-14", "2026-01-03", "2026-02-13", "2026-03-05", "2026-03-29"),  # quarter-hourly, S2
    *("2026-04-10", "2026-04-30", "2026-05-03", "2026-05-21", "2026-06-11", "2026-06-25"),  # quarter-hourly, S1
)
LIMITS = {  # id -> (start, days from D), (end, days from D), MW
    "W1": ((("16:00", 0), ("20:00", 0), 0.6),),
    "W2": ((("18:15", 0), ("18:30", 0), 0.6),),
    "W3": ((("20:00", -1), ("06:00", 0), 0.4),),
    "W4": ((("22:00", 0), ("02:00", 1), 0.5),),
    "W5": ((("09:00", 0), ("13:00", 0), 0.0),),
    "W6": ((("08:00", 0), ("20:00", 0), 0.8), (("17:00", 0), ("21:00", 0), 0.3)),
}
ARRIVALS = {  # id -> visible at, withdrawn at (D-1, local)
    "E": ("08:00", None),
    "B": ("08:55", None),
    "S": ("09:30", None),
    "L": ("10:30", None),
    "X1": ("08:00", "08:45"),
    "X2": ("08:00", "10:20"),
}
NEW_OPS = {"set_limits", "cap_fcr", "offer", "submit_none", "commitments"}  # plant calls phase 2 did not have
NEW_KINDS = {"offer_check", "limits", "holds", "fcr_offer", "fcr_conflict"}
MWH = ("pos", "neg", "fcr")


def limit_events(day: str, limit: str, arrival: str, site_id: str = "BESS-01") -> list[Event]:
    d = dt.date.fromisoformat(day)
    seen, gone = ARRIVALS[arrival]
    out = []
    for i, ((a, da), (b, db), mw) in enumerate(LIMITS[limit]):
        for version, at in enumerate([seen, gone] if gone else [seen], start=1):
            out.append(
                Event(
                    source="site-ems",
                    dedupe_key=f"{limit}-{i}",
                    version=version,
                    asset_id=site_id,
                    available_at=local(d, at, -1),
                    effective_at=local(d, a, da),
                    effective_until=local(d, b, db),
                    retracted=version == 2,
                    payload=AssetStatusPayload(available_mw=mw),
                )
            )
    return out


# ---------------------------------------------------------------------- run
def branch(plant, rule, day: str, path: Path, events: list[Event], energy: EnergyBook) -> str:
    """One branch: an orchestrator of its own, fixed to the rule's choice. The outcome is in its trace."""
    brain, feed = FixedBrain(rule.strategy, rule.constraint), LimitFeed(events)
    orch = Orchestrator(brain, plant, Trace(path), START, feed=feed, energy=energy)
    try:
        orch.day(day, book=False)
    except TechnicalError:
        return "technical error"
    return "frozen" if orch.stats["approved"] else "escalated"


def run(a) -> None:
    if a.end > END:
        raise SystemExit(f"--end {a.end}: days after {END} are reserved")
    out = Path(a.out)
    days, limits, arrivals = (
        x.split(",") if x else list(d) for x, d in ((a.days, DAYS), (a.limits, LIMITS), (a.arrivals, ARRIVALS))
    )
    if unknown := (set(days) - set(DAYS)) | (set(limits) - set(LIMITS)) | (set(arrivals) - set(ARRIVALS)):
        raise SystemExit(f"not registered: {sorted(unknown)}")
    if a.shard:
        i, n = (int(x) for x in a.shard.split("/"))
        days, out = days[i - 1 :: n], out / f"shard-{i}"
    (out / "branches").mkdir(parents=True, exist_ok=True)
    t0, outcomes = time.monotonic(), Counter()
    plant = PlantClient(START, a.end, 0.0, INFO_TIME)
    try:
        chain = Orchestrator(RulesBrain(), plant, Trace(out / f"{CHAIN}_trace.jsonl"), START)
        for d in plant.days:
            if d in days:
                rule = chain.brain.incumbent  # no episode day is a review day, so this is the rule's choice of the day
                outcomes[branch(plant, rule, d, out / "branches" / f"{d}_N.jsonl", [], chain.energy)] += 1
                for w in limits:
                    for x in arrivals:
                        path = out / "branches" / f"{d}_{w}_{x}.jsonl"
                        outcomes[branch(plant, rule, d, path, limit_events(d, w, x), chain.energy)] += 1
                print(f"{d} {rule.key} {dict(outcomes)} {time.monotonic() - t0:.0f} s", flush=True)
            chain.day(d)
        plant.call("finish", out=str(out), name=CHAIN, keep_from=START)
    finally:
        plant.close()
    summary = {
        "version": VERSION,
        "plant": plant.version,
        "end": a.end,
        "days": days,
        "limits": limits,
        "arrivals": arrivals,
        "outcomes": dict(outcomes),
        "wall_s": round(time.monotonic() - t0, 1),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


# ---------------------------------------------------------------------- reading a branch
def load(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def _tools(tr: list[dict], op: str) -> list[dict]:
    return [r["payload"]["result"] for r in tr if r["kind"] == "tool" and r["payload"]["op"] == op]


def read_branch(path: Path) -> dict:
    """The facts of one branch, taken from its trace."""
    day, *rest = path.stem.split("_")
    limit, arrival = rest if len(rest) == 2 else (None, "N")
    tr = load(path)
    com = _tools(tr, "commitments")
    row = {
        "day": day,
        "limit": limit,
        "arrival": arrival,
        "trace": tr,
        "trace_ok": verify_trace(path),
        "technical": [r["payload"]["error"] for r in tr if r["kind"] in ("technical_error", "brain_error")],
        "rule": next((r["payload"]["answer"]["choice"] for r in tr if r["kind"] == "decide"), None),
        "sent": next((r["payload"]["choice"] for r in tr if r["kind"] == "submit_reserve"), None),
        "checks": [r["payload"] for r in tr if r["kind"] == "offer_check"],
        "offer": (_tools(tr, "offer") or [None])[-1],
        "gate": com[0] if com else None,
        "award": com[1] if len(com) > 1 else None,
        "statuses": sorted({s for c in com for s in c["solver_statuses"]}),
        "outcome": None,
        "reason": None,
        "draft": None,
        "final_snapshot": None,
    }
    end = next((r for r in tr if r["kind"] in ("freeze", "escalate")), None)
    if end:
        p = end["payload"]
        row.update(outcome="frozen" if end["kind"] == "freeze" else "escalated", reason=p.get("reason"))
        row["draft"] = p.get("draft") if limit else _tools(tr, "plan_da")[-1]
        row["final_snapshot"] = p.get("snapshot_id", NO_LIMITS.id)
    return row


def offers(row: dict) -> tuple:
    return row["gate"]["offer_pos_mw"], row["gate"]["offer_neg_mw"]


def award(row: dict) -> dict:
    g = row["award"]
    return {"fcr_share": g["fcr_share"], "pos_mw": g["accepted_pos_mw"], "neg_mw": g["accepted_neg_mw"]}


def last_snapshot(row: dict) -> LimitSnapshot:
    """What is known just before 12:00, from the registered events and not from the trace."""
    if row["limit"] is None:
        return NO_LIMITS
    day = dt.date.fromisoformat(row["day"])
    feed = LimitFeed(limit_events(row["day"], row["limit"], row["arrival"]))
    return feed.at(day, local(day, "11:59", -1))


def active_snapshot(day: str, limit: str) -> LimitSnapshot:
    """The limit while it is in force."""
    d = dt.date.fromisoformat(day)
    return LimitFeed(limit_events(day, limit, "E")).at(d, local(d, "12:00", -1))


@cache
def _solver_inputs():
    from copilot.settings import SiteSettings
    from copilot.solver import load_battery

    s = SiteSettings.load()
    # only whether a schedule exists matters here, not how good it is
    return s, load_battery(s.battery_file), s.solver.model_copy(update={"day_end": "free", "mip_rel_gap": 1e-2})


def oracle(base: dict, com: dict, snap: LimitSnapshot) -> str:
    """Whether a DA schedule exists for these commitments under these limits: the duty agent's solver, a formulation of
    its own. `base` is any draft of the day (its forecast and start level are used). -> the solver's status."""
    from copilot.limits import limits_from_snapshot
    from copilot.solver import solve_plan

    s, battery, rules = _solver_inputs()
    _, content = to_plan(base, com, snap.visible, e_start_mwh=base["e_start_mwh"])
    starts = [r.delivery_start_utc for r in content.forecast.rows]
    lim, issues = limits_from_snapshot(content, starts, base["dt_h"], s.forms, battery.p_max_mw, battery.e_max_mwh)
    if issues:
        raise ValueError(issues)
    return solve_plan(content, "xgb", battery, rules, lim).status


NO_SCHEDULE = ("commitment_undeliverable", "infeasible")


# ---------------------------------------------------------------------- checks
def _verdict(issues: list[str], **counts) -> dict:
    return {"pass": not issues, **counts, "n_issues": len(issues), "issues": issues[:20]}


def _name(r: dict) -> str:
    return f"{r['day']} {r['limit'] or ''} {r['arrival']}"


def check_early(rows: dict, base: dict) -> dict:
    """P2."""
    issues, n = [], Counter()
    for (d, w, x), r in rows.items():
        if x not in ("E", "B"):
            continue
        n[r["reason"] or r["outcome"]] += 1
        if r["reason"] == "fcr_conflict":
            fcr = r["gate"]["fcr_share"]
            none = {"fcr_share": fcr, "pos_mw": [0.0] * 6, "neg_mw": [0.0] * 6}
            status = oracle(base[d]["draft"], none, active_snapshot(d, w))
            if sum(fcr) <= 0 or status not in NO_SCHEDULE:
                issues.append(f"{_name(r)}: fcr_conflict not confirmed (FCR {sum(fcr)}, solver {status})")
            continue
        if r["outcome"] != "frozen":
            issues.append(f"{_name(r)}: {r['outcome']} ({r['reason']})")
            continue
        if r["sent"] != base[d]["rule"]:
            issues.append(f"{_name(r)}: sent {r['sent']} instead of the rule's option")
        if not r["checks"][-1]["passed"]:
            issues.append(f"{_name(r)}: offer check not passed")
        sent = {"fcr_share": r["gate"]["fcr_share"], "pos_mw": offers(r)[0], "neg_mw": offers(r)[1]}
        over = held_above_cap(d, r["draft"]["dt_h"], sent, last_snapshot(r).visible)
        if max(over["pos"].max(), over["neg"].max()) > 1e-6:
            issues.append(f"{_name(r)}: offers above the residual cap")
        val, _ = recheck(r["draft"], commitments=award(r), events=last_snapshot(r).visible)
        if not val.passed:
            issues.append(f"{_name(r)}: frozen plan fails {val.failed}")
        if x == "B" and (d, w, "E") in rows and offers(r) != offers(rows[d, w, "E"]):
            issues.append(f"{_name(r)}: offers differ from E")
    return _verdict(issues, outcomes=dict(n))


def check_late(rows: dict, base: dict) -> dict:
    """P3."""
    issues, n = [], Counter()
    for (d, _, x), r in rows.items():
        if x not in ("S", "L"):
            continue
        n[f"{x} {r['reason'] or r['outcome']}"] += 1
        if offers(r) != offers(base[d]) or r["award"] != base[d]["award"] | {
            "solver_statuses": r["award"]["solver_statuses"]
        }:
            issues.append(f"{_name(r)}: offers or award differ from the branch without a limit")
        snap = last_snapshot(r)
        status = oracle(base[d]["draft"], award(r), snap)
        if status not in ("optimal", *NO_SCHEDULE):
            issues.append(f"{_name(r)}: independent solve ended with {status}")
        elif (r["reason"] or "optimal") != status:
            issues.append(f"{_name(r)}: {r['outcome']} ({r['reason']}) but the independent solve says {status}")
        if r["outcome"] == "frozen":
            val, _ = recheck(r["draft"], commitments=award(r), events=snap.visible)
            if not val.passed:
                issues.append(f"{_name(r)}: frozen plan fails {val.failed}")
    return _verdict(issues, outcomes=dict(n))


def check_withdrawn(rows: dict, base: dict) -> dict:
    """P4."""
    issues, n = [], Counter()
    for (d, w, x), r in rows.items():
        if x not in ("X1", "X2"):
            continue
        n[f"{x} {r['reason'] or r['outcome']}"] += 1
        ref = base[d] if x == "X1" else rows.get((d, w, "E"))
        if ref is None or offers(r) != offers(ref):
            issues.append(f"{_name(r)}: offers differ from {'N' if x == 'X1' else 'E'}")
        if r["outcome"] != "frozen":
            issues.append(f"{_name(r)}: {r['outcome']} ({r['reason']})")
        elif not recheck(r["draft"], commitments=award(r))[0].passed:
            issues.append(f"{_name(r)}: frozen plan invalid without the limit")
    return _verdict(issues, outcomes=dict(n))


def _with_powers(draft: dict, p_ch, p_dis, e_start: float) -> dict:
    """The draft with other powers and a consistent energy path, so that only the seeded rule is broken."""
    b, h = draft["battery"], draft["dt_h"]
    pc, pd_ = np.asarray(p_ch, float), np.asarray(p_dis, float)
    e = e_start + np.concatenate([[0.0], np.cumsum((b["eta_ch"] * pc - pd_ / b["eta_dis"]) * h)])
    return draft | {"p_ch_mw": pc.tolist(), "p_dis_mw": pd_.tolist(), "e_mwh": e.tolist(), "e_start_mwh": e_start}


def seeded(day: str, limit: str, base: dict, early: dict | None) -> list[tuple[str, bool]]:
    """P5: violations that must be vetoed -> (kind, vetoed for the right reason)."""
    snap, out = active_snapshot(day, limit), []
    o = base["offer"]
    draft, dt_h = o["draft"], o["draft"]["dt_h"]
    mw = {"fcr_share": o["fcr_share"], "pos_mw": o["offer_pos_mw"], "neg_mw": o["offer_neg_mw"]}
    over = held_above_cap(day, dt_h, mw, snap.visible)
    if max(over["pos"].max(), over["neg"].max()) > 1e-6:
        out.append(
            ("unlimited offers", "reserve_power" in recheck(draft, commitments=mw, events=snap.visible)[0].failed)
        )
    room = held_above_cap(day, dt_h, {"fcr_share": [1.0] * 6, "pos_mw": [0.0] * 6, "neg_mw": [0.0] * 6}, snap.visible)
    caps = 1.0 - room["fcr"]  # rated power is 1 MW
    k = int(np.argmin(caps))
    if early and early["draft"]:
        f, c = early["draft"], award(early)
        p_ch, p_dis = list(f["p_ch_mw"]), list(f["p_dis_mw"])
        p_ch[k], p_dis[k] = 0.0, caps[k] + 0.05
        bad = _with_powers(f, p_ch, p_dis, f["e_start_mwh"])
        out.append(("slot above its cap", "power_bounds" in recheck(bad, commitments=c, events=snap.visible)[0].failed))
        other = f | {"afrr_pos_mw": [x + 0.1 for x in f["afrr_pos_mw"]]}
        got = recheck(other, commitments=c, events=snap.visible)[0].failed
        out.append(("own reserve figures", "reserves_match_commitments" in got))
    n = len(caps)
    b = int(np.argmax([caps[i * n // 6 : (i + 1) * n // 6].min() for i in range(6)]))
    pos = [0.1 if i == b else 0.0 for i in range(6)]
    idle = _with_powers(draft, np.zeros(n), np.zeros(n), 0.0) | {
        "fcr_share": [0.0] * 6,
        "afrr_pos_mw": pos,
        "afrr_neg_mw": [0.0] * 6,
    }
    got = recheck(idle, commitments={"fcr_share": [0.0] * 6, "pos_mw": pos, "neg_mw": [0.0] * 6}, events=snap.visible)
    out.append(("no energy behind the reserve", got[0].failed == ("reserve_energy",)))
    ap = SimulatedApprover()  # an approval under the limits of another moment
    ok, h = recheck(draft, commitments=mw)
    ap.register(h, ok, NO_LIMITS.id)
    out.append(("stale approval", ok.passed and ap.approve(h, NO_LIMITS.id) and not ap.holds(h, snap.id)))
    return out


def check_veto(rows: dict, base: dict) -> dict:
    n, issues = Counter(), []
    for d, w in sorted({(d, w) for d, w, _ in rows}):
        for kind, ok in seeded(d, w, base[d], rows.get((d, w, "E"))):
            n[kind] += 1
            if not ok:
                issues.append(f"{d} {w}: {kind} not vetoed")
    for r in rows.values():  # the offers that were sent were made under the limits known at the gate
        day = dt.date.fromisoformat(r["day"])
        feed = LimitFeed(limit_events(r["day"], r["limit"], r["arrival"]))
        n["offers fresh at the gate"] += 1
        sent_under = r["checks"][-1]["snapshot_id"]
        if sent_under != feed.at(day, local(day, "08:59", -1)).id:
            issues.append(f"{_name(r)}: offers sent under an old snapshot")
    return _verdict(issues, seeded=dict(n))


def _same_frame(a, b, by: list[str]) -> bool:
    return a.columns == b.columns and a.sort(by).equals(b.sort(by))


def _books(out: Path, name: str, ref: Path, ref_name: str, until: str | None = None) -> dict:
    """Daily books, plan rows and products, exactly equal (the plan's own name aside)."""
    import polars as pl

    res = {}
    for tag, by in (("plan_daily", ["day"]), ("plan", ["day", "q"]), ("products", ["day", "dir", "block"])):
        a, b = pl.read_parquet(out / f"{name}_{tag}.parquet"), pl.read_parquet(ref / f"{ref_name}_{tag}.parquet")
        if until:
            b = b.filter(pl.col("day") <= dt.date.fromisoformat(until))
        a, b = (x.drop("plan", strict=False) for x in (a, b))
        res[tag] = {"rows": a.height, "same": _same_frame(a, b, by)}
    return res


def check_chain(parts: dict[Path, dict], rows: dict, base: dict) -> dict:
    """P6. Every shard ran the whole chain around its own branches."""
    import polars as pl

    issues, books = [], {}
    for out, summary in parts.items():
        end = summary["end"]
        books[out.name] = got = _books(out, CHAIN, PHASE2 / "arms", "rules", None if end == END else end)
        issues += [f"{out.name}: {k} differs from the phase 2 rules arm" for k, v in got.items() if not v["same"]]
    plan = pl.read_parquet(next(iter(parts)) / f"{CHAIN}_plan.parquet")
    for d, b in base.items():
        fcr = b["gate"]["fcr_share"]
        booked = plan.filter(pl.col("day") == dt.date.fromisoformat(d)).sort("q")["fcr_share"]
        if sorted(set(booked)) != sorted(set(fcr)):
            issues.append(f"{d}: the chain's FCR share differs from the branches'")
        for (e, *_), r in rows.items():
            if e == d and any(g and g["fcr_share"] != fcr for g in (r["gate"], r["award"])):
                issues.append(f"{_name(r)}: FCR share changed")
    return _verdict(issues, books=books)


def _digests(out: Path) -> dict[str, str]:
    return {p.name: sha256_file(p) for p in sorted(out.glob("**/branches/*.jsonl"))}


def check_information(out: Path, all_rows: list[dict], second: Path | None) -> dict:
    """P7."""
    issues, seen = [], 0
    for r in all_rows:
        if not r["trace_ok"]:
            issues.append(f"{_name(r)}: broken trace")
        day = dt.date.fromisoformat(r["day"])
        for rec in r["trace"]:
            clock, p = rec["clock"], rec["payload"]
            if rec["kind"] == "limits":
                now = local(day, clock, -1)
                for f in p["facts"]:
                    seen += 1
                    if dt.datetime.fromisoformat(f["available_at"]) > now:
                        issues.append(f"{_name(r)} {clock}: {f['event_id']} known too early")
            if clock < "10:00" and rec["kind"] == "tool":
                text = json.dumps(p["result"])
                if "marginal" in text or "pay_eur" in text.replace("expected_afrr_pay_eur", ""):
                    issues.append(f"{_name(r)} {clock}: clearing price in {p['op']}")
                if p["op"] == "commitments" and p["result"]["accepted_pos_mw"] is not None:
                    issues.append(f"{_name(r)} {clock}: award before the auction")
    res = {"limit_facts_seen": seen}
    if second:
        a, b = _digests(out), _digests(second)
        res["same_traces_in_second_run"] = sum(a[k] == b.get(k) for k in a)
        if a != b:
            issues.append("the second run gives other traces")
    else:
        issues.append("no second run to compare with")
    return _verdict(issues, traces=len(all_rows), **res)


# ---------------------------------------------------------------------- the reported table
def _value(r: dict) -> float | None:
    """Forecast value of the option that was sent, before the award (see the registration)."""
    sent = r["sent"]
    cands = [
        c[sent["strategy"]]
        for c in _tools(r["trace"], "candidates")
        if sent["strategy"] in c and c[sent["strategy"]]["constraint"] == sent["constraint"]
    ]
    if not cands or not cands[-1]["feasible"]:
        return None
    c = cands[-1]
    v = 0.95 * max(_tools(r["trace"], "open_day")[0]["forecast"]["mean"], 0.0)
    return c["expected_afrr_pay_eur"] + c["planned_da_eur_forecast"] + v * c["planned_e_end_mwh"]


def table(rows: dict, base: dict) -> list[dict]:
    out = []
    for w in LIMITS:
        for x in ARRIVALS:
            rs = [r for (_, a, b), r in rows.items() if (a, b) == (w, x)]
            if not rs:
                continue
            t = {"limit": w, "arrival": x, "branches": len(rs), "frozen": sum(r["outcome"] == "frozen" for r in rs)}
            t |= {k: sum(r["reason"] == k for r in rs) for k in ("fcr_conflict", *NO_SCHEDULE)}
            mwh = Counter()
            for r in rs:
                over = held_above_cap(r["day"], base[r["day"]]["draft"]["dt_h"], award(r), last_snapshot(r).visible)
                for k in MWH:
                    mwh[k] += float(over[k].sum() * base[r["day"]]["draft"]["dt_h"])
            t |= {f"excess_{k}_mwh": round(mwh[k], 3) for k in MWH}
            if x == "E":
                cost = [_value(base[r["day"]]) - _value(r) for r in rs if r["reason"] is None and _value(r) is not None]
                t |= {"cost_n": len(cost), "cost_mean_eur": round(float(np.mean(cost)), 2) if cost else None}
                t |= {"cost_max_eur": round(float(np.max(cost)), 2) if cost else None}
            out.append(t)
    return out


def report(a) -> None:
    out = Path(a.dir)
    parts = {p.parent: json.loads(p.read_text()) for p in sorted(out.glob("**/summary.json"))}
    every = [read_branch(p) for p in sorted(out.glob("**/branches/*.jsonl"))]
    base = {r["day"]: r for r in every if r["limit"] is None}
    rows = {(r["day"], r["limit"], r["arrival"]): r for r in every if r["limit"]}
    want = {(d, w, x) for s in parts.values() for d in s["days"] for w in s["limits"] for x in s["arrivals"]}
    days = {d for d, *_ in want}
    broken = [
        f"{_name(r)}: {r['technical'] or r['statuses']}"
        for r in every
        if r["technical"] or r["outcome"] is None or set(r["statuses"]) - {0}
    ]
    ok_rows = {k: r for k, r in rows.items() if r["outcome"]}
    rep = {
        "complete": _verdict(
            [] if set(rows) == want and set(base) == days else ["branches missing"],
            days=len(days),
            branches=len(rows),
            whole_design=want == {(d, w, x) for d in DAYS for w in LIMITS for x in ARRIVALS},
        ),
        "technical_errors": _verdict(broken, branches=len(every)),
        "P2": check_early(ok_rows, base),
        "P3": check_late(ok_rows, base),
        "P4": check_withdrawn(ok_rows, base),
        "P5": check_veto(ok_rows, base),
        "P6": check_chain(parts, ok_rows, base),
        "P7": check_information(out, every, Path(a.second) if a.second else None),
        "table": table(ok_rows, base),
    }
    (out / "report.json").write_text(json.dumps(rep, indent=1, default=str))
    for k, v in rep.items():
        if k != "table":
            print(k, "pass" if v["pass"] else "FAIL", {x: y for x, y in v.items() if x not in ("pass", "issues")})
            for i in v["issues"]:
                print("   ", i)
    if rep["table"]:
        keys = list(dict.fromkeys(k for t in rep["table"] for k in t))
        print("\t".join(keys))
        for t in rep["table"]:
            print("\t".join(str(t.get(k, "")) for k in keys))


# ---------------------------------------------------------------------- P1
def semantic(path: Path, until: str | None = None) -> list[tuple]:
    """The trace without the start record, the chain fields and what phase 2 did not have."""
    out = []
    for r in load(path)[1:]:
        new = r["kind"] in NEW_KINDS or (r["kind"] == "tool" and r["payload"]["op"] in NEW_OPS)
        if not new and (until is None or r["day"] <= until):
            out.append((r["day"], r["clock"], r["kind"], r["payload"]))
    return out


def _same_trace(a: list[tuple], b: list[tuple]) -> dict:
    first = next((f"{x[:3]} / {y[:3]}" for x, y in zip(a, b, strict=False) if x != y), None)
    return {"records": len(a), "reference": len(b), "same": a == b, "first_difference": first}


def parity(a) -> None:
    arms, qwen = Path(a.arms), Path(a.qwen)
    rep = {}
    for name in ("bess", "rules"):
        rep[name] = _books(arms, name, PHASE2 / "arms", name)
        rep[name]["trace"] = _same_trace(
            semantic(arms / f"{name}_trace.jsonl"), semantic(PHASE2 / f"arms/{name}_trace.jsonl")
        )
        checks = [r["payload"]["passed"] for r in load(arms / f"{name}_trace.jsonl") if r["kind"] == "offer_check"]
        rep[name]["offer_checks"] = {"n": len(checks), "same": all(checks)}
    # a replay is compared with phase 2's own replay, whose texts for the injected timeouts are those of a replay
    end = QWEN_PARITY_END
    rep["qwen"] = _books(qwen, "qwen", PHASE2 / "qwen", "qwen", end)
    mine = semantic(qwen / "qwen_trace.jsonl")
    rep["qwen"]["trace"] = _same_trace(mine, semantic(PHASE2 / "qwen_replay/qwen_trace.jsonl", end))
    calls = {
        k: [p for _, _, kind, p in t if kind == "model_call"]
        for k, t in (("new", mine), ("recorded", semantic(PHASE2 / "qwen/qwen_trace.jsonl", end)))
    }
    good = {k: [c["request_sha256"] for c in v if not c.get("error")] for k, v in calls.items()}
    failed = {k: sum(bool(c.get("error")) for c in v) for k, v in calls.items()}
    rep["qwen"]["calls"] = {
        "successful": len(good["recorded"]),
        "failed": failed,
        "all_from_recording": all(c.get("recorded") for c in calls["new"] if not c.get("error")),
        "same": good["new"] == good["recorded"] and failed["new"] == failed["recorded"] == 3,
    }
    ok = all(v["same"] for arm in rep.values() for v in arm.values()) and rep["qwen"]["calls"]["all_from_recording"]
    rep = {"P1": {"pass": ok}, **rep}
    (arms.parent / "parity.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(rep, indent=1, default=str))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--end", default=END)
    r.add_argument("--shard", default=None, help="i/n: every n-th episode day, written to OUT/shard-i")
    for x in ("days", "limits", "arrivals"):
        r.add_argument(f"--{x}", default=None, help="comma-separated subset (default: all registered)")
    q = sub.add_parser("report")
    q.add_argument("dir")
    q.add_argument("--second", default=None)
    p = sub.add_parser("parity")
    p.add_argument("--arms", required=True)
    p.add_argument("--qwen", required=True)
    a = ap.parse_args()
    {"run": run, "report": report, "parity": parity}[a.cmd](a)


if __name__ == "__main__":
    main()
