"""The combined brain rules+qwen in the daily run (docs/rules_qwen_experiment.md, addendum)."""

import json

import pytest
from test_cards import NO_HISTORY, SITUATION, B, C, history, option

from copilot.agent import cards as cd
from copilot.agent.advised import AdvisedDecision, AdvisedQwenBrain
from copilot.agent.brain import RulesBrain
from copilot.agent.run import Orchestrator, Trace, make_brain, verify_trace
from copilot.classifiers import ModelError

PLAIN = {"evidence_for": [], "evidence_against": [], "risk": "none", "handling": "none", "reason": "r"}


class Plant:
    """S2:normal is worse than S1:normal on N1; the settled history says what `s2` says; S3 is better on N1."""

    def __init__(self, s2=5.0, feasible=True):
        self.s2, self.feasible, self.ops = s2, feasible, []

    def call(self, op, **kw):
        self.ops.append((op, kw))
        if op == "candidates":
            table = {"S1": option(), "S2": option(da=90.0), "S3": option(da=110.0)}
            return {s: dict(table[s]) if self.feasible else {"feasible": False} for s in kw["ids"]}
        if op == "shadow_history":
            return NO_HISTORY if self.s2 is None else history(S1=0.0, S2=self.s2)
        raise AssertionError(op)


class Brain(AdvisedQwenBrain):
    """The real brain with scripted replies in place of the model; an exception among them is raised."""

    def __init__(self, *replies):
        self.name, self.calls, self.requests, self.replies = "rules_qwen", [], [], list(replies)

    def _ask(self, system, user, schema, tag, prompt="brain/1"):
        self.requests.append((tag, prompt, system, user, schema))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def ask(tmp_path, plant, *replies, day="2025-03-01", orch=None):
    """The 08:30 point of one day as Orchestrator.day runs it -> (choice, how, brain, trace)."""
    brain = Brain({"concern": "none", "candidates": []}, *replies)
    orch = orch or Orchestrator(brain, plant, Trace(tmp_path / "t.jsonl"), "2025-01-01")
    packet = {"situation": SITUATION | {"day": day}, "capacity": None, "incumbent": "S4:normal"}
    fb = orch._fallback_capacity(day, packet)
    packet["advice"] = {"recommendation": fb.key, "review_figure": orch.fallback.review_figure}
    choice, how = orch._point(day, "08:30", "capacity", packet, fb, brain)
    assert verify_trace(tmp_path / "t.jsonl")
    return choice.key, how, brain, [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]


def test_the_recommendation_and_the_cards_reach_the_model(tmp_path):
    choice, how, brain, tr = ask(tmp_path, Plant(), PLAIN | {"choice": C, "evidence_against": ["N1"]})
    assert (choice, how) == (C, "brain")
    (_, p1, s1, u1, _), (tag, p2, s2, u2, schema) = brain.requests
    assert (p1, p2, tag) == ("brain/2", "brain/2", "capacity_decide")
    assert s1 == cd.INVESTIGATE and "ecommendation" not in u1  # the first call is blind to the rule
    assert s2 == cd.decide_system(C) and u2.endswith("Recommendation of the rules tool: S2:normal")
    assert "- S2:normal: N1 -10.0, N2 +5.0" in u2 and "Review figure of this month" in u2 and "+5.0 EUR/day" in u2
    assert "S4:normal" not in u2  # yesterday's option would reveal nothing useful and is left out, as in step 1
    assert schema["properties"]["choice"]["enum"] == [B, C]
    rec = next(r["payload"] for r in tr if r["kind"] == "decide")
    assert (rec["recommendation"], rec["review_figure"], rec["reference"]) == (C, 5.0, B)
    assert rec["cards"][C] == {"N1": -10.0, "N2": 5.0}


