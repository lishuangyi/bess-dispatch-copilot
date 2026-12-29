"""Phase 8: the brain protocol's schemas and predicates, the hash-chained trace, and the validator adapter."""

import json

import pytest
from pydantic import ValidationError

from copilot.agent.brain import Candidate, Decision, Investigation, RulesBrain, consistent, well_formed
from copilot.agent.run import Trace, verify_trace


def cap(s, c="normal"):
    return Candidate(strategy=s, constraint=c)


def test_investigation_limits():
    with pytest.raises(ValidationError):
        Investigation(concern="none", candidates=(cap("S2"), cap("S3"), cap("S4")))
    with pytest.raises(ValidationError):
        Investigation(concern="anything", candidates=())
    with pytest.raises(ValidationError):
        Investigation(concern="none", candidates=(), extra=1)


def test_well_formed():
    inv = Investigation(concern="none", candidates=(cap("S2"),), checks=("shadow_history",))
    assert well_formed("capacity", inv) is None
    assert well_formed("capacity", Investigation(concern="none", candidates=(Candidate(posture="free_end"),)))
    assert well_formed("day_end", Investigation(concern="none", candidates=(cap("S2"),)))
    assert well_formed("capacity", Investigation(concern="none", candidates=(), checks=("plan_preview",)))


def test_consistent():
    ev = {"S1:normal", "S2:normal", "S2:buffered"}
    ok = Decision(choice=cap("S2"), risk="none", mitigation="none")
    assert consistent("capacity", ok, ev) is None
    assert consistent("capacity", Decision(choice=cap("S3"), risk="none", mitigation="none"), ev)  # not evaluated
    risky = Decision(choice=cap("S2"), risk="evening_spread", mitigation="none")
    assert consistent("capacity", risky, ev)  # states the risk, keeps carry, no mitigation
    assert (
        consistent(
            "capacity", Decision(choice=cap("S2", "buffered"), risk="evening_spread", mitigation="buffered_soc"), ev
        )
        is None
    )
    assert consistent("capacity", Decision(choice=cap("S2"), risk="none", mitigation="fallback_bess"), ev)
    de = Decision(choice=Candidate(posture="as_planned"), risk="none", mitigation="free_end")
    assert consistent("day_end", de, {"posture:as_planned"})


def test_rules_brain_review():
    b = RulesBrain()
    pk = {"situation": {"day": "2025-03-01"}}
    inv = b.investigate("capacity", pk)
    assert inv.checks == ("shadow_history",)
    d = b.decide("capacity", pk, {"shadow_history": {"policies": {"S2": {"l28_vs_bess": -1.0}}}})
    assert d.choice.strategy == "S1" and consistent("capacity", d, {"S1:normal", "S2:normal"}) is None
    d = b.decide("capacity", pk, {"shadow_history": {"policies": {"S2": {"l28_vs_bess": 3.0}}}})
    assert d.choice.strategy == "S2"
    d = b.decide("capacity", {"situation": {"day": "2025-03-02"}}, {})
    assert d.choice.strategy == "S2"  # incumbent kept between reviews


def test_trace_chain(tmp_path):
    t = Trace(tmp_path / "t.jsonl")
    t("2025-01-01", "08:30", "observe", x=1)
    t("2025-01-01", "09:00", "submit_reserve", y=[1, 2])
    assert verify_trace(t.path)
    lines = t.path.read_text().splitlines()
    rec = json.loads(lines[1])
    rec["payload"]["y"] = [1, 3]
    t.path.write_text(lines[0] + "\n" + json.dumps(rec) + "\n")
    assert not verify_trace(t.path)


def _draft(p_dis0=0.0):
    import datetime as dt

    t0 = dt.datetime(2025, 1, 1, 23, tzinfo=dt.UTC)
    starts = [int((t0 + dt.timedelta(hours=h)).timestamp() * 1000) for h in range(24)]
    e = [1.0] * 25
    return {
        "day": "2025-01-02",
        "resolution": "hour",
        "dt_h": 1.0,
        "posture": "as_planned",
        "starts_ms": starts,
        "forecast": [80.0] * 24,
        "p_ch_mw": [0.0] * 24,
        "p_dis_mw": [p_dis0] + [0.0] * 23,
        "e_mwh": e,
        "e_start_mwh": 1.0,
        "fcr_share": [0.0] * 6,
        "afrr_pos_mw": [0.0] * 6,
        "afrr_neg_mw": [0.0] * 6,
        "band_h": 0.375,
        "reserves_relaxed": False,
        "battery": {"soc_min": 0.0, "soc_max": 1.0},
    }


def test_validator_adapter_vetoes():
    from copilot.agent.check import SimulatedApprover, validate

    ok, h = validate(_draft(), e_start_mwh=1.0)
    assert ok.passed, ok.failed
    bad, h2 = validate(_draft(p_dis0=2.0), e_start_mwh=1.0)  # beyond P_max, and the energy path no longer adds up
    assert not bad.passed and h2 != h
    ap = SimulatedApprover()
    ap.register(h, ok)
    ap.register(h2, bad)
    assert ap.approve(h) and not ap.approve(h2)
    tight = _draft()
    tight["battery"] = {"soc_min": 0.6, "soc_max": 0.9}  # an operating constraint tightens the site battery
    assert not validate(tight, e_start_mwh=1.0)[0].passed
    wrong, _ = validate(_draft(), e_start_mwh=0.9)  # the draft agrees with itself, not with the books
    assert wrong.failed == ("start_level",)


