"""The orchestrator: runs the brain over a chain of delivery days on the simulated gate clock.

    .venv/bin/python -m copilot.agent.run --start 2025-01-01 --end 2025-01-31 --brain rules --out results/agent/x

Per delivery day D (times are D-1, Europe/Berlin, simulated):
  08:00  the FCR offer: bess's stage 1, cut if a limit known by then leaves it no schedule (M9 of phase 3D)
  08:30  observe (situation, capacity state) -> brain: investigate -> tools -> decide  (capacity point)
  09:00  submit the chosen aFRR offers                (the FCR share is fixed since 08:00)
  10:00  the exchange returns the award
  10:02  brain: investigate -> tools -> decide         (day-end point: posture of the DA plan)
  10:05  DA draft -> independent validator -> simulated approval
  12:00  freeze the approved plan (or the validated fallback); the plant books the day and carries the energy
Before the offers are sent the independent validator checks them, with all of them accepted (offer check, 08:59).
Power limits (--events, docs/text_events_experiment.md) are looked up at 08:30, 08:59 and before each gate; offers and
approvals carry the identifier of the limit snapshot they were made under, and until 12:00 every change of the snapshot
re-plans the day. A solver or system fault on a limited day is a TechnicalError, never an escalation.
Every step is a record in a hash-chained trace (trace.jsonl). An invalid or inconsistent answer, or an error, takes the
deterministic fallback (the rules brain's choice) and is logged as a fallback. With --brain rules+qwen the same choice
is also shown to Qwen as a recommendation (advised.py). After the last day the plans are
replayed through bess's delivery replay and ledger (scripts/agent/replay.py).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from copilot.agent.brain import (
    CHECKS,
    Candidate,
    FixedBrain,
    RulesBrain,
    consistent,
    well_formed,
)
from copilot.agent.check import EnergyBook, SimulatedApprover, held_above_cap, validate
from copilot.agent.limit_events import NO_LIMITS, ZONE, LimitFeed, load_events, local
from copilot.agent.plant import BESS_PYTHON, REPO, PlantClient, PlantError, PlantInfeasible
from copilot.hashing import sha256_obj

VERSION = "orchestrator/4"
BESS_OFFER = Candidate(strategy="S1", constraint="normal")
NO_AFRR = {"strategy": "S0", "constraint": "normal", "posture": None}  # the ladder's last rung, not a brain's choice
TICK = dt.timedelta(microseconds=1)  # an event exactly at a gate is late for it


class TechnicalError(RuntimeError):
    """A solver or system fault on a day with limits, or offers and plans that contradict each other. The day has no
    outcome; it is not an escalation."""


@dataclass(frozen=True)
class Offer:
    """aFRR offers that passed the offer check, and the limit snapshot they were sized under."""

    choice: dict  # strategy and constraint, as sent
    mw: dict  # fcr_share, pos_mw, neg_mw per block, full precision
    snapshot_id: str
    fcr_conflict: bool = False  # not even an offer of zero has a schedule: the frozen FCR share cannot be held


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
        feed: LimitFeed | None = None,
        energy: EnergyBook | None = None,
    ):
        self.brain, self.plant, self.trace, self.start = brain, plant, trace, start
        self.fallback = brain if isinstance(brain, RulesBrain) else RulesBrain()
        self.approver = SimulatedApprover()
        self.faults = faults or {}  # {(day, "timeout"): point, (day, "derate"): p_max_mw}
        self.calls_log = calls_log
        self.feed = feed or LimitFeed()
        self.energy = energy or EnergyBook()  # a branch that books nothing reads the books of its chain
        self.snap = NO_LIMITS  # the limits the plant works under
        self.limited = False  # whether any limit event concerns the day
        self.dt_h = None  # slot length of the day, known once a limit is set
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

    def _run_checks(self, day: str, point: str, inv, brain=None) -> tuple[dict, set[str]]:
        res: dict = {}
        if point == "capacity" and hasattr(brain, "always"):
            return self._advised_checks(day, inv, brain.always)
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
            # if nothing has a schedule under the limits known now, the choice stands: the ladder decides at 08:59
            return res, {k for k, v in cands.items() if v.get("feasible", True)} or set(cands)
        prev = {}
        asked = ["as_planned", *[c.posture for c in inv.candidates if c.posture != "as_planned"]]
        for p in asked:
            try:
                d = self._tool(day, "10:03", "plan_da", posture=p)
            except PlantInfeasible:
                if not self.snap.facts:
                    raise
                # no posture has a schedule under the limits known now; the choice stands, the plan is made at 10:05
                return {"plan_preview": {}}, {f"posture:{x}" for x in asked}
            prev[p] = {k: d[k] for k in ("planned_da_eur_forecast", "planned_e_end_mwh", "reserves_relaxed")}
        res["plan_preview"] = prev
        return res, {f"posture:{p}" for p in prev}

    def _advised_checks(self, day: str, inv, always: tuple[str, ...]) -> tuple[dict, set[str]]:
        """rules+qwen: the fixed options first, then those asked for, and always the settled history."""
        keys = list(dict.fromkeys([*always, *[c.key for c in inv.candidates]]))
        by_con: dict[str, list[str]] = {}
        for k in keys:
            sid, con = k.split(":")
            by_con.setdefault(con, []).append(sid)
        got = {}
        for con, ids in by_con.items():
            for sid, v in self._tool(day, "08:31", "candidates", ids=ids, constraint=con).items():
                got[f"{sid}:{con}"] = v
        cands = {k: got[k] for k in keys}
        self._vs_bess(cands)
        history = self._tool(day, "08:32", "shadow_history", policies=sorted({k.split(":")[0] for k in keys}))
        res = {"candidates": cands, "shadow_history": history}
        return res, {k for k, v in cands.items() if v.get("feasible", True)}

    @staticmethod
    def _judge(brain, point: str, dec, evaluated: set[str], packet: dict, results: dict) -> str | None:
        """A brain may bring its own checker; the default is brain.consistent."""
        if hasattr(brain, "judge"):
            return brain.judge(point, dec, evaluated, packet, results)
        return consistent(point, dec, evaluated)

    @staticmethod
    def _basis(brain, point: str, dec, packet: dict, results: dict) -> dict:
        return brain.basis(point, dec, packet, results) if hasattr(brain, "basis") else {}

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
        why2 = self._judge(brain, point, dec2, evaluated, packet, results)
        self._flush_calls(day, clock)
        self.trace(
            day,
            clock,
            "repair",
            point=point,
            brain=brain.name,
            answer=dec2.model_dump(),
            rejected=why2,
            after=why,
            **self._basis(brain, point, dec2, packet, results),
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
                results, evaluated = self._run_checks(day, point, inv, brain)
                dec = brain.decide(point, packet, results)
                why = self._judge(brain, point, dec, evaluated, packet, results)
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
                    **self._basis(brain, point, dec, packet, results),
                )
                if why is not None and self.repair and hasattr(brain, "repair"):
                    dec, why = self._repair(day, clock, point, packet, results, evaluated, dec, why, brain, st)
        except Exception as e:  # noqa: BLE001  (a failing brain takes the fallback, logged)
            self._flush_calls(day, clock)
            if self.limited and isinstance(e, PlantError) and not isinstance(e, PlantInfeasible):
                raise self._fault(day, clock, e) from e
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

    # ------------------------------------------------------------------ limits and offers
    def _validate(self, d: str, clock: str, draft: dict, **kw):
        """The independent validator, with the start energy of the books and not the one the draft names. A draft from
        another energy means that plant and books disagree: a fault that stops the run, so that it is never booked."""
        e = self.energy.start(d)
        val, h = validate(draft, e_start_mwh=e, **kw)
        if "start_level" in val.failed:
            raise self._fault(d, clock, f"start_level: the draft has {draft['e_start_mwh']} MWh, the books {e} MWh")
        return val, h

    def _fault(self, d: str, clock: str, e: Exception | str) -> TechnicalError:
        self.trace(d, clock, "technical_error", error=str(e)[-300:])
        return TechnicalError(f"{d} {clock}: {str(e)[-300:]}")

    def _look(self, d: str, clock: str, t: dt.datetime | None = None) -> bool:
        """Bring the limits known at this time (D-1) into the plant; True if they changed."""
        day = dt.date.fromisoformat(d)
        snap = self.feed.at(day, t or local(day, clock, -1))
        if snap.id == self.snap.id:
            return False
        out = self._tool(d, clock, "set_limits", snapshot_id=snap.id, windows=snap.windows())
        self.snap, self.dt_h = snap, out["dt_h"]
        facts = [{"event_id": e.event_id, "available_at": e.available_at.isoformat()} for e in snap.facts]
        self.trace(d, clock, "limits", snapshot_id=snap.id, facts=facts, limited_slots=out["limited_slots"])
        self._holds(d, clock, t or local(day, clock, -1))
        return True

    def _holds(self, d: str, clock: str, t: dt.datetime) -> None:
        """The ledger of phase 3D, if the feed has one: what holds, what is unread, what was refused."""
        got = self.feed.report(dt.date.fromisoformat(d), t) if hasattr(self.feed, "report") else None
        if got:
            self.trace(d, clock, "holds", **got)

    def _fcr_offer(self, d: str) -> None:
        """08:00: a limit known before the FCR gate caps the FCR share. Later limits come too late for it."""
        self._look(d, "08:00", local(dt.date.fromisoformat(d), "08:00", -1) - TICK)
        if not self.snap.facts:
            return
        try:
            got = self._tool(d, "08:00", "cap_fcr")
        except PlantError as e:  # an FCR share of zero always has a schedule, so this is never an escalation
            raise self._fault(d, "08:00", e) from e
        self.trace(d, "08:00", "fcr_offer", snapshot_id=self.snap.id, **got)

    def _checked_offer(self, d: str, clock: str, choice: Candidate) -> Offer:
        """The offer ladder: the chosen option, S1:normal, no aFRR. The first rung with a schedule that passes the offer
        check under the current limits is taken."""
        rungs = [choice.model_dump()] + [BESS_OFFER.model_dump()] * (choice.key != BESS_OFFER.key) + [NO_AFRR]
        for c in rungs:
            key = f"{c['strategy']}:{c['constraint']}"
            try:
                o = self._tool(d, clock, "offer", sid=c["strategy"], constraint=c["constraint"])
            except PlantInfeasible:
                self.trace(
                    d, clock, "offer_check", option=key, snapshot_id=self.snap.id, passed=False, failed=["no_schedule"]
                )
                continue
            except PlantError as e:
                raise self._fault(d, clock, e) from e
            mw = {"fcr_share": o["fcr_share"], "pos_mw": o["offer_pos_mw"], "neg_mw": o["offer_neg_mw"]}
            val, _ = self._validate(d, clock, o["draft"], commitments=mw, events=self.snap.visible)
            made_under = o["snapshot_id"] or NO_LIMITS.id
            self.trace(
                d, clock, "offer_check", option=key, snapshot_id=made_under, passed=val.passed, failed=list(val.failed)
            )
            if val.passed:
                return Offer(c, mw, made_under)
            if c is NO_AFRR:
                raise self._fault(d, clock, f"the validator rejects the schedule without aFRR: {val.failed}")
        zero = {"fcr_share": None, "pos_mw": [0.0] * 6, "neg_mw": [0.0] * 6}
        return Offer(NO_AFRR, zero, self.snap.id, fcr_conflict=True)

    def _send_offers(self, d: str, choice: Candidate, how: str) -> Offer:
        """08:59 to 09:00: size the choice under the limits known now, check it, and send it only if it is not stale."""
        day = dt.date.fromisoformat(d)
        offer = None
        for clock, t in (("08:59", local(day, "08:59", -1)), ("09:00", local(day, "09:00", -1) - TICK)):
            self._look(d, clock, t)
            if offer is None or offer.snapshot_id != self.snap.id:
                offer = self._checked_offer(d, clock, choice)
        if offer.snapshot_id != self.snap.id:
            raise self._fault(d, "09:00", "stale offers")
        if offer.choice is NO_AFRR:
            sent = self._tool(d, "09:00", "submit_none")
        else:
            sent = self._tool(
                d, "09:00", "submit_reserve", sid=offer.choice["strategy"], constraint=offer.choice["constraint"]
            )
        how = how if offer.choice == choice.model_dump() else "ladder"
        self.trace(d, "09:00", "submit_reserve", choice=offer.choice, how=how, offers=sent)
        got = self._tool(d, "09:00", "commitments")
        if [got["offer_pos_mw"], got["offer_neg_mw"]] != [offer.mw["pos_mw"], offer.mw["neg_mw"]]:
            raise self._fault(d, "09:00", "the offers sent are not the offers checked")
        return offer

    def _awarded(self, d: str) -> dict:
        """The commitments of the day as the exchange and the FCR gate hold them."""
        got = self._tool(d, "10:00", "commitments")
        return {"fcr_share": got["fcr_share"], "pos_mw": got["accepted_pos_mw"], "neg_mw": got["accepted_neg_mw"]}

    # ------------------------------------------------------------------ the DA plan on a day with limits
    def _plan_under_limits(self, d: str, clock: str, posture: str, com: dict) -> tuple[dict | None, str | None]:
        """Plan, validate and approve under the current limits -> (approved draft, None) or (None, reason)."""
        for p in dict.fromkeys((posture, "as_planned")):
            try:
                draft = self._tool(d, clock, "plan_da", posture=p)
            except PlantInfeasible:
                over = held_above_cap(d, self.dt_h, com, self.snap.visible)
                short = any((over[k] > 1e-9).any() for k in ("pos", "neg"))
                return None, "commitment_undeliverable" if short else "infeasible"
            except PlantError as e:
                raise self._fault(d, clock, e) from e
            h = self._approve_under_limits(d, clock, draft, com)
            if h:
                return {"draft": draft, "hash": h, "posture": p}, None
        raise self._fault(d, clock, "the validator rejects the plan the solver found")

    def _approve_under_limits(self, d: str, clock: str, draft: dict, com: dict) -> str | None:
        val, h = self._validate(d, clock, draft, commitments=com, events=self.snap.visible)
        self.trace(
            d,
            clock,
            "validate",
            plan_sha256=h,
            passed=val.passed,
            failed=list(val.failed),
            snapshot_id=self.snap.id,
        )
        self.stats["vetoes"] += not val.passed
        self.approver.register(h, val, self.snap.id)
        ok = self.approver.approve(h, self.snap.id)
        self.trace(
            d,
            clock,
            "approval",
            approver=SimulatedApprover.label,
            plan_sha256=h,
            approved=ok,
            snapshot_id=self.snap.id,
        )
        return h if ok else None

    def _draft_under_limits(self, d: str, posture: str, com: dict) -> tuple[dict | None, str | None]:
        """10:05 to 12:00: re-plan on every change of the limits, also without a valid draft. An escalation is
        provisional until 12:00. -> (the plan to freeze, None) or (None, the reason of the escalation)."""
        day = dt.date.fromisoformat(d)
        first, gate = local(day, "10:05", -1), local(day, "12:00", -1)
        cur = why = None
        for t in (first, *self.feed.arrivals(first, gate)):
            clock = t.astimezone(ZONE).strftime("%H:%M")
            if not self._look(d, clock, t) and t > first:
                continue
            new, why = self._plan_under_limits(d, clock, posture, com)
            if new:
                cur = new
            elif cur and self._approve_under_limits(d, clock, cur["draft"], com):
                why = None  # the old plan is still valid under the new limits
            else:
                if cur:
                    self.approver.withdraw(cur["hash"])
                    self.trace(d, clock, "approval_withdrawn", plan_sha256=cur["hash"], reason=why)
                cur = None
                self.trace(d, clock, "provisional_escalation", reason=why, snapshot_id=self.snap.id)
        now = self.feed.at(day, gate - TICK).id
        if cur and not self.approver.holds(cur["hash"], now):
            raise self._fault(d, "12:00", "the approval is stale at the gate")
        return cur, why

    def _finish_under_limits(self, d: str, posture: str, com: dict, offer: Offer, how: str, book: bool) -> bool:
        plan, why = self._draft_under_limits(d, posture, com)
        if offer.fcr_conflict:
            self.trace(d, "12:00", "fcr_conflict", resolved=plan is not None)
            why = None if plan else "fcr_conflict"
        self._holds(d, "12:00", local(dt.date.fromisoformat(d), "12:00", -1) - TICK)
        booked = None
        if book:
            # an unresolved commitment has no defined physical or financial outcome, so the chain cannot go on
            if plan is None:
                raise self._fault(d, "12:00", f"escalated ({why}): a chain of booked days cannot continue")
            booked = self._tool(d, "12:00", "close_day")
            self.energy.close(plan["draft"])
        self.trace(
            d,
            "12:00",
            "freeze" if plan else "escalate",
            plan_sha256=plan and plan["hash"],
            approved=plan is not None,
            posture=plan["posture"] if plan else posture,
            how=how,
            booked=booked,
            snapshot_id=self.snap.id,
            reason=why,
            draft=plan and plan["draft"],
            commitments=com,
        )
        return plan is not None

    def _freeze_draft(self, d: str, posture: str, com: dict) -> tuple[str, bool, str, dict]:
        """10:05: DA draft -> validator -> simulated approval; a vetoed non-default posture falls back to as_planned.
        Also returns the last draft, which is what the plant books at 12:00, approved or not."""
        draft = self._tool(d, "10:05", "plan_da", posture=posture)
        val, h = self._validate(d, "10:05", draft, commitments=com)
        self.trace(d, "10:05", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
        if not val.passed and posture != "as_planned":
            self.stats["vetoes"] += 1
            posture = "as_planned"
            draft = self._tool(d, "10:06", "plan_da", posture=posture)
            val, h = self._validate(d, "10:06", draft, commitments=com)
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
            val, h0 = self._validate(d, "10:30", draft, limits={"p_max_mw": derate}, commitments=com)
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
                self.approver.withdraw(h)  # the approval no longer holds
                ok = False
                self.trace(d, "10:30", "approval_withdrawn", plan_sha256=h, reason="invalid under the derate")
                try:
                    draft = self._tool(d, "10:31", "plan_da", posture=posture, p_max_mw=derate)
                    val, h = self._validate(d, "10:31", draft, commitments=com)
                    self.trace(d, "10:31", "validate", plan_sha256=h, passed=val.passed, failed=list(val.failed))
                    self.approver.register(h, val)
                    ok = self.approver.approve(h)
                except PlantError as e:
                    self.trace(d, "10:31", "replan_failed", error=str(e)[-300:])
                self.trace(d, "10:32", "approval", approver=SimulatedApprover.label, plan_sha256=h, approved=ok)
        return h, ok, posture, draft

    # ------------------------------------------------------------------ one delivery day
    def day(self, d: str, book: bool = True) -> None:
        """One delivery day. With book=False nothing is booked and the plant stays where it was: opening the day again
        starts it afresh (the matched branches of phase 3B)."""
        warm = self.warm = d < self.start
        brain = self.fallback if warm else self.brain
        limited = self.limited = self.feed.concerns(dt.date.fromisoformat(d))
        if limited and (d, "derate") in self.faults:
            raise ValueError(f"{d}: an injected derate and limit events on one day")
        self.snap = NO_LIMITS  # opening the day clears the plant's limits
        sit = self._tool(d, "08:30", "open_day", day=d)
        if limited:
            self._fcr_offer(d)
        cap = self._tool(d, "08:30", "capacity_state")
        packet = {
            "point": "capacity",
            "situation": sit,
            "capacity": cap,
            "incumbent": self.incumbent,
            "menu": {"checks": CHECKS["capacity"]},
        }
        self.trace(d, "08:30", "observe", situation=sit, capacity=cap, warmup=warm)
        self._look(d, "08:30")
        if brain is self.fallback:  # the rules brain decides itself; its fallback is bess
            fb = BESS_OFFER
        else:
            fb = self._fallback_capacity(d, packet)
            if hasattr(brain, "always"):  # rules+qwen: the fallback's choice is also the recommendation
                if not self.fallback.reviewed:
                    raise SystemExit(f"{d}: the rule has not reviewed this month; start on the first day of a month")
                packet["advice"] = {"recommendation": fb.key, "review_figure": self.fallback.review_figure}
        choice, how = self._point(d, "08:30", "capacity", packet, fb, brain)
        offer = self._send_offers(d, choice, how)
        award = self._tool(d, "10:00", "auction")
        self.trace(d, "10:00", "award", award=award)
        com = self._awarded(d)
        self._look(d, "10:02")

        packet2 = {
            "point": "day_end",
            "situation": sit,
            "chosen": offer.choice,
            "award": award,
            "menu": {"checks": CHECKS["day_end"]},
        }
        choice2, how2 = self._point(d, "10:02", "day_end", packet2, Candidate(posture="as_planned"), brain)
        if limited:
            posture = choice2.posture
            ok = self._finish_under_limits(d, posture, com, offer, how2, book)
        else:
            h, ok, posture, draft = self._freeze_draft(d, choice2.posture, com)
            if posture != choice2.posture:
                how2 = "fallback_veto"
            booked = None
            if book:
                booked = self._tool(d, "12:00", "close_day")
                self.energy.close(draft)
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
        self.incumbent = k = f"{offer.choice['strategy']}:{offer.choice['constraint']}"
        if warm:
            return
        self.stats["days"] += 1
        self.stats["approved" if ok else "escalated"] += 1
        self.stats["strategy_days"][k] = self.stats["strategy_days"].get(k, 0) + 1
        self.stats["posture_days"][posture] = self.stats["posture_days"].get(posture, 0) + 1


def make_brain(spec: str, out: Path, mode: str, recording: str | None):
    if spec == "rules":
        return RulesBrain()
    if spec == "qwen":
        from copilot.agent.qwen import QwenBrain

        return QwenBrain(Path(recording) if recording else out / "qwen_recording.jsonl", mode)
    if spec == "rules+qwen":
        from copilot.agent.advised import AdvisedQwenBrain

        return AdvisedQwenBrain(Path(recording) if recording else out / "rules_qwen_recording.jsonl", mode)
    if spec.startswith("fixed:"):
        parts = spec.split(":")[1:]
        return FixedBrain(*parts)
    raise SystemExit(f"unknown brain {spec}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument(
        "--brain",
        default="rules",
        help="rules | qwen (Qwen decides) | rules+qwen (the rule recommends, Qwen decides) | fixed:S2[:buffered]",
    )
    ap.add_argument("--name", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fill", type=float, default=0.0)
    ap.add_argument("--info-time", default="12:00", help="stage-1 information time, D-1 local (bess: 12:00)")
    ap.add_argument("--no-replay", action="store_true")
    ap.add_argument("--no-repair", action="store_true", help="no repair call after a rejected decision (week 2)")
    ap.add_argument("--mode", default="record", choices=["record", "replay"], help="model replies (Qwen)")
    ap.add_argument("--recording", default=None, help="recorded model replies (default <out>/<brain>_recording.jsonl)")
    ap.add_argument(
        "--fault",
        action="append",
        default=[],
        help="timeout:YYYY-MM-DD:capacity|day_end  or  derate:YYYY-MM-DD:<p_max MW>",
    )
    ap.add_argument("--events", default=None, help="YAML or JSON list of asset-status events (available_mw limits)")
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
        **({"events": a.events} if a.events else {}),
        **({"prompts": list(brain.prompts)} if hasattr(brain, "prompts") else {}),
    )
    calls_log = out / f"{name}_calls.jsonl"
    calls_log.write_text("")
    feed = LimitFeed(load_events(Path(a.events))) if a.events else None
    orch = Orchestrator(brain, plant, trace, a.start, faults, calls_log, feed)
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
