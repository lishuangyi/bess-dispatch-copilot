"""Phase 3B stage 1: limit snapshots, the offer check and ladder, re-planning until noon, and the seeded vetoes.

The orchestrator runs against a small fake plant whose schedules are idle, so no price data and no solver are needed."""

import datetime as dt
import json
import os
from pathlib import Path

import pytest

from copilot.agent.brain import FixedBrain
from copilot.agent.check import EnergyBook, SimulatedApprover, held_above_cap, validate
from copilot.agent.episodes import ARRIVALS, DAYS, LIMITS, active_snapshot, limit_events, seeded
from copilot.agent.limit_events import NO_LIMITS, LimitFeed, load_events, local
from copilot.agent.plant import PlantError, PlantInfeasible
from copilot.agent.run import Orchestrator, TechnicalError, Trace
from copilot.schemas import AssetStatusPayload, Event
from copilot.validator import day_slots, derive_limits, slot_blocks

DAY = "2025-02-05"
D = dt.date.fromisoformat(DAY)


def event(mw=0.6, a="16:00", b="20:00", at="08:00", version=1, retracted=False, key="k", site="BESS-01", **payload):
    return Event(
        source="site-ems",
        dedupe_key=key,
        version=version,
        asset_id=site,
        available_at=local(D, at, -1),
        effective_at=local(D, a),
        effective_until=local(D, b),
        retracted=retracted,
        payload=AssetStatusPayload(available_mw=mw, **payload),
    )


def at(clock):
    return local(D, clock, -1)


# ---------------------------------------------------------------------- snapshots
def test_snapshot_versions_and_retraction():
    feed = LimitFeed(
        [event(), event(0.4, at="08:55", version=2), event(0.4, at="10:20", version=3, retracted=True)], "BESS-01"
    )
    assert feed.at(D, at("07:59")) == NO_LIMITS  # nothing before it is available
    assert [w["available_mw"] for w in feed.at(D, at("08:00")).windows()] == [0.6]
    assert [w["available_mw"] for w in feed.at(D, at("08:55")).windows()] == [0.4]
    assert feed.at(D, at("10:20")).id == NO_LIMITS.id
    assert len({feed.at(D, at(c)).id for c in ("08:00", "08:55", "10:20")}) == 3
    assert feed.at(D, at("08:10")).id == feed.at(D, at("08:50")).id  # the same facts, the same identifier


def test_snapshot_other_site_other_day_other_limits():
    feed = LimitFeed([event(site="BESS-02"), event(key="x", a="00:00", b="24:00", mw=0.2)], "BESS-01")
    assert len(feed.at(D, at("12:00")).facts) == 1
    assert not feed.concerns(D + dt.timedelta(days=1))  # the interval ends at midnight
    assert not LimitFeed([event(site="BESS-02")], "BESS-01").concerns(D)
    with pytest.raises(ValueError, match="available_mw limits only"):
        LimitFeed([event(e_min_mwh=0.5)], "BESS-01")


def test_a_later_version_can_move_the_limit_away():
    moved = event(version=2, at="09:00").model_copy(
        update={"effective_at": local(D, "10:00", 3), "effective_until": local(D, "12:00", 3)}
    )
    feed = LimitFeed([event(), moved], "BESS-01")
    assert feed.at(D, at("08:30")).facts and not feed.at(D, at("09:30")).facts


def test_load_events(tmp_path):
    p = tmp_path / "events.json"
    p.write_text(json.dumps([event().model_dump(mode="json")]))
    assert load_events(p) == [event()]


# ---------------------------------------------------------------------- slots
def limited(day, limit, dt_h):
    from types import SimpleNamespace

    snap = active_snapshot(day, limit)
    starts = day_slots(dt.date.fromisoformat(day), dt_h)
    caps = derive_limits(SimpleNamespace(events=snap.visible, site_id="BESS-01"), starts, dt_h)["caps_mw"]
    return [k for k in range(len(starts)) if caps[k] < 1.0], starts, caps


