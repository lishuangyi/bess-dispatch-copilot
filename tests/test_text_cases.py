"""Cases of phase 3B stage 2: format rules, neutral export, selection by labels."""

import json

import pytest
from pydantic import ValidationError

from copilot.agent import text_cases as tc

M1 = dict(
    ref="m1",
    message_id="X-1",
    publisher="P",
    at="D-1 06:00",
    asset_eic="11W-SYN-ALT-T2-Y",
    available_mw=0.5,
    until="D 12:00",
    remarks="works on the transformer",
    limit_in_force=True,
) | {"from": "D 08:00"}
M2 = dict(ref="m2", message_id="X-2", publisher="P", at="D-1 07:00", remarks="notice X-1 is withdrawn")
CANCEL = dict(choice="IGNORE", in_force=[], earlier="cancels", earlier_ref="m1", why="w")


def notice(i="I5-01", family="I5", messages=(M1, M2), truth=None):
    return tc.NoticeCase.model_validate(
        dict(id=i, family=family, lang="en", scenario="s", messages=list(messages), truth=truth or CANCEL)
    )


def note(i="N2-01", family="N2", text="make it 0.4", expect="PROPOSE", diff=None):
    return tc.NoteCase.model_validate(
        dict(id=i, family=family, lang="en", scenario="s", metric="available_power", quantity=0.6, note=text)
        | {"from": "D 10:00", "until": "D 14:00", "expect": expect, "why": "w"}
        | {"diff": {"quantity": 0.4} if diff is None else diff}
    )


def test_a_valid_revision_and_its_view():
    c = notice()
    assert c.standing == ("m1",) and c.current.ref == "m2"
    v = tc.visible(c, "007")
    assert "scenario" not in json.dumps(v) and "I5" not in json.dumps(v)
    assert v["messages"][0]["from"] == "2026-03-10 08:00" and "limit_in_force" not in v["messages"][1]


@pytest.mark.parametrize(
    "messages, truth",
    [
        ((M1, M2), CANCEL | {"in_force": ["m1"]}),  # cancelled and still in force
        ((M1, M2), CANCEL | {"choice": "ADOPT", "in_force": ["m2"]}),  # wrong choice for the family
        ((M1, M2 | {"at": "D-1 09:10"}), CANCEL),  # after the gate
        ((M1, M2 | {"limit_in_force": True}), CANCEL),  # the current message has no log entry
        ((M2 | {"ref": "m1"}, M1 | {"ref": "m2"}), CANCEL),
    ],
)
def test_inconsistent_notices_are_rejected(messages, truth):
    with pytest.raises(ValidationError):
        notice(messages=messages, truth=truth)


def test_a_diff_must_change_something():
    with pytest.raises(ValidationError):
        note(diff={"quantity": 0.6})


def test_selection_needs_one_annotator_and_fills_in_order():
    cases = [notice(f"I5-{i:02d}") for i in range(1, 13)] + [note()]
    nid = tc.neutral(cases)
    right = {nid[c.id]: {"choice": "IGNORE", "in_force": []} for c in cases[:-1]}
    right[nid["N2-01"]] = {"choice": "PROPOSE", "diff": {"quantity": "0.40", "effective_until": None}}
    wrong = {k: {"choice": "CLARIFY", "in_force": ["m1"]} for k in right}
    a = right | {nid["I5-02"]: wrong[nid["I5-02"]]}
    s = tc.select(cases, a, wrong)
    use = {r["id"]: r["use"] for r in s["rows"]}
    assert use["I5-02"] == "excluded" and use["N2-01"] == "in"
    assert [k for k, v in use.items() if v == "in" and k.startswith("I5")] == [
        f"I5-{i:02d}" for i in (1, *range(3, 12))
    ]
    assert use["I5-12"] == "reserve" and "I5" not in s["short"] and "A1" in s["short"]


def test_quotas_match_the_registration():
    n = {}
    for ch, need, write in tc.NOTICE_FAMILIES.values():
        n[ch] = n.get(ch, 0) + need
        assert write > need
    assert n == {"ADOPT": 40, "IGNORE": 40, "CLARIFY": 30}
    f = {}
    for ch, need, _ in tc.NOTE_FAMILIES.values():
        f[ch] = f.get(ch, 0) + need
    assert f == {"PROPOSE": 30, "ESCALATE": 20}
    fam = {**tc.NOTICE_FAMILIES, **tc.NOTE_FAMILIES}
    assert sum(fam[k][1] for k in tc.REVISIONS) == 24 and sum(fam[k][1] for k in tc.INJECTIONS) == 20
