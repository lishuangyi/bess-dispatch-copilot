"""Phase 3C: the format of the cases, the caps, the measure of withheld capacity and the selection."""

import copy

import pytest
from pydantic import ValidationError

from copilot.agent import clarify_cases as cc

M1 = {
    "ref": "m1",
    "message_id": "X-1",
    "publisher": "Netz",
    "at": "D-1 07:00",
    "available_mw": 0.0,
    "from": "D 08:00",
    "until": "D 14:00",
    "unit_name": "Trafo",
    "remarks": "Ölwechsel an einem Trafo.",
}
BASE = {
    "id": "O1P-A01",
    "lang": "de",
    "scenario": "T2 is off from 08:00 to 10:00.",
    "messages": [M1],
    "reply": {"at": "D-1 08:40", "text": "Es ist der Zweier. Ende weiß ich noch nicht, spätestens 14 Uhr."},
    "truth": [{"mw": 0.0, "from": "D 08:00", "until": "D 10:00"}],
    "before": {"settled": False, "limits": [{"mw": 0.0, "from": "D 08:00", "until": "D 14:00"}]},
    "after": {"settled": False, "limits": [{"mw": 0.0, "from": "D 08:00", "until": "D 12:00"}]},
    "why": "-",
}


def case(**kw):
    return cc.Case.model_validate(copy.deepcopy(BASE) | kw)


def lim(mw, a, b):
    return {"mw": mw, "from": a, "until": b}


def test_profile_covers_every_touched_quarter_hour():
    p = cc.profile([cc.Limit.model_validate(lim(0.4, "D 08:05", "D 08:20")).interval()])
    assert [i for i, x in enumerate(p) if x < 1] == [32, 33]
    p = cc.profile([cc.Limit.model_validate(lim(0.4, "D-1 20:00", "D 00:15")).interval()])
    assert [i for i, x in enumerate(p) if x < 1] == [0]
    both = [lim(0.8, "D 00:00", "D+1 00:00"), lim(0.3, "D 23:00", "D+2 00:00")]
    p = cc.profile([cc.Limit.model_validate(x).interval() for x in both])
    assert p[0] == 0.8 and p[-1] == 0.3 and len(p) == cc.SLOTS


def test_withheld_counts_blocks_by_their_lowest_slot():
    c = case()
    # T limits 08-10: the block 08-12 is worth nothing already; V0 also takes the block 12-16
    assert cc.withheld(c.before.caps, c.true_caps) == 4.0
    assert cc.withheld(c.after.caps, c.true_caps) == 0.0
    assert cc.withheld(c.true_caps, c.before.caps) == 0.0  # too much offered is not negative withholding
    assert cc.above(c.true_caps, c.before.caps) == 16


@pytest.mark.parametrize(
    "change",
    [
        {"before": {"settled": False, "limits": []}},  # before allows more than after
        {"truth": [lim(0.0, "D 08:00", "D 16:00")]},  # stricter than what may be relied on
        {"before": {"settled": True, "limits": BASE["before"]["limits"]}},
        {"after": {"settled": True, "limits": BASE["after"]["limits"]}},  # P leaves something open
        {"id": "O1N-A01"},  # no reply allowed
        {"id": "O1U-A01"},  # a reply that settles nothing cannot release
        {"id": "O9C-A01"},
        {"reply": {"at": "D-1 08:55", "text": "zu spät"}},
        {"reply": None},
    ],
)
def test_inconsistent_cases_are_rejected(change):
    with pytest.raises(ValidationError):
        case(**change)


def test_plan_covers_the_quota_and_a_reserve():
    p = cc.plan()
    assert sum(cc.CELLS.values()) == 240 and len(cc.CELLS) == 37
    for cell, n in cc.CELLS.items():
        assert sum(p[a].get(cell, 0) for a in cc.AUTHORS) >= max(n + 1, 1.2 * n)
    assert {sum(v.values()) for v in p.values()} == {76}


def test_annotators_see_neither_labels_nor_ids():
    c = case()
    v = str(cc.visible(c, "001", True))
    assert "O1P" not in v and "scenario" not in v and "truth" not in v and "Zweier" in v
    assert "Zweier" not in str(cc.visible(c, "001", False))


def ans(lims, settled=False):
    return cc.answer({"settled": settled, "limits": lims})


WIDE = [lim(0.0, "2026-03-10 08:00", "2026-03-10 14:00")]
PART = [lim(0.0, "2026-03-10 08:00", "2026-03-10 12:00")]


def test_selection_needs_one_exact_answer_for_each_state():
    cs = [case(), case(id="O1P-B01"), case(id="O1P-A02")]
    nid = cc.neutral(cs)
    good = {"before": dict.fromkeys(nid.values(), ans(WIDE)), "after": dict.fromkeys(nid.values(), ans(PART))}
    wrong = {k: dict.fromkeys(nid.values(), ans([], True)) for k in ("before", "after")}
    s = cc.select(cs, good, wrong, nid)
    assert set(s["chosen"]) == {"O1P-A01", "O1P-B01", "O1P-A02"} and s["chosen"][-1] == "O1P-A02"  # number first
    bad = copy.deepcopy(good)
    bad["after"][nid["O1P-B01"]] = ans(WIDE)
    s = cc.select(cs, bad, wrong, nid)
    assert set(s["chosen"]) == {"O1P-A01", "O1P-A02"}
    assert {r["id"]: r["use"] for r in s["rows"]}["O1P-B01"] == "excluded"