@pytest.mark.parametrize(
    ("day", "limit", "dt_h", "slots"),
    [
        ("2025-02-09", "W1", 1.0, range(16, 20)),
        ("2025-02-09", "W2", 1.0, [18]),  # a quarter-hour limits the whole hourly slot
        ("2026-04-10", "W2", 0.25, [73]),
        ("2025-02-09", "W3", 1.0, range(0, 6)),  # clipped at the start of the day
        ("2025-02-09", "W4", 1.0, [22, 23]),  # and at its end
        ("2025-03-30", "W3", 1.0, range(0, 5)),  # 23 h: 02:00-03:00 does not exist
        ("2025-03-30", "W4", 1.0, [21, 22]),
        ("2025-10-26", "W3", 0.25, range(0, 28)),  # 25 h: 02:00-03:00 twice
        ("2026-03-29", "W5", 0.25, range(32, 48)),
    ],
)
def test_limited_slots(day, limit, dt_h, slots):
    assert limited(day, limit, dt_h)[0] == list(slots)


def test_overlapping_limits_take_the_lower():
    _, starts, caps = limited("2025-02-09", "W6", 1.0)
    assert list(caps[8:17]) == [0.8] * 9 and list(caps[17:21]) == [0.3] * 4


def test_registered_design():
    assert len(DAYS) == len(set(DAYS)) == 24 and len(LIMITS) == len(ARRIVALS) == 6
    assert all(len({e.fact_key for e in limit_events(d, "W6", "X2")}) == 2 for d in DAYS)


# ---------------------------------------------------------------------- the orchestrator on a fake plant
class FakePlant:
    """Idle schedules, so the stored energy stays at `e`.

    An option offers `want` MW of POS in every block, cut to what the caps leave."""

    def __init__(self, fcr=0.0, want=0.8, broken=None, liar=False, e=1.0):
        self.y, self.want, self.broken, self.liar = [fcr] * 6, want, broken or {}, liar
        self.e, self.p_dis0 = e, 0.0  # p_dis0: MW discharged in the first hour of a plan for the DA market
        self.log = []

    def call(self, op, **kw):
        self.log.append(op)
        if op in self.broken:
            raise self.broken[op]
        return getattr(self, op)(**kw)

    def open_day(self, day):
        self.day, self.caps, self.snap = dt.date.fromisoformat(day), None, None
        self.starts = day_slots(self.day, 1.0)
        self.blk = slot_blocks(self.starts)
        return {"day": day, "forecast": {"mean": 80.0}}

    def capacity_state(self):
        return {}

    def set_limits(self, snapshot_id, windows):
        self.snap, caps = snapshot_id, [1.0] * 24
        for w in windows:
            for k, t in enumerate(self.starts):
                a = t.timestamp() * 1000
                if a < w["end_ms"] and a + 3.6e6 > w["start_ms"]:
                    caps[k] = min(caps[k], w["available_mw"])
        self.caps = caps if min(caps) < 1.0 else None
        return {"dt_h": 1.0, "limited_slots": sum(c < 1.0 for c in caps)}

    def _room(self):
        caps = self.caps or [1.0] * 24
        return [min(c for c, b in zip(caps, self.blk, strict=True) if b == i) - self.y[i] for i in range(6)]

    def _size(self, sid):
        room = self._room()
        if min(room) < 0:
            raise PlantInfeasible("MILP failed: status=2 ")
        return [0.0 if sid == "S0" else self.want if self.liar else min(self.want, r) for r in room]

    def _draft(self, pos, p_dis0=0.0):
        return {
            "day": self.day.isoformat(),
            "resolution": "hour",
            "dt_h": 1.0,
            "posture": "as_planned",
            "starts_ms": [int(t.timestamp() * 1000) for t in self.starts],
            "forecast": [80.0] * 24,
            "p_ch_mw": [0.0] * 24,
            "p_dis_mw": [p_dis0] + [0.0] * 23,
            "e_mwh": [self.e] + [self.e - p_dis0 / 0.95] * 24,
            "e_start_mwh": self.e,
            "fcr_share": self.y,
            "afrr_pos_mw": pos,
            "afrr_neg_mw": [0.0] * 6,
            "band_h": 0.375,
            "reserves_relaxed": False,
            "planned_da_eur_forecast": 0.0,
            "planned_e_end_mwh": self.e - p_dis0 / 0.95,
            "battery": {"soc_min": 0.0, "soc_max": 1.0, "eta_ch": 0.95, "eta_dis": 0.95},
        }

    def candidates(self, ids, constraint):
        try:
            self._size("S1")
        except PlantInfeasible:
            return {i: {"strategy": i, "constraint": constraint, "feasible": False} for i in ids}
        x = dict.fromkeys(("expected_afrr_pay_eur", "planned_da_eur_forecast", "planned_e_end_mwh"), 1.0)
        return {i: {"strategy": i, "constraint": constraint, "feasible": True, **x} for i in ids}

    def offer(self, sid, constraint):
        pos = self._size(sid)
        return {
            "snapshot_id": self.snap,
            "fcr_share": self.y,
            "offer_pos_mw": pos,
            "offer_neg_mw": [0.0] * 6,
            "draft": self._draft(pos),
        }

    def submit_reserve(self, sid, constraint):
        self.sent = self._size(sid)
        return {"offer_pos_mw": self.sent}

    def submit_none(self):
        self.sent = [0.0] * 6
        return {"offer_pos_mw": self.sent}

    def auction(self):
        return {"accepted_pos_mw": self.sent}

    def commitments(self):
        z = [0.0] * 6
        won = "auction" in self.log[self.log.index("open_day") :]
        return {
            "fcr_share": self.y,
            "offer_pos_mw": self.sent,
            "offer_neg_mw": z,
            "accepted_pos_mw": self.sent if won else None,
            "accepted_neg_mw": z if won else None,
        }

    def plan_da(self, posture):
        if any(p > r + 1e-9 for p, r in zip(self.sent, self._room(), strict=True)):
            raise PlantInfeasible("MILP failed: status=2 ")
        self.plan = self._draft(self.sent, self.p_dis0)
        return self.plan

    def _plan_of(self, day):
        self.open_day(day)
        return self._draft([0.0] * 6)

    def close_day(self):
        self.e = self.plan["e_mwh"][-1]
        return {"booked": True}


