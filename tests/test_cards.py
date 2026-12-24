"""Phase 3A (docs/rules_qwen_experiment.md): protocol brain/2 (cards, checker, texts) and the frozen loop."""

import http.client
import json
import re
import urllib.error
from pathlib import Path

import pytest

from copilot.agent import cards as cd
from copilot.agent.brain import CONSTRAINTS, RISKS, STRATEGIES
from copilot.agent.frozen import (
    BOOK_COLUMNS,
    Frozen,
    check_books,
    check_integrity,
    check_replay,
    descriptive,
    latency,
    states,
    watch_failures,
)
from copilot.agent.run import Trace, verify_trace

DOC = Path(__file__).resolve().parents[1] / "docs/rules_qwen_experiment.md"
B, C = "S1:normal", "S2:normal"


def option(pay=10.0, da=100.0, e=0.0, feasible=True):
    if not feasible:
        return {"feasible": False}
    return {
        "feasible": True,
        "offer_pos_mw": [0.0] * 6,
        "offer_neg_mw": [0.0] * 6,
        "quote_pos": [1.0] * 6,
        "quote_neg": [1.0] * 6,
        "p_acc_pos": [None] * 6,
        "p_acc_neg": [0.5] * 6,
        "expected_afrr_pay_eur": pay,
        "planned_da_eur_forecast": da,
        "planned_e_end_mwh": e,
        "vs_bess": {
            "expected_afrr_pay_eur": pay - 10.0,
            "planned_da_eur_forecast": da - 100.0,
            "planned_e_end_mwh": e,
        },
    }


def history(**vs_bess):
    return {
        "settled_through": "2025-03-05",
        "policies": {
            k: {
                "l28_net": 100.0,
                "p28_net": 90.0,
                "l28_vs_bess": v,
                "p28_vs_bess": 1.0,
                "weekly_vs_bess": [1.0, 2.0, 3.0, 4.0],
                "l28_vs_bess_without_best_week": 2.0,
            }
            for k, v in vs_bess.items()
        },
    }


NO_HISTORY = {"settled_through": None, "policies": {}, "note": "fewer than 56 settled days"}
SITUATION = {
    "day": "2025-03-08",
    "weekday": 5,
    "month": 3,
    "holiday": False,
    "e_start_mwh": 1.0,
    "da_prev": {"mean": 100.0, "min": 50.0, "max": 150.0, "neg_hours": 0},
    "weather": {},
    "forecast": {"mean": 100.0, "min": 40.0, "max": 140.0, "evening_17_21": 120.0, "spread_max_mean": 40.0},
}


def answer(choice, ef=(), ea=(), handling="none", risk="none"):
    return cd.Answer(choice=choice, evidence_for=ef, evidence_against=ea, risk=risk, handling=handling, reason="r")


# ---------------------------------------------------------------------- cards
def test_net_cards():
    cands = {
        B: option(),
        C: option(pay=30.0, da=60.0, e=1.0),
        "S2:buffered": option(),
        "S6:normal": option(),
        "S3:normal": option(feasible=False),
    }
    v = cd.energy_price(100.0)
    assert v == pytest.approx(95.0) and cd.energy_price(-20.0) == 0.0
    t = cd.net_cards(cands, history(S1=0.0, S2=-3.0), v)
    assert t[B] == {"N1": 0.0, "N2": 0.0}
    assert t[C]["N1"] == pytest.approx(20.0 - 40.0 + 95.0) and t[C]["N2"] == -3.0
    assert t["S2:buffered"]["N2"] is None and t["S6:normal"]["N2"] is None  # not normal; no shadow chain
    assert "S3:normal" not in t
    assert cd.net_cards(cands, NO_HISTORY, v)[C]["N2"] is None