def test_qwen_schemas_and_text():
    from copilot.agent.qwen import _dec_schema, _inv_schema, candidates_text, situation_text

    inv = _inv_schema("capacity")
    assert inv["properties"]["candidates"]["maxItems"] == 2
    assert "checks" not in _inv_schema("day_end")["properties"]
    dec = _dec_schema("capacity", ["S1:normal", "S2:buffered"], ["situation", "candidates"])
    assert dec["properties"]["choice"]["enum"] == ["S1:normal", "S2:buffered"]
    assert set(dec["properties"]["mitigation"]["enum"]) == {"none", "fallback_bess", "buffered_soc", "conserve_cycles"}
    assert set(_dec_schema("day_end", ["as_planned"], ["situation"])["properties"]["mitigation"]["enum"]) == {
        "none",
        "free_end",
        "concave_end",
    }
    sit = {
        "day": "2026-04-01",
        "weekday": 2,
        "month": 4,
        "holiday": False,
        "e_start_mwh": 0.0,
        "da_prev": {"mean": 100.0, "min": 50.0, "max": 150.0, "neg_hours": 0},
        "weather": {},
        "forecast": {"mean": 90.0, "min": 40.0, "max": 140.0, "evening_17_21": 120.0, "spread_max_mean": 50.0},
    }
    txt = situation_text({"situation": sit, "incumbent": "S1:normal"})
    assert "Wednesday, month 4" in txt and "2026" not in txt  # no absolute date reaches the model
    v = {
        "offer_pos_mw": [0.0] * 6,
        "offer_neg_mw": [0.0] * 6,
        "quote_pos": [1.0] * 6,
        "quote_neg": [1.0] * 6,
        "p_acc_pos": [None] * 6,
        "p_acc_neg": [0.5] * 6,
        "expected_afrr_pay_eur": 10.0,
        "planned_da_eur_forecast": 100.0,
        "planned_e_end_mwh": 0.0,
        "vs_bess": {"expected_afrr_pay_eur": 0.0, "planned_da_eur_forecast": 0.0, "planned_e_end_mwh": 0.0},
    }
    assert "S1:normal" in candidates_text({"S1:normal": v})


class _FakePlant:
    def __init__(self):
        self.ops = []

    def call(self, op, **kw):
        self.ops.append((op, kw))
        v = {"expected_afrr_pay_eur": 1.0, "planned_da_eur_forecast": 1.0, "planned_e_end_mwh": 0.0}
        return {sid: dict(v) for sid in kw["ids"]}


class _FakeBrain:
    name = "fake"

    def __init__(self, fix: bool):
        self.fix = fix

    def investigate(self, point, packet):
        return Investigation(concern="overnight_carry", candidates=(cap("S2"),))

    def decide(self, point, packet, results):
        return Decision(choice=cap("S2"), risk="evening_spread", mitigation="buffered_soc")

    def repair(self, point, packet, results, rejected, why):
        assert "S2:buffered" in results["candidates"]  # the named variant was evaluated before the repair
        if self.fix:
            return Decision(choice=cap("S2", "buffered"), risk="evening_spread", mitigation="buffered_soc")
        return rejected


@pytest.mark.parametrize("fix", [True, False])
def test_repair_call(tmp_path, fix):
    from copilot.agent.run import Orchestrator

    plant = _FakePlant()
    orch = Orchestrator(_FakeBrain(fix), plant, Trace(tmp_path / "t.jsonl"), "2025-01-01")
    fb = cap("S1")
    choice, how = orch._point("2025-03-02", "08:30", "capacity", {"situation": {"day": "2025-03-02"}}, fb, orch.brain)
    assert ("candidates", {"ids": ["S2"], "constraint": "buffered"}) in plant.ops
    assert orch.stats["repairs"] == 1
    if fix:
        assert (choice, how) == (cap("S2", "buffered"), "brain") and orch.stats["repaired"] == 1
    else:
        assert (choice, how) == (fb, "fallback") and orch.stats.get("repaired", 0) == 0
    assert verify_trace(tmp_path / "t.jsonl")


def test_posthoc_paths_and_transition():
    from copilot.agent.posthoc import capacity_paths, family, transition

    def rec(day, kind, clock="08:30", **p):
        return {"day": day, "clock": clock, "kind": kind, "payload": p}

    def ans(s, c="normal", m="none", r="none"):
        return {
            "choice": {"strategy": s, "constraint": c, "posture": None},
            "evidence": [],
            "risk": r,
            "mitigation": m,
            "reason": "",
        }

    tr = [
        rec("2025-01-01", "start", start="2025-01-01"),
        rec(
            "2025-01-01",
            "tool",
            "08:31",
            op="candidates",
            result={"S2:buffered": {"strategy": "S2", "constraint": "buffered", "feasible": True}},
        ),
        rec(
            "2025-01-01",
            "decide",
            point="capacity",
            answer=ans("S2", m="buffered_soc"),
            rejected="mitigation buffered_soc but the constraint is not buffered",
        ),
        rec("2025-01-01", "repair", point="capacity", answer=ans("S1", r="evening_spread"), rejected=None),
        rec("2025-01-01", "submit_reserve", "09:00", choice=ans("S1")["choice"], how="brain"),
        rec("2025-01-02", "submit_reserve", "09:00", choice=ans("S2")["choice"], how="fallback"),
    ]
    rows = capacity_paths(tr)
    assert [r["path"] for r in rows] == ["repaired", "no_answer"]
    assert rows[0]["carry_to_bess_with_mitigated_carry_available"] is True
    assert transition(rows) == {"carry": {"changed to bess after repair": 1}, "no answer (timeout)": {"fallback": 1}}
    assert (family("S1"), family("S3"), family("S5")) == ("bess", "carry", "quotes")