def one_day(tmp_path, events, plant=None, strategy="S2", book=False, **kw):
    plant = plant or FakePlant(**kw)
    t = Trace(tmp_path / "t.jsonl")
    o = Orchestrator(FixedBrain(strategy), plant, t, "2025-01-01", feed=LimitFeed(events, "BESS-01"))
    o.day(DAY, book=book)
    return [json.loads(x) for x in t.path.read_text().splitlines()], plant, o


def kinds(tr, *names):
    return [(r["clock"], r["kind"]) for r in tr if r["kind"] in names]


def final(tr):
    r = tr[-1]
    assert r["clock"] == "12:00"
    return r["kind"], r["payload"].get("reason")


def test_day_without_limits(tmp_path):
    tr, plant, _ = one_day(tmp_path, [], book=True)
    assert final(tr) == ("freeze", None) and "set_limits" not in plant.log
    assert plant.sent == [0.8] * 6 and kinds(tr, "offer_check") == [("08:59", "offer_check")]


def test_early_limit_is_sized_into_the_offer(tmp_path):
    tr, plant, _ = one_day(tmp_path, [event()])
    assert plant.sent == [0.8, 0.8, 0.8, 0.8, 0.6, 0.8] and final(tr) == ("freeze", None)
    assert kinds(tr, "limits") == [("08:30", "limits")]


def test_limit_between_choice_and_gate(tmp_path):
    tr, plant, _ = one_day(tmp_path, [event(at="08:55")])
    assert plant.sent[4] == 0.6 and kinds(tr, "limits") == [("08:59", "limits")]
    # after the 08:59 check: the checked offers are stale and are made again before they are sent
    e = event().model_copy(update={"available_at": at("08:59:30")})
    tr, plant, _ = one_day(tmp_path, [e])
    assert plant.sent[4] == 0.6
    assert kinds(tr, "offer_check") == [("08:59", "offer_check"), ("09:00", "offer_check")]
    # exactly at the gate is too late
    tr, plant, _ = one_day(tmp_path, [event(at="09:00")])
    assert plant.sent[4] == 0.8 and final(tr) == ("escalate", "commitment_undeliverable")


def test_late_limit_withdraws_the_approval(tmp_path):
    tr, plant, _ = one_day(tmp_path, [event(at="10:30")])
    assert plant.sent == [0.8] * 6 and final(tr) == ("escalate", "commitment_undeliverable")
    assert ("10:30", "approval_withdrawn") in kinds(tr, "approval_withdrawn")
    tr, _, _ = one_day(tmp_path, [event(at="10:30", mw=0.9)])  # still deliverable: planned and approved again
    assert final(tr) == ("freeze", None) and [r["clock"] for r in tr if r["kind"] == "approval"] == ["10:05", "10:30"]
    tr, _, _ = one_day(tmp_path, [event(at="12:00")])  # exactly at the gate is late
    assert final(tr) == ("freeze", None) and not kinds(tr, "limits")


def test_escalation_is_provisional_until_noon(tmp_path):
    ev = [event(at="09:30"), event(at="11:40", version=2, retracted=True)]
    tr, _, _ = one_day(tmp_path, ev)
    assert kinds(tr, "provisional_escalation") == [("10:05", "provisional_escalation")]
    assert final(tr) == ("freeze", None)