def test_favours_tolerance_and_na():
    t = {B: {"N1": 0.0, "N2": 0.0}, C: {"N1": 0.5, "N2": -0.5}, "x": {"N1": 0.44, "N2": None}}
    assert cd.favours(t, C, B) == ("N1",) and cd.favours(t, B, C) == ("N2",)
    assert cd.favours(t, "x", B) == () and cd.favours(t, B, "x") == ()
    assert cd.favours(t, C, "absent") == ()
    # compared as shown (one decimal): +0.5 and -0.0 differ by 0.5 although the raw values differ by 0.46 or less
    shown = {"a": {"N1": 0.46, "N2": 0.54}, "b": {"N1": -0.04, "N2": 0.0}, "c": {"N1": 0.0, "N2": 0.14}}
    assert cd.cards_text({"a": shown["a"]}).endswith("a: N1 +0.5, N2 +0.5")
    assert cd.favours(shown, "a", "b") == ("N1", "N2") and cd.favours(shown, "b", "a") == ()
    assert cd.favours(shown, "a", "c") == ("N1",)  # N2 is shown as 0.5 and 0.1: a difference of 0.4
    assert cd.favours({"a": {"N1": 10.3, "N2": None}, "b": {"N1": 9.8, "N2": 1.0}}, "a", "b") == ("N1",)


def test_reference_option():
    assert cd.reference(B, None) == C and cd.reference(C, None) == B and cd.reference("S3:normal", None) == B
    assert cd.reference(B, B) == C and cd.reference(C, C) == B
    assert cd.reference(C, B) == B and cd.reference(B, C) == C and cd.reference("S2:buffered", C) == C


# ---------------------------------------------------------------------- checker
TABLE = {B: {"N1": 0.0, "N2": 0.0}, C: {"N1": 5.0, "N2": -5.0}, "S2:buffered": {"N1": 0.1, "N2": None}}


def test_rule_1_evaluated():
    assert cd.check(answer(B, ea=("N1",)), TABLE, B) is None
    why = cd.check(answer("S3:normal"), TABLE, B)
    assert "S3:normal is not an evaluated" in why and B in why


def test_rule_2_handling():
    assert cd.check(answer("S2:buffered", handling="buffered_soc"), TABLE, "S2:buffered") is None
    for h in ("buffered_soc", "conserve_cycles"):
        why = cd.check(answer(C, handling=h), TABLE, C)
        assert h in why and C in why and B in why


def test_rule_3_evidence_for():
    assert cd.check(answer(C, ef=("N1",), ea=("N2",)), TABLE, B) is None
    why = cd.check(answer(C, ef=("N2",), ea=("N2",)), TABLE, B)
    assert why.startswith("evidence_for names N2") and C in why and B in why


def test_rule_4_evidence_against():
    assert cd.check(answer(B, ea=("N1",)), TABLE, B) is None  # followed: compared with S2:normal
    missing = cd.check(answer(B), {B: TABLE[B], C: {"N1": 5.0, "N2": None}}, B)
    assert missing.startswith("evidence_against leaves out N1") and B in missing and C in missing
    extra = cd.check(answer(B, ea=("N1", "N2")), TABLE, B)
    assert extra.startswith("evidence_against names N2") and B in extra and C in extra


def test_rule_5_evidence_for_not_empty():
    why = cd.check(answer(C, ea=("N2",)), TABLE, B)
    assert why.startswith("evidence_for is empty") and C in why and B in why
    assert cd.check(answer(B, ea=("N1",)), TABLE, B) is None  # waived: the recommendation
    level = {B: {"N1": 0.0, "N2": 0.0}, C: {"N1": 0.2, "N2": None}}
    assert cd.check(answer(C), level, None) is None  # P1: no card favours either side
    assert cd.check(answer(C), level, B)  # a departure still needs a card
    assert cd.check(answer(C, ea=("N2",)), TABLE, None)  # P1 with cards: not waived


@pytest.mark.parametrize("rec", [None, B, C])
def test_every_option_can_be_chosen_with_an_accepted_risk(rec):
    """G4: no strategy or constraint is out of reach once a card favours it (or it is the recommendation)."""
    for s in STRATEGIES:
        for con in CONSTRAINTS:
            x = f"{s}:{con}"
            table = {B: {"N1": 0.0, "N2": 0.0}, C: {"N1": 0.0, "N2": 0.0}}
            table[x] = {"N1": 10.0, "N2": None}
            ref = cd.reference(x, rec)
            ef = cd.favours(table, x, ref)
            for risk in RISKS:
                ans = answer(x, ef=ef, ea=cd.favours(table, ref, x), handling="accepted", risk=risk)
                assert cd.check(ans, table, rec) is None, (x, rec, risk)