def test_the_model_may_depart_only_with_a_card(tmp_path):
    ok = PLAIN | {"choice": B, "evidence_for": ["N1"], "evidence_against": ["N2"]}
    assert ask(tmp_path, Plant(), ok)[:2] == (B, "brain")
    bare = PLAIN | {"choice": B, "evidence_against": ["N2"]}
    choice, how, brain, tr = ask(tmp_path, Plant(), bare, bare)  # refused, repaired once, refused again
    assert (choice, how) == (C, "fallback") and len(brain.requests) == 3
    assert "evidence_for is empty" in next(r["payload"]["reason"] for r in tr if r["kind"] == "fallback")


def test_repair_sees_the_rejected_answer(tmp_path):
    first, good = PLAIN | {"choice": C, "handling": "accepted"}, PLAIN | {"choice": C, "evidence_against": ["N1"]}
    choice, how, brain, _ = ask(tmp_path, Plant(), first, good)
    assert (choice, how) == (C, "brain")
    tag, prompt, _, user, _ = brain.requests[-1]
    assert (tag, prompt) == ("capacity_repair", "brain/2+repair/1")
    assert '"handling": "accepted"} was rejected: evidence_against leaves out N1' in user


@pytest.mark.parametrize("reply", [ModelError("no reply"), {"choice": C}, PLAIN | {"choice": "S9"}])
def test_a_missing_or_unusable_reply_takes_the_rules_choice(tmp_path, reply):
    choice, how, brain, _ = ask(tmp_path, Plant(s2=-1.0), reply)
    assert (choice, how) == (B, "fallback") and len(brain.requests) == 2


def test_recommendation_follows_the_monthly_review(tmp_path):
    plant = Plant(s2=None)  # no settled history yet: the rule keeps bess
    _, _, brain, _ = ask(tmp_path, plant, PLAIN | {"choice": B, "evidence_for": ["N1"]}, day="2025-01-01")
    assert "no review yet" in brain.requests[-1][3] and brain.requests[-1][3].endswith("tool: S1:normal")
    orch = Orchestrator(brain, Plant(s2=5.0), Trace(tmp_path / "t.jsonl"), "2025-01-01")
    follow = PLAIN | {"choice": C, "evidence_against": ["N1"]}
    ask(tmp_path, orch.plant, follow, orch=orch)
    orch.plant.s2 = -9.0  # the history turns, but the rule is reviewed only on the first of a month
    _, _, brain, _ = ask(
        tmp_path, orch.plant, PLAIN | {"choice": C, "evidence_against": ["N1", "N2"]}, day="2025-03-02", orch=orch
    )
    assert brain.requests[-1][3].endswith("+5.0 EUR/day\nRecommendation of the rules tool: S2:normal")


def test_an_option_that_was_asked_for_is_evaluated_once(tmp_path):
    plant = Plant()
    brain = Brain({"concern": "none", "candidates": [{"strategy": s, "constraint": "normal"} for s in ("S3", "S2")]})
    inv = brain.investigate("capacity", {"situation": SITUATION})
    orch = Orchestrator(brain, plant, Trace(tmp_path / "t.jsonl"), "2025-01-01")
    res, evaluated = orch._run_checks("2025-03-01", "capacity", inv, brain)
    assert list(res["candidates"]) == [B, C, "S3:normal"] and evaluated == {B, C, "S3:normal"}
    assert [kw["ids"] for op, kw in plant.ops if op == "candidates"] == [["S1", "S2", "S3"]]


def test_without_any_schedule_the_model_is_not_asked(tmp_path):
    choice, how, brain, tr = ask(tmp_path, Plant(feasible=False))
    assert (choice, how) == (C, "fallback") and len(brain.requests) == 1
    assert "no option has a schedule" in next(r["payload"]["error"] for r in tr if r["kind"] == "brain_error")


