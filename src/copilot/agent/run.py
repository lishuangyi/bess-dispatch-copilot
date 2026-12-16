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
from copilot.agent.plant import BESS_PYTHON, REPO, PlantClient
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
    def __init__(self, brain, plant: PlantClient, trace: Trace):
        self.brain, self.plant, self.trace = brain, plant, trace
        self.fallback = brain if isinstance(brain, RulesBrain) else RulesBrain()
        self.approver = SimulatedApprover()
        self.stats = {"days": 0, "points": 0, "brain": 0, "fallback": 0, "vetoes": 0, "approved": 0, "unapproved": 0,
                      "tool_calls": 0, "strategy_days": {}, "posture_days": {}, "decide_s": []}

    # ------------------------------------------------------------------ tools
    def _tool(self, d: str, clock: str, op: str, **kw) -> dict:
        out = self.plant.call(op, **kw)
        self.stats["tool_calls"] += 1
        self.trace(d, clock, "tool", op=op, args=kw, result_sha256=sha256_obj(out))
        return out

    def _run_checks(self, day: str, point: str, inv, packet: dict) -> tuple[dict, set[str]]:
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
            ref = cands["S1:normal"]
            for v in cands.values():  # mandatory indicators: differences to the bess reference
                v["vs_bess"] = {
                    m: None if v[m] is None or ref[m] is None else round(v[m] - ref[m], 4)
                    for m in ("expected_afrr_pay_eur", "planned_da_eur_forecast", "planned_e_end_mwh")
                }
            res["candidates"] = cands
            if "shadow_history" in inv.checks:
                pols = sorted({"S1", "S2", *[c.strategy for c in inv.candidates]})
                res["shadow_history"] = self._tool(day, "08:32", "shadow_history", policies=pols)
            return res, set(cands)
        evaluated = {"posture:as_planned"}
        if "plan_preview" in inv.checks:
            prev = {}
            for p in ["as_planned", *[c.posture for c in inv.candidates if c.posture != "as_planned"]]:
                d = self._tool(day, "10:03", "plan_da", posture=p)
                prev[p] = {k: d[k] for k in ("planned_da_eur_forecast", "planned_e_end_mwh", "reserves_relaxed")}
                evaluated.add(f"posture:{p}")
            res["plan_preview"] = prev
        return res, evaluated

    # ------------------------------------------------------------------ one decision point
    def _point(self, day: str, clock: str, point: str, packet: dict, fallback: Candidate) -> tuple[Candidate, str]:
        self.stats["points"] += 1
        t0 = time.monotonic()
        try:
            inv = self.brain.investigate(point, packet)
            why = well_formed(point, inv)
            self.trace(day, clock, "investigate", point=point, brain=self.brain.name, answer=inv.model_dump(),
                       rejected=why)
            if why is None:
                results, evaluated = self._run_checks(day, point, inv, packet)
                dec = self.brain.decide(point, packet, results)
                why = consistent(point, dec, evaluated)
                self.trace(day, clock, "decide", point=point, brain=self.brain.name, answer=dec.model_dump(),
                           evidence_available=sorted(results), rejected=why)
        except Exception as e:  # noqa: BLE001  (a failing brain takes the fallback, logged)
            why = f"error: {type(e).__name__}: {str(e)[:300]}"
            self.trace(day, clock, "brain_error", point=point, error=why)
        self.stats["decide_s"].append(time.monotonic() - t0)
        if why is None:
            self.stats["brain"] += 1
            return dec.choice, "brain"
        self.stats["fallback"] += 1
        self.trace(day, clock, "fallback", point=point, choice=fallback.model_dump(), reason=why)
        return fallback, "fallback"

    def _fallback_capacity(self, day: str, packet: dict) -> Candidate:
        if self.fallback is self.brain or not self.fallback._review(packet):
            return self.fallback.incumbent
        res = {"shadow_history": self._tool(day, "08:30", "shadow_history", policies=["S1", "S2"])}
        return self.fallback.decide("capacity", packet, res).choice

    # ------------------------------------------------------------------ one delivery day
    def day(self, d: str) -> None:
        sit = self._tool(d, "08:30", "open_day", day=d)
        cap = self._tool(d, "08:30", "capacity_state")
        packet = {"point": "capacity", "situation": sit, "capacity": cap, "menu": {"checks": CHECKS["capacity"]}}
        self.trace(d, "08:30", "observe", situation=sit, capacity=cap)
        fb = self._fallback_capacity(d, packet)
        if self.fallback is self.brain:  # the rules brain is its own fallback; its review happens in investigate
            fb = Candidate(strategy="S1", constraint="normal")
        choice, how = self._point(d, "08:30", "capacity", packet, fb)
        offers = self._tool(d, "09:00", "submit_reserve", sid=choice.strategy, constraint=choice.constraint)
        self.trace(d, "09:00", "submit_reserve", choice=choice.model_dump(), how=how, offers=offers)
        award = self._tool(d, "10:00", "auction")
        self.trace(d, "10:00", "award", award=award)

        packet2 = {"point": "day_end", "situation": sit, "chosen": choice.model_dump(), "award": award,
                   "menu": {"checks": CHECKS["day_end"]}}
        choice2, how2 = self._point(d, "10:02", "day_end", packet2, Candidate(posture="as_planned"))
        draft = self._tool(d, "10:05", "plan_da", posture=choice2.posture)
        val, h = validate(draft)
        self.trace(d, "10:05", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
        if not val.passed and choice2.posture != "as_planned":
            self.stats["vetoes"] += 1
            choice2, how2 = Candidate(posture="as_planned"), "fallback_veto"
            draft = self._tool(d, "10:06", "plan_da", posture="as_planned")
            val, h = validate(draft)
            self.trace(d, "10:06", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
        if not val.passed:
            self.stats["vetoes"] += 1
        self.approver.register(h, val)
        ok = self.approver.approve(h)
        self.stats["approved" if ok else "unapproved"] += 1
        self.trace(d, "10:06", "approval", approver=SimulatedApprover.label, plan_sha256=h, approved=ok)
        booked = self._tool(d, "12:00", "close_day")
        self.trace(d, "12:00", "freeze", plan_sha256=h, approved=ok, posture=choice2.posture, how=how2, booked=booked)
        self.stats["days"] += 1
        k = f"{choice.strategy}:{choice.constraint}"
        self.stats["strategy_days"][k] = self.stats["strategy_days"].get(k, 0) + 1
        self.stats["posture_days"][choice2.posture] = self.stats["posture_days"].get(choice2.posture, 0) + 1


def make_brain(spec: str):
    if spec == "rules":
        return RulesBrain()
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
    a = ap.parse_args()
    brain = make_brain(a.brain)
    name = a.name or brain.name
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    plant = PlantClient(a.start, a.end, a.fill, a.info_time)
    trace = Trace(out / f"{name}_trace.jsonl")
    trace("-", "-", "start", version=VERSION, plant=plant.version, brain=name, start=a.start, end=a.end,
          fill=a.fill, info_time=a.info_time, approver=SimulatedApprover.label)
    orch = Orchestrator(brain, plant, trace)
    t0 = time.monotonic()
    try:
        for d in plant.days:
            orch.day(d)
        plant.call("finish", out=str(out), name=name, keep_from=a.start)
    finally:
        plant.close()
    st = orch.stats
    ds = st.pop("decide_s")
    st.update(wall_s=round(time.monotonic() - t0, 1), decide_s_max=round(max(ds), 3) if ds else None,
              trace_ok=verify_trace(trace.path), name=name, start=a.start, end=a.end,
              warmup_days=sum(d < a.start for d in plant.days))
    if not a.no_replay:
        subprocess.run([BESS_PYTHON, str(REPO / "scripts/agent/replay.py"), str(out), a.start, a.end, name],
                       cwd=REPO, check=True)
    (out / f"{name}_summary.json").write_text(json.dumps(st, indent=1))
    print(json.dumps(st))


if __name__ == "__main__":
    main()