# ---------------------------------------------------------------------- texts
def quoted_paragraphs() -> list[str]:
    out, cur = [], []
    for line in DOC.read_text(encoding="utf-8").split("## Appendix")[1].splitlines() + [""]:
        if line.startswith("> ") and not line.startswith("> - "):
            cur.append(line[2:])
        elif cur:
            out.append(" ".join(cur))
            cur = []
    return out


def test_texts_are_the_registered_ones():
    paras = quoted_paragraphs()
    assert cd.INVESTIGATE.endswith("\n\n" + paras[0])
    for text in (cd._STEP2, cd._CARDS, cd._ALONE, cd._ADVISED, cd._ANSWER):
        assert text in paras
    assert cd.decide_system(None).split("\n\n")[-4:] == [cd._STEP2, cd._CARDS, cd._ALONE, cd._ANSWER]
    assert cd.decide_system(C).split("\n\n")[-4:] == [cd._STEP2, cd._CARDS, cd._ADVISED, cd._ANSWER]
    repair = next(p for p in paras if p.startswith("Your previous answer"))
    assert cd._REPAIR == repair.replace(
        "{json of choice, evidence_for, evidence_against, handling}", "{previous}"
    ).replace("{reason}", "{why}")


def test_user_texts():
    packet = {"situation": SITUATION, "capacity": None, "incumbent": "S2:buffered"}
    cands = {B: option(), C: option(pay=30.0, da=60.0, e=1.0), "S3:conserve": option(feasible=False)}
    shadow = history(S1=0.0, S2=-3.0)
    p1, p2, p3 = (cd.decide_user(packet, cands, shadow, 2.0, r) for r in (None, B, C))
    assert p2 == p1 + "\nRecommendation of the rules tool: S1:normal"
    assert p2.splitlines()[:-1] == p3.splitlines()[:-1] and p2.splitlines()[-1] != p3.splitlines()[-1]
    assert "value of that energy 95.0 EUR (95.0)" in p1 and "S3:conserve: not feasible" in p1
    assert "- S1:normal: N1 0.0, N2 0.0\n- S2:normal: N1 +75.0, N2 -3.0" in p1
    assert "Context, not cards\nShadow history" in p1
    assert "(S2 vs S1 over the 28 days settled at the review): +2.0 EUR/day" in p1
    assert "no review yet (history too short)" in cd.decide_user(packet, cands, NO_HISTORY, None, None)
    rep = cd.repair_user(p2, answer(C, ef=("N2",)), "because")
    assert rep.startswith(p2 + "\n\nYour previous answer {") and "was rejected: because." in rep
    texts = [cd.investigate_user(packet), p1, p2, p3, rep, cd.INVESTIGATE, cd.decide_system(None), cd.decide_system(C)]
    for t in texts:
        assert not re.search(r"\b20\d\d\b|\d{4}-\d\d-\d\d", t)  # no date
        assert "previous delivery day" not in t and "S2:buffered" not in t  # no previous option


def test_schemas():
    s = cd.inv_schema()
    assert s["required"] == ["concern", "candidates"] and s["properties"]["candidates"]["maxItems"] == 2
    d = cd.dec_schema([B, C])
    assert d["properties"]["choice"]["enum"] == [B, C]
    assert d["required"] == ["choice", "evidence_for", "evidence_against", "risk", "handling", "reason"]
    assert d["properties"]["handling"]["enum"] == ["none", "accepted", "buffered_soc", "conserve_cycles"]


# ---------------------------------------------------------------------- the frozen loop
class FakePlant:
    def __init__(self, s2_review=-1.0):
        self.ops, self.s2, self.day = [], s2_review, None

    def call(self, op, **kw):
        self.ops.append((op, kw))
        if op == "open_day":
            self.day = kw["day"]
            return SITUATION | {"day": self.day}
        if op == "candidates":
            # carry: N1 = -10 - 0 + 0 < 0; S1:buffered is better than S1:normal on N1
            table = {
                ("S1", "normal"): option(),
                ("S2", "normal"): option(da=90.0),
                ("S1", "buffered"): option(da=110.0),
                ("S2", "buffered"): option(da=120.0),
            }
            return {sid: dict(table.get((sid, kw["constraint"]), option())) for sid in kw["ids"]}
        if op == "shadow_history":
            h = history(S1=0.0, S2=self.s2)
            return h | {"settled_through": "2025-02-26"}
        return {}