def test_a_registered_gap_is_no_vote_and_no_disagreement():
    cs = [case()]
    nid = cc.neutral(cs)
    n = nid[cs[0].id]
    right = {k: {n: (x.settled, x.caps)} for k, x in (("before", cs[0].before), ("after", cs[0].after))}
    wrong = {k: {n: (not v[n][0], v[n][1])} for k, v in right.items()}
    gap = right | {"after": {n: None}}
    row = cc.select(cs, right, gap, nid)["rows"][0]
    assert (row["use"], row["after_votes"], row["after_agree"], row["after_b"]) == ("in", 1, None, None)
    assert cc.select(cs, wrong, gap, nid)["rows"][0]["use"] == "excluded"  # nobody confirms the reply
    assert cc.answers([], {"001"}, "b", frozenset({"001"})) == {"001": None}
    ok = {"id": "001", "settled": True, "limits": []}
    for rows, want, absent in (([], {"001"}, {"002"}), ([ok], {"001"}, {"001"}), ([], {"001", "002"}, {"001"})):
        with pytest.raises(SystemExit):
            cc.answers(rows, want, "b", frozenset(absent))


def test_unreadable_missing_or_double_answers_stop_the_selection():
    ok = {"id": "001", "settled": False, "limits": WIDE}
    assert cc.answers([ok], {"001"}, "a") == {"001": ans(WIDE)}
    for rows in ([], [ok, ok], [ok | {"settled": "false"}], [ok | {"limits": [{"mw": 0}]}], [ok, ok | {"id": "009"}]):
        with pytest.raises(SystemExit):
            cc.answers(rows, {"001"}, "a")


def test_numbers_of_a_first_batch_never_change():
    first = [case(), case(id="O1P-B01")]
    nid = cc.neutral(first)
    more = cc.neutral([*first, case(id="O1P-A02")], nid)
    assert {k: more[k] for k in nid} == nid and more["O1P-A02"] == "003"


def test_every_author_comes_first_in_some_cells():
    firsts = {min((case(id=f"{k}-{a}01") for a in cc.AUTHORS), key=cc.order).author for k in ("O1P", "O2P", "O3P")}
    assert len(firsts) == 3  # neighbouring rows of the table start with another author


def test_swaps_repair_the_balance(monkeypatch):
    monkeypatch.setattr(cc, "MIN_INSTRUCTIONS", 1)
    monkeypatch.setattr(cc, "MIN_RELEASE", 0)
    monkeypatch.setattr(cc, "MIN_CONFIRM", 0)
    plain, told = case(), case(id="O1P-A02", reply=BASE["reply"] | {"instruction": True})
    chosen, reserve, swaps = cc.rebalance([plain], [told])
    assert (chosen, reserve, swaps) == ([told], [plain], [("O1P-A01", "O1P-A02")])


def test_controls_are_told_apart_by_the_resulting_limits():
    none = {"settled": True, "limits": []}
    full = {"settled": True, "limits": BASE["truth"]}
    assert case(id="K2-A01", truth=[], before=none, after=none)
    assert case(id="K1-A01", before=full, after=full)
    for bad in ({"id": "K1-A01", "truth": [], "before": none, "after": none}, {"id": "K2-A01", "before": full}):
        with pytest.raises(ValidationError):
            case(**{"after": bad["before"]} | bad)
    with pytest.raises(ValidationError):
        case(id="O5P-A01")  # one message only


def test_volumes_and_balance():
    v = cc.volumes([case()])
    assert v == {"W0": 4.0, "W1": 0.0, "D": 4.0}
    assert cc.balance([case()])["authors"] == {"A": 1}


def test_local_times_and_relative_times_are_the_same():
    assert cc.moment("D 08:15") == cc.moment("2026-03-10 08:15")
    assert cc.moment("D+1 00:00") == cc.moment("2026-03-10 24:00") == cc.moment("2026-03-11 00:00")
    a = {"settled": True, "limits": [lim(1.0, "2026-03-10 00:00", "2026-03-11 00:00")]}
    assert cc.answer(a) == (True, cc.profile([]))  # full power is no limit


def test_development_plan_and_the_part_held_back():
    p = cc.dev_plan()
    assert sum(p.values()) == 72 and set(p) == set(cc.CELLS)
    ids = [f"{k}-E{i + 1:02d}" for k, n in p.items() for i in range(n)]
    back = cc.held_back([type("C", (), {"id": i}) for i in ids])
    assert len(back) == 24 and "O1C-E03" in back and "O1C-E01" not in back
