"""The orchestrator: runs the brain over a chain of delivery days on the simulated gate clock.

    .venv/bin/python -m copilot.agent.run --start 2025-01-01 --end 2025-01-31 --brain rules --out results/agent/x

Per delivery day D (times are D-1, Europe/Berlin, simulated):
  08:30  observe (situation, capacity state) -> brain: investigate -> tools -> decide  (capacity point)
  09:00  submit the chosen aFRR offers                (FCR share: bess's stage 1, unchanged until phase 3)
  10:00  the exchange returns the award
  10:02  brain: investigate -> tools -> decide         (day-end point: posture of the DA plan)
  10:05  DA draft -> independent validator -> simulated approval
  12:00  freeze the approved plan (or the validated fallback); the plant books the day and carries the energy
Every step is a record in a hash-chained trace (trace.jsonl). An invalid or inconsistent answer, or an error, takes the
deterministic fallback (the rules brain's choice) and is logged as a fallback. After the last day the plans are
replayed through bess's delivery replay and ledger (scripts/agent/replay.py).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from copilot.agent.brain import (
    CHECKS,
    Candidate,
    FixedBrain,
    RulesBrain,
    consistent,
    well_formed,
)
from copilot.agent.check import SimulatedApprover, validate
from copilot.agent.plant import BESS_PYTHON, REPO, PlantClient, PlantError
from copilot.hashing import sha256_obj

VERSION = "orchestrator/1"


class Trace:
    """Append-only, hash-chained JSONL: each record carries the digest of the previous one."""

    def __init__(self, path: Path):
        self.path, self.prev, self.n = path, "0" * 64, 0
        path.write_text("")

    def __call__(self, day: str, clock: str, kind: str, **payload) -> None:
        rec = {"seq": self.n, "day": day, "clock": clock, "kind": kind, "payload": payload, "prev": self.prev}
        rec["digest"] = sha256_obj(rec)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        self.prev, self.n = rec["digest"], self.n + 1


def verify_trace(path: Path) -> bool:
    prev = "0" * 64
    for line in path.read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        d = rec.pop("digest")
        if rec["prev"] != prev or sha256_obj(rec) != d:
            return False
        prev = d
    return True


class Orchestrator:
    def __init__(
        self,
        brain,
        plant: PlantClient,
        trace: Trace,
        start: str,
        faults: dict | None = None,
        calls_log: Path | None = None,
    ):
        self.brain, self.plant, self.trace, self.start = brain, plant, trace, start
        self.fallback = brain if isinstance(brain, RulesBrain) else RulesBrain()
        self.approver = SimulatedApprover()
        self.faults = faults or {}  # {(day, "timeout"): point, (day, "derate"): p_max_mw}
        self.calls_log = calls_log
        self.incumbent: str | None = None
        self.warm = False
        self.repair = True  # amendment 1
        self.model_failures = 0  # consecutive non-injected model failures; 3 stop the run (phase 2)
        self.stats = {
            "days": 0,
            "points": 0,
            "brain": 0,
            "fallback": 0,
            "rejected": {},
            "vetoes": 0,
            "approved": 0,
            "escalated": 0,
            "tool_calls": 0,
            "evidence_cited": 0,
            "strategy_days": {},
            "posture_days": {},
            "decide_s": [],
            "faults": [],
        }

    # ------------------------------------------------------------------ tools
    def _tool(self, d: str, clock: str, op: str, **kw) -> dict:
        out = self.plant.call(op, **kw)
        self.stats["tool_calls"] += 1
        self.trace(d, clock, "tool", op=op, args=kw, result=out)
        return out

    def _run_checks(self, day: str, point: str, inv) -> tuple[dict, set[str]]:
        res: dict = {}
        if point == "capacity":
            by_con: dict[str, list[str]] = {"normal": ["S1"]}
            for c in inv.candidates:
                by_con.setdefault(c.constraint, [])
                if c.strategy not in by_con[c.constraint]:
                    by_con[c.constraint].append(c.strategy)
            cands = {}
            for con, ids in by_con.items():
                for sid, v in self._tool(day, "08:31", "candidates", ids=ids, constraint=con).items():
                    cands[f"{sid}:{con}"] = v
            self._vs_bess(cands)
            res["candidates"] = cands
            if "shadow_history" in inv.checks:
                pols = sorted({"S1", "S2", *[c.strategy for c in inv.candidates]})
                res["shadow_history"] = self._tool(day, "08:32", "shadow_history", policies=pols)
            return res, {k for k, v in cands.items() if v.get("feasible", True)}
        prev = {}
        for p in ["as_planned", *[c.posture for c in inv.candidates if c.posture != "as_planned"]]:
            d = self._tool(day, "10:03", "plan_da", posture=p)
            prev[p] = {k: d[k] for k in ("planned_da_eur_forecast", "planned_e_end_mwh", "reserves_relaxed")}
        res["plan_preview"] = prev
        return res, {f"posture:{p}" for p in prev}

    @staticmethod
    def _vs_bess(cands: dict) -> None:
        ref = cands["S1:normal"]
        for v in cands.values():  # mandatory indicators: differences to the bess reference
            if not v.get("feasible", True):
                continue
            v["vs_bess"] = {
                m: None if v[m] is None or ref[m] is None else round(v[m] - ref[m], 4)
                for m in ("expected_afrr_pay_eur", "planned_da_eur_forecast", "planned_e_end_mwh")
            }

    def _repair(
        self,
        day: str,
        clock: str,
        point: str,
        packet: dict,
        results: dict,
        evaluated: set[str],
        dec,
        why: str,
        brain,
        st: dict,
    ):
        """Amendment 1: after a rejected (inconsistent) decision, one repair call; returns (decision, reason)."""
        mit = {"buffered_soc": "buffered", "conserve_cycles": "conserve"}.get(dec.mitigation)
        if point == "capacity" and mit and dec.choice.strategy and f"{dec.choice.strategy}:{mit}" not in evaluated:
            add = self._tool(day, "08:33", "candidates", ids=[dec.choice.strategy], constraint=mit)
            for sid, v in add.items():
                results["candidates"][f"{sid}:{mit}"] = v
                if v.get("feasible", True):
                    evaluated.add(f"{sid}:{mit}")
            self._vs_bess(results["candidates"])
        st["repairs"] = st.get("repairs", 0) + 1
        dec2 = brain.repair(point, packet, results, dec, why)
        why2 = consistent(point, dec2, evaluated)
        self._flush_calls(day, clock)
        self.trace(
            day, clock, "repair", point=point, brain=brain.name, answer=dec2.model_dump(), rejected=why2, after=why
        )
        if why2 is None:
            st["repaired"] = st.get("repaired", 0) + 1
        return dec2, why2

    # ------------------------------------------------------------------ one decision point
    def _flush_calls(self, day: str, clock: str) -> None:
        calls = getattr(self.brain, "calls", None)
        if not calls:
            return
        for c in calls:
            self.trace(day, clock, "model_call", **{k: v for k, v in c.items() if k != "thoughts"})
            if self.calls_log:
                with self.calls_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"day": day, "clock": clock, **c}, default=str) + "\n")
        calls.clear()

    def _point(
        self, day: str, clock: str, point: str, packet: dict, fallback: Candidate, brain
    ) -> tuple[Candidate, str]:
        st = (
            self.stats
            if not self.warm
            else {
                "points": 0,
                "brain": 0,
                "fallback": 0,
                "rejected": {},
                "evidence_cited": 0,
                "decide_s": [],
                "faults": [],
            }
        )
        st["points"] += 1
        t0 = time.monotonic()
        if (day, "timeout") in self.faults and self.faults[(day, "timeout")] == point and hasattr(brain, "deadline_s"):
            brain.deadline_s = 1.0  # fault injection: this point's first model call gets a 1 s deadline
            st["faults"].append(f"{day} {point}: model deadline 1 s")
            self.trace(day, clock, "fault", fault="model_timeout", point=point, deadline_s=1.0)
        dec = None
        injected = (day, "timeout") in self.faults and self.faults[(day, "timeout")] == point
        try:
            inv = brain.investigate(point, packet)
            why = well_formed(point, inv)
            self._flush_calls(day, clock)
            self.trace(day, clock, "investigate", point=point, brain=brain.name, answer=inv.model_dump(), rejected=why)
            if why is None:
                results, evaluated = self._run_checks(day, point, inv)
                dec = brain.decide(point, packet, results)
                why = consistent(point, dec, evaluated)
                self._flush_calls(day, clock)
                self.trace(
                    day,
                    clock,
                    "decide",
                    point=point,
                    brain=brain.name,
                    answer=dec.model_dump(),
                    evidence_available=sorted(results),
                    rejected=why,
                )
                if why is not None and self.repair and hasattr(brain, "repair"):
                    dec, why = self._repair(day, clock, point, packet, results, evaluated, dec, why, brain, st)
        except Exception as e:  # noqa: BLE001  (a failing brain takes the fallback, logged)
            self._flush_calls(day, clock)
            why = f"error: {type(e).__name__}: {str(e)[-300:]}"
            self.trace(day, clock, "brain_error", point=point, error=why)
            if type(e).__name__ == "ModelError" and not injected:
                self.model_failures += 1
                if self.model_failures >= 3:
                    raise SystemExit(
                        f"{day} {point}: three consecutive model failures; restart the model server "
                        "and re-run with the same recording to resume"
                    ) from e
        st["decide_s"].append(time.monotonic() - t0)
        if dec is not None and not why:
            self.model_failures = 0
        if why is None:
            st["brain"] += 1
            st["evidence_cited"] += bool(dec.evidence and set(dec.evidence) - {"situation"})
            return dec.choice, "brain"
        st["fallback"] += 1
        kind = why.split(":")[0] if why.startswith("error") else "inconsistent"
        st["rejected"][kind] = st["rejected"].get(kind, 0) + 1
        self.trace(day, clock, "fallback", point=point, choice=fallback.model_dump(), reason=why)
        return fallback, "fallback"

    def _fallback_capacity(self, day: str, packet: dict) -> Candidate:
        if not self.fallback._review(packet):
            return self.fallback.incumbent
        res = {"shadow_history": self._tool(day, "08:30", "shadow_history", policies=["S1", "S2"])}
        return self.fallback.decide("capacity", packet, res).choice

    def _freeze_draft(self, d: str, posture: str) -> tuple[str, bool, str]:
        """10:05: DA draft -> validator -> simulated approval; a vetoed non-default posture falls back to as_planned."""
        draft = self._tool(d, "10:05", "plan_da", posture=posture)
        val, h = validate(draft)
        self.trace(d, "10:05", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
        if not val.passed and posture != "as_planned":
            self.stats["vetoes"] += 1
            posture = "as_planned"
            draft = self._tool(d, "10:06", "plan_da", posture=posture)
            val, h = validate(draft)
            self.trace(d, "10:06", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
        if not val.passed:
            self.stats["vetoes"] += 1
        self.approver.register(h, val)
        ok = self.approver.approve(h)
        self.trace(d, "10:06", "approval", approver=SimulatedApprover.label, plan_sha256=h, approved=ok)
        derate = self.faults.get((d, "derate"))
        if derate is not None:  # an asset event after approval, before the DA gate
            self.stats["faults"].append(f"{d}: derate to {derate} MW at 10:30")
            self.trace(d, "10:30", "fault", fault="derate", p_max_mw=derate)
            val, h0 = validate(draft, {"p_max_mw": derate})
            self.trace(
                d,
                "10:30",
                "validate",
                plan_sha256=h0,
                passed=val.passed,
                failed=list(val.failed),
                limits={"p_max_mw": derate},
            )
            if not val.passed:
                self.stats["vetoes"] += 1
                self.approver.passed.discard(h)  # the approval no longer holds
                ok = False
                self.trace(d, "10:30", "approval_withdrawn", plan_sha256=h, reason="invalid under the derate")
                try:
                    draft = self._tool(d, "10:31", "plan_da", posture=posture, p_max_mw=derate)
                    val, h = validate(draft)
                    self.trace(d, "10:31", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
                    self.approver.register(h, val)
                    ok = self.approver.approve(h)
                except PlantError as e:
                    self.trace(d, "10:31", "replan_failed", error=str(e)[-300:])
                self.trace(d, "10:32", "approval", approver=SimulatedApprover.label, plan_sha256=h, approved=ok)
        return h, ok, posture

    # ------------------------------------------------------------------ one delivery day
    def day(self, d: str) -> None:
        warm = self.warm = d < self.start
        brain = self.fallback if warm else self.brain
        sit = self._tool(d, "08:30", "open_day", day=d)
        cap = self._tool(d, "08:30", "capacity_state")
        packet = {
            "point": "capacity",
            "situation": sit,
            "capacity": cap,
            "incumbent": self.incumbent,
            "menu": {"checks": CHECKS["capacity"]},
        }
        self.trace(d, "08:30", "observe", situation=sit, capacity=cap, warmup=warm)
        if brain is self.fallback:  # the rules brain decides itself; its fallback is bess
            fb = Candidate(strategy="S1", constraint="normal")
        else:
            fb = self._fallback_capacity(d, packet)
        choice, how = self._point(d, "08:30", "capacity", packet, fb, brain)
        offers = self._tool(d, "09:00", "submit_reserve", sid=choice.strategy, constraint=choice.constraint)
        self.trace(d, "09:00", "submit_reserve", choice=choice.model_dump(), how=how, offers=offers)
        award = self._tool(d, "10:00", "auction")
        self.trace(d, "10:00", "award", award=award)

        packet2 = {
            "point": "day_end",
            "situation": sit,
            "chosen": choice.model_dump(),
            "award": award,
            "menu": {"checks": CHECKS["day_end"]},
        }
        choice2, how2 = self._point(d, "10:02", "day_end", packet2, Candidate(posture="as_planned"), brain)
        h, ok, posture = self._freeze_draft(d, choice2.posture)
        if posture != choice2.posture:
            how2 = "fallback_veto"
        booked = self._tool(d, "12:00", "close_day")
        self.trace(
            d,
            "12:00",
            "freeze" if ok else "escalate",
            plan_sha256=h,
            approved=ok,
            posture=posture,
            how=how2,
            booked=booked,
            note=None if ok else "no valid approved plan: escalated to the operator",
        )
        self.incumbent = f"{choice.strategy}:{choice.constraint}"
        if warm:
            return
        self.stats["days"] += 1
        self.stats["approved" if ok else "escalated"] += 1
        k = f"{choice.strategy}:{choice.constraint}"
        self.stats["strategy_days"][k] = self.stats["strategy_days"].get(k, 0) + 1
        self.stats["posture_days"][posture] = self.stats["posture_days"].get(posture, 0) + 1


def make_brain(spec: str, out: Path, mode: str, recording: str | None):
    if spec == "rules":
        return RulesBrain()
    if spec == "qwen":
        from copilot.agent.qwen import QwenBrain

        return QwenBrain(Path(recording) if recording else out / "qwen_recording.jsonl", mode)
    if spec.startswith("fixed:"):
        parts = spec.split(":")[1:]
        return FixedBrain(*parts)
    raise SystemExit(f"unknown brain {spec}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--brain", default="rules", help="rules | fixed:S2[:buffered]")
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fill", type=float, default=0.0)
    ap.add_argument("--info-time", default="12:00", help="stage-1 information time, D-1 local (bess: 12:00)")
    ap.add_argument("--no-replay", action="store_true")
    ap.add_argument("--no-repair", action="store_true", help="no repair call after a rejected decision (week 2)")
    ap.add_argument("--mode", default="record", choices=["record", "replay"], help="model replies (qwen brain)")
    ap.add_argument("--recording", default=None, help="recorded model replies (default <out>/qwen_recording.jsonl)")
    ap.add_argument(
        "--fault",
        action="append",
        default=[],
        help="timeout:YYYY-MM-DD:capacity|day_end  or  derate:YYYY-MM-DD:<p_max MW>",
    )
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    brain = make_brain(a.brain, out, a.mode, a.recording)
    name = a.name or brain.name
    faults = {}
    for f in a.fault:
        kind, day, arg = f.split(":")
        faults[(day, kind)] = float(arg) if kind == "derate" else arg
    plant = PlantClient(a.start, a.end, a.fill, a.info_time)
    trace = Trace(out / f"{name}_trace.jsonl")
    trace(
        "-",
        "-",
        "start",
        version=VERSION,
        plant=plant.version,
        brain=name,
        start=a.start,
        end=a.end,
        fill=a.fill,
        info_time=a.info_time,
        approver=SimulatedApprover.label,
        mode=a.mode,
        faults=[f"{k[1]}:{k[0]}:{v}" for k, v in faults.items()],
        repair=not a.no_repair,
    )
    calls_log = out / f"{name}_calls.jsonl"
    calls_log.write_text("")
    orch = Orchestrator(brain, plant, trace, a.start, faults, calls_log)
    orch.repair = not a.no_repair
    t0 = time.monotonic()
    try:
        for d in plant.days:
            orch.day(d)
        plant.call("finish", out=str(out), name=name, keep_from=a.start)
    finally:
        plant.close()
    st = orch.stats
    ds = st.pop("decide_s")
    st.update(
        wall_s=round(time.monotonic() - t0, 1),
        decide_s_max=round(max(ds), 3) if ds else None,
        decide_s_p95=round(float(sorted(ds)[int(0.95 * (len(ds) - 1))]), 3) if ds else None,
        trace_ok=verify_trace(trace.path),
        name=name,
        start=a.start,
        end=a.end,
        mode=a.mode,
        warmup_days=sum(d < a.start for d in plant.days),
    )
    if not a.no_replay:
        subprocess.run(
            [BESS_PYTHON, str(REPO / "scripts/agent/replay.py"), str(out), a.start, a.end, name], cwd=REPO, check=True
        )
    (out / f"{name}_summary.json").write_text(json.dumps(st, indent=1))
    print(json.dumps(st))


if __name__ == "__main__":
    main()