class FakeModel:
    """P1 first answer passes; P2 names a buffered variant (rejected, repaired); P3 is rejected, never repaired.
    With bad_repair the repair is rejected too."""

    def __init__(self, bad_repair=False, broken=False):
        self.calls, self.requests, self.bad_repair, self.broken, self.n = [], [], bad_repair, broken, 0

    def _ask(self, system, user, schema, tag, prompt):
        self.requests.append((system, user, schema, tag, prompt))
        if self.broken:
            from copilot.classifiers import ModelError

            raise ModelError("down")
        self.calls.append({"tag": tag, "latency_s": 1.0, "recorded": False, "thoughts": "t", "content": "c"})
        if tag == "capacity_investigate":
            return {"concern": "none", "candidates": []}
        self.n += 1
        base = {"evidence_for": [], "evidence_against": [], "risk": "none", "handling": "none", "reason": "r"}
        if tag == "capacity_repair":
            if self.bad_repair:
                return base | {"choice": C}
            return base | {"choice": "S2:buffered", "evidence_for": ["N1"], "handling": "buffered_soc"}
        if "rules tool gives" not in system:
            return base | {"choice": B, "evidence_for": ["N1", "N2"]}
        return base | {"choice": C, "handling": "buffered_soc"}


def loop(tmp_path, model, sample=("2025-03-08",), days=("2025-03-01", "2025-03-08", "2025-03-09"), name="t"):
    trace = Trace(tmp_path / f"{name}.jsonl")
    trace("-", "-", "start", sample=list(sample), info_time="08:30", end="2026-06-30")
    plant = FakePlant()
    f = Frozen(plant, model, trace, set(sample), tmp_path / f"{name}_calls.jsonl")
    for d in days:
        f.day(d)
    assert verify_trace(trace.path)
    return plant, [json.loads(x) for x in trace.path.read_text().splitlines()]


def test_frozen_repair_path(tmp_path):
    model = FakeModel()
    plant, tr = loop(tmp_path, model)
    assert [r[3] for r in model.requests] == ["capacity_investigate"] + ["capacity_decide"] * 3 + ["capacity_repair"]
    row = states(tr)[0]
    assert row["rule"] == B and row["final"]["P1"]["source"] == "first"
    assert (row["final"]["P2"]["choice"], row["final"]["P2"]["source"]) == ("S2:buffered", "repaired")
    assert set(row["final"]) == {"P1", "P2"} and row["first"]["P3"]["rejected"]
    assert ("candidates", {"ids": ["S2"], "constraint": "buffered"}) in plant.ops
    assert "S2:buffered" not in row["first"]["P3"]["cards"]
    # the rule's choice is executed whatever the model said
    assert [kw for op, kw in plant.ops if op == "submit_reserve"] == [{"sid": "S1", "constraint": "normal"}] * 3
    assert check_integrity(tr, [row])["pass"], check_integrity(tr, [row])
    d = descriptive([row])
    assert d["departures"]["P2"] == {f"{B} -> S2:buffered": {"N1": 1}}
    assert d["states_where_a_card_allowed_a_departure"] == {}  # no base option has a card over S1:normal
    assert d["H_free"]["choices"] == {C: 1} and d["H_checked"]["choices"] == {"S2:buffered": 1}


def test_frozen_no_leak_of_repair_variants(tmp_path):
    class Variants(FakeModel):
        def _ask(self, system, user, schema, tag, prompt):
            a = super()._ask(system, user, schema, tag, prompt)
            if tag == "capacity_decide" and "rules tool gives" not in system:
                return a | {
                    "choice": B,
                    "evidence_for": [],
                    "handling": "buffered_soc",
                }  # P1 asks for S1:buffered, P2 for S2:buffered
            return a

    model = Variants()
    _, tr = loop(tmp_path, model)
    reqs = [(r["payload"]["cond"], r["payload"]["tag"], r["payload"]["user"]) for r in tr if r["kind"] == "request"]
    for cond, tag, user in reqs:
        if tag == "capacity_repair":
            other = "S2:buffered" if cond == "P1" else "S1:buffered"
            assert other not in user and ("S1:buffered" if cond == "P1" else "S2:buffered") in user
        else:
            assert "buffered:" not in user