def test_withdrawn_limits(tmp_path):
    x1 = [event(), event(at="08:45", version=2, retracted=True)]
    tr, plant, _ = one_day(tmp_path, x1)
    assert plant.sent == [0.8] * 6 and final(tr) == ("freeze", None)
    x2 = [event(), event(at="10:20", version=2, retracted=True)]
    tr, plant, _ = one_day(tmp_path, x2)
    assert plant.sent[4] == 0.6 and final(tr) == ("freeze", None)  # the offers do not come back


def test_fcr_conflict_and_recovery(tmp_path):
    tr, plant, _ = one_day(tmp_path, [event(0.4)], fcr=0.5)
    assert plant.sent == [0.0] * 6 and final(tr) == ("escalate", "fcr_conflict")
    assert [r["payload"]["option"] for r in tr if r["kind"] == "offer_check"] == ["S2:normal", "S1:normal", "S0:normal"]
    tr, plant, _ = one_day(tmp_path, [event(0.4), event(at="10:20", version=2, retracted=True)], fcr=0.5)
    assert plant.sent == [0.0] * 6 and final(tr) == ("freeze", None)


def test_the_choice_survives_a_limit_that_is_withdrawn_before_the_gate(tmp_path):
    """At 08:30 no option has a schedule; at 08:45 the limit is gone, and the brain's S2 is sent, not the fallback."""
    tr, plant, _ = one_day(tmp_path, [event(0.4), event(at="08:45", version=2, retracted=True)], fcr=0.5)
    sent = next(r["payload"] for r in tr if r["kind"] == "submit_reserve")
    assert (sent["choice"]["strategy"], sent["how"]) == ("S2", "brain") and plant.sent == [0.5] * 6


def test_ladder_after_a_failed_offer_check(tmp_path):
    tr, plant, _ = one_day(tmp_path, [event()], liar=True)  # the plant offers more than the cap leaves
    got = [(r["payload"]["option"], r["payload"]["passed"]) for r in tr if r["kind"] == "offer_check"]
    assert got == [("S2:normal", False), ("S1:normal", False), ("S0:normal", True)] and plant.sent == [0.0] * 6


def test_no_fallback_when_no_posture_has_a_schedule(tmp_path):
    tr, _, _ = one_day(tmp_path, [event(at="09:30")])
    assert final(tr) == ("escalate", "commitment_undeliverable") and not kinds(tr, "fallback", "brain_error")


@pytest.mark.parametrize("op", ["candidates", "offer", "plan_da"])
def test_a_solver_fault_is_not_an_escalation(tmp_path, op):
    with pytest.raises(TechnicalError):
        one_day(tmp_path, [event()], broken={op: PlantError("SolverFault: status=1 time limit")})
    tr = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert kinds(tr, "technical_error") and not kinds(tr, "escalate", "freeze", "provisional_escalation")


def test_a_plant_fault_after_a_withdrawal_is_technical_too(tmp_path):
    """No limit is active any more at 10:02, but the day still is one with limits."""
    ev = [event(), event(at="08:45", version=2, retracted=True)]
    with pytest.raises(TechnicalError):
        one_day(tmp_path, ev, broken={"plan_da": PlantError("unreadable plant answer")})


class Pipe:
    """The plant's end of the channel, with canned answer lines."""

    def __init__(self, *lines):
        self.lines, self.sent, self.stdin, self.stdout = list(lines), [], self, self

    def write(self, text):
        self.sent.append(json.loads(text))

    def flush(self):
        pass

    def readline(self):
        return self.lines.pop(0) if self.lines else ""


def client(*lines):
    from copilot.agent.plant import PlantClient

    c = PlantClient.__new__(PlantClient)
    c.p, c.n, c.broken = Pipe(*lines), 0, None
    return c


def test_the_channel_accepts_only_the_answer_to_its_request():
    c = client('{"id": 1, "ok": true, "out": {"x": 1}}\n', '{"id": 2, "ok": false, "kind": "infeasible"}\n')
    assert c.call("a", k=1) == {"x": 1} and c.p.sent == [{"op": "a", "k": 1, "id": 1}]
    with pytest.raises(PlantInfeasible):
        c.call("b")
    assert c.broken is None  # an error answer does not spoil the channel


