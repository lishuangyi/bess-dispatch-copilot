"""Phase 3D stage 1: scripted messages on the 24 episode days (docs/confirm_release_experiment.md, the addition).

    python -m copilot.agent.hold_episodes run --out DIR [--days D,D] [--scripts H,R] [--shard 1/8]
    python -m copilot.agent.hold_episodes empty --out DIR
    python -m copilot.agent.hold_episodes report DIR [--second DIR2]

As phase 3B's episodes: the rules chain, and on an episode day matched branches that are not booked. The limits come as
messages with scripted readers and pass through the ledger of holds. No model and no person; confirmations are
simulated and marked. The report takes what should hold at every gate from the script, not from the ledger.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import time
from collections import Counter
from pathlib import Path

from copilot.agent.brain import FixedBrain, RulesBrain
from copilot.agent.check import EnergyBook, held_above_cap, recheck
from copilot.agent.episodes import (
    CHAIN,
    DAYS,
    END,
    INFO_TIME,
    LIMITS,
    NO_SCHEDULE,
    PHASE2,
    START,
    _books,
    _digests,
    _name,
    _same_trace,
    _verdict,
    award,
    offers,
    oracle,
    read_branch,
    semantic,
)
from copilot.agent.holds import Confirmation, HoldFeed, Ledger, Limit, Message, Reading
from copilot.agent.limit_events import LimitFeed, LimitSnapshot, local
from copilot.agent.plant import PlantClient
from copilot.agent.run import Orchestrator, TechnicalError, Trace
from copilot.schemas import AssetStatusPayload, Event

VERSION = "hold_episodes/1"
READ_S = 21  # seconds per message, one model reads one after another (phase 3C)
SINGLE = ("H", "R", "D", "L", "F", "U", "V")  # one limit per branch
QUEUE = ("QA", "QS", "QC", "QL", "QN", "QF")  # W1 to W4 as four messages
FOUR = ("W1", "W2", "W3", "W4")
ALL = "all"  # the limit column of a queue branch
Z = "zero"


def windows(day: str, limit: str) -> tuple[Limit, ...]:
    d = dt.date.fromisoformat(day)
    return tuple((mw, local(d, a, da), local(d, b, db)) for (a, da), (b, db), mw in LIMITS[limit])


# ---------------------------------------------------------------------- the scripts
class Script:
    """Messages in order of arrival, read by one model one after another; the word lists take no time."""

    def __init__(self, day: str):
        self.d = dt.date.fromisoformat(day)
        self.led = Ledger(self.d, simulated=True)
        self.busy = local(self.d, "00:00", -1)

    def at(self, clock: str, plus: float = 0.0) -> dt.datetime:
        return local(self.d, clock, -1) + dt.timedelta(seconds=plus)

    def message(self, thread, at, limit: Limit | None, version=1, ends: Message | None = None, never=False, busy=None):
        """One version: a limit in the form that both readers find, or a withdrawal of `ends` with blank fields."""
        start = max(at, self.busy, busy or at)
        done = None if never else start + dt.timedelta(seconds=READ_S)
        self.busy = done or self.busy  # a reading that never ends is given up; it does not block the others
        r = Reading(limits=(limit,)) if limit else Reading(withdraws=(ends.ref,))
        mw, a, b = limit or (None, None, None)
        m = Message(thread, version, at, mw, a, b, model=r, words=r, model_at=done, words_at=at)
        self.led.add(m)
        return m

    def confirm_end(self, m: Message, at: dt.datetime) -> None:
        limits = ((m.ref, ()),)
        self.led.add(Confirmation(at, "simulated", "operator", limits, self.led.basis(at, limits)))


def script(day: str, limit: str, name: str) -> Ledger:
    s = Script(day)
    if name in SINGLE:
        sent = {"L": "09:40", "F": "07:30", "U": "07:59:00", "V": "08:57:30"}.get(name, "08:20")
        busy = {"U": s.at("08:00"), "V": s.at("09:00")}.get(name)  # the model is still reading something else
        ms = [s.message(f"{limit}-{i}", s.at(sent), x, busy=busy) for i, x in enumerate(windows(day, limit))]
        if name in ("R", "D"):
            for m in ms:
                s.message(m.thread, s.at("08:35"), None, version=2, ends=m)
            for i, m in enumerate(ms):
                s.confirm_end(m, s.at("08:56" if name == "R" else "10:30", i))
        return s.led
    first = "07:57:30" if name == "QF" else "08:20"
    for i, w in enumerate(FOUR):
        at = s.at("08:57:30") if name == "QL" and i == 3 else s.at(first, 10 * i if name in ("QS", "QC") else 0)
        (x,) = windows(day, w)
        s.message(w, at, x, never=name == "QN" and i == 1)
        if name == "QC":
            s.message(w, at + dt.timedelta(seconds=5), x)  # delivered twice
    if name == "QC":
        mw, a, b = windows(day, "W1")[0]
        s.message("W1", s.at("08:30"), (mw - 0.2, a, b), version=2)
    return s.led


def holds_at(day: str, limit: str, name: str, gate: str) -> tuple[Limit, ...] | str:
    """What must hold at a gate (fcr, afrr, da), written down from the registration and not computed by the ledger."""
    if name in SINGLE:
        full = windows(day, limit)
        return {
            "H": {"fcr": (), "afrr": full, "da": full},
            "R": {"fcr": (), "afrr": (), "da": ()},
            "D": {"fcr": (), "afrr": full, "da": ()},
            "L": {"fcr": (), "afrr": (), "da": full},
            "F": {"fcr": full, "afrr": full, "da": full},
            "U": {"fcr": Z, "afrr": full, "da": full},
            "V": {"fcr": (), "afrr": Z, "da": full},
        }[name][gate]
    full = tuple(x for w in FOUR for x in windows(day, w))
    if name == "QC":
        mw, a, b = windows(day, "W1")[0]
        full += ((mw - 0.2, a, b),)
    if name == "QN":
        return () if gate == "fcr" else Z
    if gate == "fcr":
        return Z if name == "QF" else ()
    return full


def snapshot(day: str, limits: tuple[Limit, ...] | str) -> LimitSnapshot:
    """These limits as plain events of the control system: a way to the validator that does not touch the ledger."""
    d = dt.date.fromisoformat(day)
    if limits == Z:
        limits = ((0.0, local(d, "00:00"), local(d, "24:00")),)
    ev = [
        Event(
            source="script",
            dedupe_key=f"x{i}",
            version=1,
            asset_id="BESS-01",
            available_at=local(d, "00:00", -1),
            effective_at=a,
            effective_until=b,
            payload=AssetStatusPayload(available_mw=mw),
        )
        for i, (mw, a, b) in enumerate(limits)
    ]
    return LimitFeed(ev, "BESS-01").at(d, local(d, "12:00", -1))


# ---------------------------------------------------------------------- run
def branch(plant, rule, day: str, path: Path, led: Ledger | None, energy: EnergyBook) -> str:
    feed = HoldFeed((), (led,) if led else ())
    brain = FixedBrain(rule.strategy, rule.constraint)
    orch = Orchestrator(brain, plant, Trace(path), START, feed=feed, energy=energy)
    try:
        orch.day(day, book=False)
    except TechnicalError:
        return "technical error"
    return "frozen" if orch.stats["approved"] else "escalated"


def design(scripts) -> list[tuple[str, str]]:
    return [(w, s) for s in scripts for w in (LIMITS if s in SINGLE else (ALL,))]


def run(a) -> None:
    if a.end > END:
        raise SystemExit(f"--end {a.end}: days after {END} are reserved")
    out = Path(a.out)
    days = a.days.split(",") if a.days else list(DAYS)
    scripts = a.scripts.split(",") if a.scripts else [*SINGLE, *QUEUE]
    if unknown := (set(days) - set(DAYS)) | (set(scripts) - {*SINGLE, *QUEUE}):
        raise SystemExit(f"not registered: {sorted(unknown)}")
    if a.shard:
        i, n = (int(x) for x in a.shard.split("/"))
        days, out = days[i - 1 :: n], out / f"shard-{i}"
    (out / "branches").mkdir(parents=True, exist_ok=True)
    t0, outcomes = time.monotonic(), Counter()
    plant = PlantClient(START, a.end, 0.0, INFO_TIME)
    try:
        # M7: the chain has a ledger too, on every day, without a message
        empty = tuple(Ledger(dt.date.fromisoformat(d)) for d in plant.days)
        chain = Orchestrator(RulesBrain(), plant, Trace(out / f"{CHAIN}_trace.jsonl"), START, feed=HoldFeed((), empty))
        for d in plant.days:
            if d in days:
                rule = chain.brain.incumbent
                outcomes[branch(plant, rule, d, out / "branches" / f"{d}_N.jsonl", None, chain.energy)] += 1
                for w, s in design(scripts):
                    outcomes[
                        branch(plant, rule, d, out / "branches" / f"{d}_{w}_{s}.jsonl", script(d, w, s), chain.energy)
                    ] += 1
                print(f"{d} {rule.key} {dict(outcomes)} {time.monotonic() - t0:.0f} s", flush=True)
            chain.day(d)
        plant.call("finish", out=str(out), name=CHAIN, keep_from=START)
    finally:
        plant.close()
    summary = dict(version=VERSION, plant=plant.version, end=a.end, days=days, scripts=scripts)
    summary |= dict(outcomes=dict(outcomes), wall_s=round(time.monotonic() - t0, 1))
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


def empty(a) -> None:
    """M7: the rules arm of phase 2 once more, with its injected faults and an empty ledger on every day."""
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    months = [f"{y}-{m:02d}" for y in (2025, 2026) for m in range(1, 13) if (y, m) <= (2026, 6)]
    faults = {(f"{m}-10", "timeout"): "capacity" for m in months} | {(f"{m}-20", "derate"): 0.8 for m in months}
    plant = PlantClient(START, END, 0.0, INFO_TIME)
    try:
        trace = Trace(out / "rules_trace.jsonl")
        trace("-", "-", "start", version=VERSION, plant=plant.version)
        feed = HoldFeed((), tuple(Ledger(dt.date.fromisoformat(d)) for d in plant.days))
        orch = Orchestrator(RulesBrain(), plant, trace, START, faults, feed=feed)
        for d in plant.days:
            orch.day(d)
        plant.call("finish", out=str(out), name="rules", keep_from=START)
    finally:
        plant.close()
    rep = _books(out, "rules", PHASE2 / "arms", "rules")
    rep["trace"] = _same_trace(semantic(trace.path), semantic(PHASE2 / "arms/rules_trace.jsonl"))
    rep = {"pass": all(v["same"] for v in rep.values()), **rep}
    (out / "empty.json").write_text(json.dumps(rep, indent=1, default=str))
    print(json.dumps(rep, default=str))


# ---------------------------------------------------------------------- report
def _status(base: dict, com: dict, snap: LimitSnapshot, seen: dict) -> str:
    """The independent solver, asked once per distinct question."""
    key = json.dumps([base["day"], com, snap.id], sort_keys=True)
    if key not in seen:
        seen[key] = oracle(base["draft"], com, snap)
    return seen[key]


def check_branch(r: dict, base: dict, rows: dict, seen: dict) -> dict[str, list[str]]:
    """The issues of one branch, by check."""
    d, w, s = r["day"], r["limit"], r["arrival"]
    bad: dict[str, list[str]] = {"M6": [], "M8": [], "M9": []}
    snaps = {g: snapshot(d, holds_at(d, w, s, g)) for g in ("fcr", "afrr", "da")}
    none = {"pos_mw": [0.0] * 6, "neg_mw": [0.0] * 6}
    y, y0 = r["gate"]["fcr_share"], base["gate"]["fcr_share"]
    dt_h = base["draft"]["dt_h"]
    conflict = any(x["kind"] == "fcr_conflict" for x in r["trace"])

    # M9: the share
    frozen_ok = _status(base, {"fcr_share": y0, **none}, snaps["fcr"], seen)
    if any(a > b + 1e-12 for a, b in zip(y, y0, strict=True)):
        bad["M9"].append("share raised")
    if _status(base, {"fcr_share": y, **none}, snaps["fcr"], seen) != "optimal":
        bad["M9"].append("the share has no schedule under the limits of the FCR gate")
    if frozen_ok == "optimal" and y != y0:
        bad["M9"].append("share cut without need")
    if conflict and holds_at(d, w, s, "fcr") in (holds_at(d, w, s, "afrr"), Z):
        bad["M9"].append("fcr_conflict although nothing became tighter")

    # the offers, under what must hold at the aFRR gate
    sent = {"fcr_share": y, "pos_mw": offers(r)[0], "neg_mw": offers(r)[1]}
    over = held_above_cap(d, dt_h, sent, snaps["afrr"].visible)
    none_ok = _status(base, {"fcr_share": y, **none}, snaps["afrr"], seen) == "optimal"
    if conflict == none_ok:
        bad["M6"].append(f"fcr_conflict {conflict}, but a schedule without aFRR exists: {none_ok}")
    if conflict and any(map(any, offers(r))):
        bad["M6"].append("aFRR offered in spite of fcr_conflict")
    if not conflict:
        if max(over["pos"].max(), over["neg"].max()) > 1e-6:
            bad["M6"].append("offers above the limit")
        if _status(base, sent, snaps["afrr"], seen) != "optimal":
            bad["M6"].append("the offers have no schedule")
        if not r["checks"][-1]["passed"]:
            bad["M6"].append("offer check not passed")
    # the outcome, under what must hold at noon
    status = _status(base, award(r), snaps["da"], seen)
    want = "optimal" if r["outcome"] == "frozen" else None if conflict else r["reason"]
    if status not in ("optimal", *NO_SCHEDULE) or (status != want if want else status == "optimal"):
        bad["M6"].append(f"{r['outcome']} ({r['reason']}), but the independent solver says {status}")
    if conflict and r["outcome"] == "escalated" and r["reason"] != "fcr_conflict":
        bad["M6"].append(f"wrong reason {r['reason']}")
    if r["outcome"] == "frozen":
        val, _ = recheck(r["draft"], commitments=award(r), events=snaps["da"].visible)
        if not val.passed:
            bad["M6"].append(f"frozen plan fails {val.failed}")
    bad["M6"] += expected(r, base, rows, conflict)

    # M8: nothing stale, nothing loosened without authority
    for x in (x["payload"] for x in r["trace"] if x["kind"] == "holds"):
        for c in x["confirmations"]:
            if c["by"] != "simulated" or c["refused"] or s not in ("R", "D"):
                bad["M8"].append(f"confirmation {c}")
    for g, clock in (("afrr", "08:59"), ("da", "11:59")):  # the limits the program worked under are those of the script
        day = dt.date.fromisoformat(d)
        mine = held_above_cap(d, dt_h, FULL, snaps[g].visible)["pos"]
        got = HoldFeed((), (script(d, w, s),)).at(day, local(day, clock, -1))
        if (mine != held_above_cap(d, dt_h, FULL, got.visible)["pos"]).any():
            bad["M8"].append(f"the ledger holds something else at the {g} gate")
        if g == "afrr" and r["checks"][-1]["snapshot_id"] != got.id:
            bad["M8"].append("offers sent under an old snapshot")
        if g == "da" and r["final_snapshot"] != got.id:
            bad["M8"].append("plan frozen under an old snapshot")
    return bad


FULL = {"fcr_share": [0.0] * 6, "pos_mw": [1.0] * 6, "neg_mw": [0.0] * 6}


def expected(r: dict, base: dict, rows: dict, conflict: bool) -> list[str]:
    """The column "Expected" of the registered table."""
    s, out = r["arrival"], []
    if s in ("R", "L") and offers(r) != offers(base):
        out.append("offers differ from the branch without a message")
    if s in ("D", "R", "F", "U") and r["outcome"] != "frozen":
        out.append(f"no plan ({r['reason']})")
    if s == "R" and award(r) != award(base):
        out.append("award differs from the branch without a message")
    if s == "D" and (h := rows.get((r["day"], r["limit"], "H"))) and offers(r) != offers(h):
        out.append("offers differ from H")
    if s in ("U", "QF") and any(r["gate"]["fcr_share"]):
        out.append("FCR offered with an unread message")
    if s in ("V", "QN") and any(map(any, offers(r))):
        out.append("aFRR offered with an unread message")
    return out


def check_chain(parts: dict[Path, dict]) -> dict:
    """M7: the booked chain with an empty ledger equals the rules arm of phase 2."""
    issues, books = [], {}
    for out, summary in parts.items():
        end = summary["end"]
        books[out.name] = got = _books(out, CHAIN, PHASE2 / "arms", "rules", None if end == END else end)
        issues += [f"{out.name}: {k} differs from the phase 2 rules arm" for k, v in got.items() if not v["same"]]
        new = {json.loads(x)["kind"] for x in (out / f"{CHAIN}_trace.jsonl").open(encoding="utf-8")}
        issues += [f"{out.name}: {k} records without a message" for k in new & {"holds", "limits", "fcr_offer"}]
    return _verdict(issues, books=books)


def table(rows: dict, base: dict) -> list[dict]:
    """Reported without a gate."""
    out = []
    for s in (*SINGLE, *QUEUE):
        rs = [r for (_, _, x), r in rows.items() if x == s]
        if not rs:
            continue
        cut = [(sum(base[r["day"]]["gate"]["fcr_share"]) - sum(r["gate"]["fcr_share"])) * 0.8 for r in rs]
        t = {"script": s, "branches": len(rs), "plan": sum(r["outcome"] == "frozen" for r in rs)}
        t["fcr_conflict"] = sum(any(x["kind"] == "fcr_conflict" for x in r["trace"]) for r in rs)
        t["still_open"] = sum(r["reason"] == "fcr_conflict" for r in rs)
        t |= {k: sum(r["reason"] == k for r in rs) for k in NO_SCHEDULE}
        t |= {"fcr_cut": sum(c > 1e-9 for c in cut), "fcr_mw_blocks_lost": round(sum(cut), 2)}
        lost = [sum(map(sum, offers(base[r["day"]]))) - sum(map(sum, offers(r))) for r in rs]
        t |= {"no_afrr": sum(not any(map(any, offers(r))) for r in rs), "afrr_mw_blocks_lost": round(sum(lost), 2)}
        out.append(t)
    return out


def report(a) -> None:
    out = Path(a.dir)
    parts = {p.parent: json.loads(p.read_text()) for p in sorted(out.glob("**/summary.json"))}
    every = [read_branch(p) for p in sorted(out.glob("**/branches/*.jsonl"))]
    base = {r["day"]: r for r in every if r["limit"] is None}
    rows = {(r["day"], r["limit"], r["arrival"]): r for r in every if r["limit"]}
    want = {(d, w, s) for x in parts.values() for d in x["days"] for w, s in design(x["scripts"])}
    broken = [
        f"{_name(r)}: {r['technical'] or r['statuses']}"
        for r in every
        if r["technical"] or r["outcome"] is None or set(r["statuses"]) - {0} or not r["trace_ok"]
    ]
    found: dict[str, list[str]] = {"M6": [], "M8": [], "M9": []}
    seen: dict[str, str] = {}
    for r in rows.values():
        if r["outcome"]:
            for k, v in check_branch(r, base[r["day"]], rows, seen).items():
                found[k] += [f"{_name(r)}: {x}" for x in v]
    whole = want == {(d, w, s) for d in DAYS for w, s in design([*SINGLE, *QUEUE])}
    rep = {
        "complete": _verdict([] if set(rows) == want else ["branches missing"], branches=len(rows), whole_design=whole),
        "technical_errors": _verdict(broken, branches=len(every)),
        **{k: _verdict(v, branches=len(rows)) for k, v in found.items()},
        "M7": check_chain(parts),
        "independent_solves": len(seen),
        "table": table(rows, base),
    }
    if a.second:
        x, y = _digests(out), _digests(Path(a.second))
        rep["second_run"] = _verdict([] if x == y else ["the second run gives other traces"], traces=len(x))
    (out / "report.json").write_text(json.dumps(rep, indent=1, default=str))
    for k, v in rep.items():
        if isinstance(v, dict):
            print(k, "pass" if v["pass"] else "FAIL", {x: y for x, y in v.items() if x not in ("pass", "issues")})
            for i in v["issues"]:
                print("   ", i)
    print("\t".join(rep["table"][0]) if rep["table"] else "")
    for t in rep["table"]:
        print("\t".join(str(x) for x in t.values()))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--end", default=END)
    r.add_argument("--shard", default=None, help="i/n: every n-th episode day, written to OUT/shard-i")
    r.add_argument("--days", default=None)
    r.add_argument("--scripts", default=None)
    e = sub.add_parser("empty")
    e.add_argument("--out", required=True)
    q = sub.add_parser("report")
    q.add_argument("dir")
    q.add_argument("--second", default=None)
    a = ap.parse_args()
    {"run": run, "empty": empty, "report": report}[a.cmd](a)


if __name__ == "__main__":
    main()