def test_day_end_is_the_one_of_the_qwen_brain(tmp_path):
    from copilot.agent import qwen

    packet = {
        "situation": SITUATION,
        "chosen": {"strategy": "S2", "constraint": "normal"},
        "award": {"accepted_pos_mw": [0.0] * 6, "accepted_neg_mw": [0.0] * 6, "pay_eur": 1.0},
    }
    preview = {"planned_da_eur_forecast": 1.0, "planned_e_end_mwh": 1.0, "reserves_relaxed": False}
    results = {"plan_preview": {"as_planned": preview}}
    reply = {"choice": "as_planned", "evidence": ["situation"], "risk": "none", "mitigation": "none", "reason": "r"}
    brain = Brain({"concern": "none", "candidates": []}, reply)
    brain.investigate("day_end", packet)
    dec = brain.decide("day_end", packet, results)
    assert brain.judge("day_end", dec, {"posture:as_planned"}, packet, results) is None
    assert brain.basis("day_end", dec, packet, results) == {}
    assert [(r[0], r[1], r[2]) for r in brain.requests] == [
        ("day_end_investigate", "brain/1", qwen.END_INVESTIGATE),
        ("day_end_decide", "brain/1", qwen.END_DECIDE),
    ]


def test_answers_survive_the_change_of_names():
    a = cd.Answer(
        choice="S2:buffered", evidence_for=["N2"], evidence_against=["N1"], risk="none", handling="buffered_soc"
    )
    assert AdvisedDecision.of(a).answer() == a


def test_a_start_in_mid_month_is_refused(tmp_path):
    class Day(Plant):
        def call(self, op, **kw):
            return (
                SITUATION | {"day": kw["day"]}
                if op == "open_day"
                else {}
                if op == "capacity_state"
                else super().call(op, **kw)
            )

    orch = Orchestrator(Brain(), Day(), Trace(tmp_path / "t.jsonl"), "2025-03-08")
    with pytest.raises(SystemExit, match="first day of a month"):
        orch.day("2025-03-08")


def test_the_brains_on_offer(tmp_path):
    assert isinstance(make_brain("rules", tmp_path, "replay", None), RulesBrain)
    b = make_brain("rules+qwen", tmp_path, "replay", None)
    assert isinstance(b, AdvisedQwenBrain) and b.name == "rules_qwen"
    assert not hasattr(
        make_brain("qwen", tmp_path, "replay", None), "always"
    )  # the daily default protocol is untouched


@pytest.mark.parametrize(
    "interval, answer",
    [
        ((0.1, 9.0), "earns more than the rules"),
        ((-4.9, 3.0), "reaches the rules"),
        ((-4.9, -0.5), "reaches the rules"),
        ((-5.0, 2.0), "not decided by these data"),
        ((-12.0, -0.1), "falls short of the rules"),
    ],
)
def test_the_answer_is_fixed_by_the_interval(interval, answer):
    from copilot.agent.report import verdict

    assert verdict(*interval) == answer


def test_reach_counts_departures(tmp_path):
    pl = pytest.importorskip("polars")
    pytest.importorskip("numpy")
    from copilot.agent.report import reach

    trace = Trace(tmp_path / "rules_qwen_trace.jsonl")
    trace("-", "-", "start", start="2025-01-02")
    for day, choice, rejected in (
        ("2025-01-01", B, None),
        ("2025-01-02", C, None),
        ("2025-01-03", B, None),
        ("2025-01-04", B, "x"),
    ):
        s, c = choice.split(":")
        answer = {"choice": {"strategy": s, "constraint": c}}
        trace(day, "08:30", "decide", point="capacity", answer=answer, rejected=rejected, recommendation=C)
    trace("2025-01-04", "08:30", "fallback", point="capacity", choice={}, reason="x")
    days = ["2025-01-02", "2025-01-03", "2025-01-04"]
    (tmp_path / "r").mkdir()
    pl.DataFrame({"day": days, "policy": ["rules_qwen"] * 3, "net": [10.0, 4.0, 7.0]}).write_parquet(
        tmp_path / "net.parquet"
    )
    pl.DataFrame({"day": days, "policy": ["rules"] * 3, "net": [10.0, 9.0, 7.0]}).write_parquet(
        tmp_path / "r/net.parquet"
    )
    res = reach(tmp_path, tmp_path / "r")
    assert res["days"] == 3 and res["by_choice"]["departed"] == {"days": 1, "sum_eur": -5.0, "mean_eur": -5.0}
    assert {k: v["days"] for k, v in res["by_choice"].items()} == {"followed": 1, "departed": 1, "fallback": 1}