@pytest.mark.parametrize(
    "line", ["HighsMipSolverData::transformNewIntegerFeasibleSolution\n", '{"id": 7, "ok": true}\n', ""]
)
def test_a_spoiled_channel_stays_closed(line):
    c = client(line, '{"id": 1, "ok": true, "out": {}}\n', '{"id": 2, "ok": true, "out": {}}\n')
    for _ in range(2):
        with pytest.raises(PlantError) as e:
            c.call("a")
        assert not isinstance(e.value, PlantInfeasible)
    assert len(c.p.sent) == 1  # nothing is sent after the first fault


@pytest.mark.local_data
@pytest.mark.skipif("BESS_ARTIFACT_ROOT" not in os.environ, reason="needs bess's interpreter")
def test_native_prints_do_not_reach_the_answers():
    import subprocess

    from copilot.agent.plant import BESS_PYTHON, REPO

    code = (
        "import os, sys; sys.path.insert(0, 'scripts/agent'); import plant; out = plant.answer_channel(); "
        "os.write(1, b'native\\n'); print('python', flush=True); out.write('answer\\n'); out.flush()"
    )
    r = subprocess.run([BESS_PYTHON, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    assert r.stdout == "answer\n" and "native" in r.stderr and "python" in r.stderr


def test_an_escalated_day_cannot_be_booked(tmp_path):
    with pytest.raises(TechnicalError, match="cannot continue"):
        one_day(tmp_path, [event(at="10:30")], book=True)


def test_derate_fault_and_events_do_not_mix(tmp_path):
    o = Orchestrator(
        FixedBrain("S1"),
        FakePlant(),
        Trace(tmp_path / "t.jsonl"),
        "2025-01-01",
        {(DAY, "derate"): 0.8},
        feed=LimitFeed([event()], "BESS-01"),
    )
    with pytest.raises(ValueError, match="derate"):
        o.day(DAY)


# ---------------------------------------------------------------------- the start energy
NEXT = "2025-02-06"


def two_days(tmp_path, plant, between=lambda plant: None, faults=None, events=()):
    """Two booked days in a row; `between` may tamper with the plant after the first."""
    t = Trace(tmp_path / "t.jsonl")
    o = Orchestrator(FixedBrain("S2"), plant, t, "2025-01-01", faults, feed=LimitFeed(events, "BESS-01"))
    o.day(DAY)
    between(plant)
    try:
        o.day(NEXT)
    finally:
        tr = [json.loads(x) for x in t.path.read_text().splitlines()]
    return tr, o


@pytest.mark.parametrize("events", [(), (event(at="08:00", mw=0.9),)])
def test_the_energy_is_carried_into_the_next_day(tmp_path, events):
    plant = FakePlant(want=0.1)
    plant.p_dis0 = 0.19
    tr, o = two_days(tmp_path, plant, events=events)
    assert [r["kind"] for r in tr if r["clock"] == "12:00" and r["kind"] != "tool"] == ["freeze", "freeze"]
    assert plant.e == pytest.approx(0.6) and o.energy.start("2025-02-07") == pytest.approx(0.6)


@pytest.mark.parametrize("wrong", [1.0, 0.8 + 2e-5, 0.0])
def test_a_wrong_start_energy_stops_the_day_before_the_offers(tmp_path, wrong):
    """The plant forgets or changes what is stored: its own drafts agree with themselves, the books do not."""
    plant = FakePlant(want=0.0)
    plant.p_dis0 = 0.19
    with pytest.raises(TechnicalError, match="start_level"):
        two_days(tmp_path, plant, lambda p: setattr(p, "e", wrong))
    tr = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines() if NEXT in x]
    assert (tr[-1]["clock"], tr[-1]["kind"]) == ("08:59", "technical_error")
    assert not kinds(tr, "submit_reserve", "approval", "freeze")


@pytest.mark.parametrize("events", [[], [event(at="08:00", mw=0.9)]])
def test_a_wrong_start_energy_in_the_plan_is_never_booked(tmp_path, events):
    """The offers were right; the plan for the DA market starts from another energy."""

    class Drifts(FakePlant):
        def auction(self):
            self.e = 0.9
            return super().auction()

    plant = Drifts()
    with pytest.raises(TechnicalError, match="10:05: start_level: the draft has 0.9 MWh, the books 1.0 MWh"):
        one_day(tmp_path, events, plant=plant, book=True)
    assert "submit_reserve" in plant.log and "close_day" not in plant.log


def test_the_first_day_and_a_gap_start_at_the_initial_level(tmp_path):
    book = EnergyBook()
    assert book.start(DAY) == 1.0
    book.close(FakePlant(e=0.4)._plan_of(DAY))
    assert book.start(NEXT) == 0.4 and book.start("2025-02-07") == 1.0
    with pytest.raises(TechnicalError, match="start_level"):
        one_day(tmp_path, [], plant=FakePlant(e=1.05, want=0.0))


def test_a_day_that_is_not_booked_leaves_the_books_alone(tmp_path):
    plant = FakePlant(want=0.0)
    plant.p_dis0 = 0.19
    _, _, o = one_day(tmp_path, [], plant=plant, book=False)
    assert o.energy.start(NEXT) == 1.0


def test_an_escalated_day_without_limit_events_is_booked_as_the_plant_books_it(tmp_path):
    """The derate of phase 2: no approved plan, but the plant books its last one, and the next day starts from it."""
    plant = FakePlant(want=0.0)
    plant.p_dis0 = 0.85  # too much under the derate
    plan_da = plant.plan_da

    def under_derate(posture, p_max_mw=None):
        if p_max_mw:
            raise PlantInfeasible("MILP failed: status=2 ")
        return plan_da(posture)

    plant.plan_da = under_derate
    stop = lambda p: setattr(p, "p_dis0", 0.0)  # noqa: E731  (the second day stands still)
    tr, o = two_days(tmp_path, plant, stop, faults={(DAY, "derate"): 0.8})
    assert [r["kind"] for r in tr if r["clock"] == "12:00" and r["kind"] != "tool"] == ["escalate", "freeze"]
    assert o.energy.start("2025-02-07") == plant.e < 0.2  # not the initial level


# ---------------------------------------------------------------------- approvals and seeded violations
def test_approval_is_bound_to_the_snapshot():
    p = FakePlant()
    p.open_day(DAY)
    val, h = validate(p._draft([0.0] * 6), e_start_mwh=1.0)
    ap = SimulatedApprover()
    assert not ap.approve(h, "s1")  # never validated
    ap.register(h, val, "s1")
    assert not ap.approve(h, "s2") and not ap.holds(h, "s1")
    assert ap.approve(h, "s1") and ap.holds(h, "s1") and not ap.holds(h, "s2")
    ap.withdraw(h)
    assert not ap.holds(h, "s1") and not ap.approve(h, "s1")


@pytest.mark.parametrize("limit", list(LIMITS))
def test_seeded_violations_are_vetoed(limit):
    p = FakePlant(want=1.0)
    p.open_day(DAY)
    offer = p.offer("S2", "normal")
    offer["draft"]["e_mwh"], offer["draft"]["e_start_mwh"] = [1.06] * 25, 1.06  # enough energy for 1 MW of POS
    early = {
        "draft": p._draft([0.0] * 6),
        "award": {"fcr_share": [0.0] * 6, "accepted_pos_mw": [0.0] * 6, "accepted_neg_mw": [0.0] * 6},
    }
    got = seeded(DAY, limit, {"offer": offer}, early)
    assert [k for k, _ in got] == [
        "unlimited offers",
        "slot above its cap",
        "own reserve figures",
        "no energy behind the reserve",
        "stale approval",
    ]
    assert all(ok for _, ok in got), got


def test_held_above_cap():
    com = {"fcr_share": [0.0, 0, 0, 0, 0.5, 0], "pos_mw": [0.4] * 6, "neg_mw": [0.0] * 6}
    over = held_above_cap(DAY, 1.0, com, LimitFeed([event(0.3)], "BESS-01").at(D, at("12:00")).visible)
    assert over["pos"].sum() == pytest.approx(4 * 0.6) and over["fcr"].sum() == pytest.approx(4 * 0.2)
    assert held_above_cap(DAY, 1.0, com, ())["pos"].sum() == 0


# ---------------------------------------------------------------------- the real plant
@pytest.mark.local_data
@pytest.mark.skipif("BESS_ARTIFACT_ROOT" not in os.environ, reason="needs bess's artifacts")
def test_real_plant_branches(tmp_path):
    from copilot.agent import episodes

    out = Path(tmp_path)
    ns = type("A", (), dict(out=str(out), end="2025-01-11", days="2025-01-11", limits="W1", shard=None, arrivals=None))
    episodes.run(ns)
    episodes.report(type("A", (), dict(dir=str(out), second=str(out))))
    rep = json.loads((out / "report.json").read_text())
    assert all(v["pass"] for k, v in rep.items() if k != "table"), rep