def test_frozen_fallback_paths(tmp_path):
    _, tr = loop(tmp_path, FakeModel(bad_repair=True))
    row = states(tr)[0]
    assert (row["final"]["P2"]["choice"], row["final"]["P2"]["source"]) == (B, "fallback")

    class Unusable(FakeModel):
        def _ask(self, system, user, schema, tag, prompt):
            a = super()._ask(system, user, schema, tag, prompt)
            return {} if tag == "capacity_decide" else a

    model = Unusable()
    _, tr = loop(tmp_path, model, name="u")
    row = states(tr)[0]
    assert all(row["final"][c]["source"] == "fallback" for c in ("P1", "P2"))
    assert not any(r[3] == "capacity_repair" for r in model.requests)  # no repair after an error


def test_three_failures_stop_the_run(tmp_path):
    with pytest.raises(SystemExit, match="three consecutive model failures"):
        days = ("2025-03-08", "2025-03-09", "2025-03-15")
        loop(tmp_path, FakeModel(broken=True), sample=days, days=days)


def test_replay_check_ignores_latency_only(tmp_path):
    _, a = loop(tmp_path, FakeModel(), name="a")

    class Slower(FakeModel):
        def _ask(self, *args):
            out = super()._ask(*args)
            self.calls[-1] |= {"latency_s": 9.0, "recorded": True}
            return out

    _, b = loop(tmp_path, Slower(), name="b")
    assert check_replay(a, b)["pass"]
    _, c = loop(tmp_path, FakeModel(bad_repair=True), name="c")
    assert not check_replay(a, c)["pass"]


@pytest.mark.parametrize(
    ("error", "label"),
    [
        (urllib.error.URLError(ConnectionRefusedError()), "no reply: connection failed"),
        (ConnectionResetError(), "no reply: connection failed"),
        (http.client.RemoteDisconnected("gone"), "no reply: connection failed"),
        (http.client.IncompleteRead(b""), "no reply: connection failed"),
        (TimeoutError(), "no reply before the deadline"),
        (urllib.error.URLError(TimeoutError()), "no reply before the deadline"),
    ],
)
def test_failed_calls_are_labelled_and_replay(tmp_path, error, label):
    from copilot.agent.qwen import QwenBrain

    def fail(*args):
        raise error

    def ask(mode, name):
        model = QwenBrain(tmp_path / "recording.jsonl", mode)
        model.client._check_digest = lambda: None
        model.client._post = fail
        watch_failures(model)
        trace = Trace(tmp_path / f"{name}.jsonl")
        f = Frozen(FakePlant(), model, trace, set())
        out = f._call("2025-03-08", "P1", "s", "u", cd.dec_schema([B]), "capacity_decide", cd.PROMPT_VERSION, dict)
        assert out == (None, "error: no reply from the model") and f.failures == 1
        return [json.loads(x) for x in trace.path.read_text().splitlines()]

    record, replay = ask("record", "a"), ask("replay", "b")
    assert [r["payload"]["error"] for r in record if r["kind"] == "model_call"] == [label]
    assert check_replay(record, replay)["pass"]
    lat = latency([{"calls": [r["payload"] for r in record if r["kind"] == "model_call"]}])
    assert lat["failed_by_connection"] + lat["failed_by_timeout"] == lat["failed"] == 1
    assert lat["failed_by_timeout"] == (label == "no reply before the deadline")


def test_check_books_fails_on_a_null(tmp_path):
    import polars as pl

    rows = {"day": [1, 2], "strategy": ["S1", "S2"]} | {c: [1.0, 2.0] for c in BOOK_COLUMNS}
    pl.DataFrame(rows).write_parquet(tmp_path / "rules.parquet")
    pl.DataFrame(rows).write_parquet(tmp_path / "frozen_plan_daily.parquet")
    assert check_books(tmp_path, tmp_path / "rules.parquet")["pass"]
    for column, values in (("da_eur", [1.0, None]), ("fcr_eur", [None, None]), ("strategy", ["S1", None])):
        pl.DataFrame(rows | {column: values}).write_parquet(tmp_path / "frozen_plan_daily.parquet")
        res = check_books(tmp_path, tmp_path / "rules.parquet")
        assert not res["pass"] and res["null_values"], column
