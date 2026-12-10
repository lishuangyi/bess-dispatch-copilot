"""Escalations nobody answers (escalation_fallback/1): follow-up at 11:30, conservative fallback at 11:40, answers."""

import datetime as dt

import numpy as np
from synthetic import sources

from copilot import classifiers as cl
from copilot.nodes import form_intake as fi
from copilot.replay import replay_day
from copilot.scenario import Scenario
from copilot.schemas import Node
from copilot.settings import SiteSettings

D = dt.date(2026, 3, 10)
S = SiteSettings.load()
SHA = "0" * 64
T1 = "11W-SYN-ALT-T1-Z"  # the other transformer at the substation: not the site's
WINDOW = slice(64, 80)  # 16:00-20:00 local in 15-minute slots

APPROVE_1 = {"at": "D-1 11:00", "draft": 1, "action": "approve", "role": "trader"}
APPROVE_PENDING = {"at": "D-1 11:50", "draft": "pending", "action": "approve", "role": "trader"}


def notice(at="D-1 11:10", key="msg-1", **kw):
    d = {
        "kind": "outage_notice",
        "at": at,
        "key": key,
        "unit_name": "BESS Altdorf",  # named in text only: the rules escalate it
        "available_mw": 0.3,
        "from": "D 16:00",
        "until": "D 20:00",
    }
    return {k: v for k, v in (d | kw).items() if v is not None}


NOTE_FORM = {
    "kind": "policy_form",
    "at": "D-1 10:40",
    "from": "D 16:00",
    "until": "D 18:00",
    "metric": "available_power",
    "quantity": 0.3,
    "role": "asset_manager",
    "note": "until 20:00",
}


def answer(at="D-1 11:20", ans="adopt", role="operator", record="pending"):
    return {"at": at, "answer": ans, "role": role, "record": record}


def run(events=(), approvals=(APPROVE_1,), answers=(), settings=S, reviews=(), reader=None):
    sc = Scenario.model_validate(
        {
            "name": "t",
            "events": list(events),
            "approvals": list(approvals),
            "escalation_answers": list(answers),
            "form_reviews": list(reviews),
        }
    )
    return replay_day(
        D,
        settings,
        sources(),
        sc.build_events(D, settings.release, settings.site_id),
        SHA,
        classifier=cl.RulesClassifier(settings.notices.site),
        note_reader=reader or cl.RulesNoteReader(),
        until="gate",
    )


def chain(res, node):
    return [(r.choice, r.reason_codes) for r in res.records if r.node == node]


def gate(res):
    return next(r for r in res.records if r.choice in ("FREEZE", "NO_BID"))


def open_rows(res):
    return next((e.value for e in gate(res).evidence if e.path == "escalations.open"), [])


def peak(res, rec):
    plan = res.plans[rec.plan_hash]
    return max(max(s.p_ch_mw, s.p_dis_mw) for s in plan.slots[WINDOW])


def test_an_unanswered_named_notice_is_followed_up_then_applied_and_the_new_draft_needs_approval():
    res = run([notice()], approvals=(APPROVE_1, APPROVE_PENDING))
    assert chain(res, Node.NOTICE_TRIAGE) == [
        ("ESCALATE", ("SITE_NAME_MENTIONED",)),
        ("ESCALATE", ("UNANSWERED_ESCALATION",)),
        ("ADOPT", ("UNANSWERED_ESCALATION",)),
    ]
    tri = [r for r in res.records if r.node == Node.NOTICE_TRIAGE]
    assert [r.prior_record_id for r in tri] == [None, tri[0].record_id, tri[1].record_id]
    assert tri[0].escalation.owner.value == "operator" and tri[1].escalation.owner.value == "asset_manager"
    assert tri[1].as_of.astimezone(dt.UTC).strftime("%H:%M") == "10:30"  # 11:30 local (CET)
    assert tri[2].as_of.astimezone(dt.UTC).strftime("%H:%M") == "10:40"
    assert any(r.node == Node.PRE_GATE_EXCEPTION and r.choice == "REPLAN" for r in res.records)
    g = gate(res)
    assert g.choice == "FREEZE" and peak(res, g) <= 0.3 + 1e-9
    assert open_rows(res) == [
        {"record_id": tri[0].record_id, "kind": "notice", "item": tri[0].evidence[1].value, "fallback": "applied"}
    ]


def test_without_an_approval_after_the_fallback_the_day_is_not_bid_rather_than_over_the_limit():
    res = run([notice()])
    g = gate(res)
    assert g.choice == "NO_BID" and g.reason_codes == ("DRAFT_NOT_APPROVED",)
    assert any(r.choice == "REMIND" for r in res.records)  # the 11:45 reminder names the re-planned draft


def test_another_assets_eic_never_becomes_the_sites_limit():
    res = run([notice(asset_eic=T1, unit_name="Altdorf T1")])
    assert chain(res, Node.NOTICE_TRIAGE)[-1] == ("ESCALATE", ("NOT_AUTHORISED",))
    assert not any(r.node == Node.PRE_GATE_EXCEPTION for r in res.records)
    assert gate(res).choice == "FREEZE" and gate(res).plan_hash == res.records[1].plan_hash
    assert open_rows(res)[0]["fallback"] == "not_authorised"


def test_a_notice_without_power_or_period_has_no_conservative_value():
    res = run([notice(available_mw=None)])
    assert chain(res, Node.NOTICE_TRIAGE)[-1] == ("ESCALATE", ("NO_CONSERVATIVE_VALUE",))
    assert open_rows(res)[0]["fallback"] == "no_value"


def test_an_answer_before_the_fallback_closes_the_escalation():
    res = run([notice()], answers=[answer(ans="ignore")])
    assert chain(res, Node.NOTICE_TRIAGE) == [
        ("ESCALATE", ("SITE_NAME_MENTIONED",)),
        ("IGNORE", ("ANSWERED_BY_HUMAN",)),
    ]
    assert gate(res).choice == "FREEZE" and not open_rows(res)
    res = run([notice()], approvals=(APPROVE_1, APPROVE_PENDING), answers=[answer(ans="adopt")])
    assert chain(res, Node.NOTICE_TRIAGE)[-1] == ("ADOPT", ("ANSWERED_BY_HUMAN",))
    g = gate(res)
    assert g.choice == "FREEZE" and peak(res, g) <= 0.3 + 1e-9 and not open_rows(res)


def test_an_ignore_after_the_fallback_withdraws_the_applied_limit():
    res = run([notice()], answers=[answer(at="D-1 11:42", ans="ignore", role="asset_manager")])
    assert [c for c, _ in chain(res, Node.NOTICE_TRIAGE)] == ["ESCALATE", "ESCALATE", "ADOPT", "IGNORE"]
    assert [t["action"] for t in res.trace if t["action"] in ("adopted", "withdrawn")] == ["adopted", "withdrawn"]
    assert not open_rows(res)


def test_a_role_that_may_not_set_limits_cannot_answer():
    res = run([notice()], answers=[answer(ans="ignore", role="trader")])
    assert chain(res, Node.NOTICE_TRIAGE)[1] == ("REFUSED", ("ROLE_NOT_ALLOWED",))
    assert chain(res, Node.NOTICE_TRIAGE)[-1] == ("ADOPT", ("UNANSWERED_ESCALATION",))


def test_an_escalation_raised_after_the_fallback_time_falls_back_at_once():
    res = run([notice(at="D-1 11:45")], approvals=(APPROVE_1, {**APPROVE_PENDING, "at": "D-1 11:55"}))
    tri = [r for r in res.records if r.node == Node.NOTICE_TRIAGE]
    assert [(r.choice, r.reason_codes) for r in tri] == [
        ("ESCALATE", ("SITE_NAME_MENTIONED",)),
        ("ADOPT", ("UNANSWERED_ESCALATION",)),
    ]
    assert tri[0].as_of == tri[1].as_of and "no time left" in tri[1].explanation[0].text
    assert gate(res).choice == "FREEZE" and peak(res, gate(res)) <= 0.3 + 1e-9


def test_a_held_form_applies_as_submitted_without_its_note():
    res = run([NOTE_FORM], approvals=(APPROVE_1, APPROVE_PENDING))
    assert chain(res, Node.FORM_INTAKE) == [
        ("ESCALATE", ("NOTE_NEEDS_REVIEW",)),
        ("ESCALATE", ("UNANSWERED_ESCALATION",)),
        ("APPLY_AS_SUBMITTED", ("UNANSWERED_ESCALATION",)),
    ]
    fi = [r for r in res.records if r.node == Node.FORM_INTAKE]
    assert fi[1].escalation.owner.value == "operator"  # the form owner is the asset manager
    g = gate(res)
    plan = res.plans[g.plan_hash]
    p = np.array([max(s.p_ch_mw, s.p_dis_mw) for s in plan.slots])
    assert g.choice == "FREEZE" and p[64:72].max() <= 0.3 + 1e-9  # the submitted 16:00-18:00
    assert any(t["action"] == "applied_as_submitted" for t in res.trace)


def test_a_form_from_a_role_that_may_not_set_limits_is_not_applied():
    res = run([NOTE_FORM | {"role": "trader"}])
    assert chain(res, Node.FORM_INTAKE)[-1] == ("ESCALATE", ("NOT_AUTHORISED",))
    assert gate(res).plan_hash == res.records[1].plan_hash


class Propose:
    """A note reader that proposes the note's period end (as a model reader would)."""

    method = "fixed"

    def read(self, form, day):
        return fi.NoteAnswer("propose", "none", "fixed", changes={"effective_until": "20:00"}, model="fixed@0")


def test_a_confirmed_proposal_closes_the_escalation_before_any_follow_up():
    review = {"at": "D-1 10:55", "role": "asset_manager", "action": "confirm"}
    res = run(
        [NOTE_FORM], approvals=(APPROVE_1, {**APPROVE_PENDING, "at": "D-1 11:20"}), reviews=[review], reader=Propose()
    )
    assert chain(res, Node.FORM_INTAKE) == [("PROPOSE", ("NOTE_READ",)), ("CONFIRMED", ("CONFIRMED_BY_HUMAN",))]
    assert gate(res).choice == "FREEZE" and not open_rows(res)


def test_an_unconfirmed_proposal_falls_back_to_the_form_as_submitted_and_can_still_be_confirmed():
    res = run([NOTE_FORM], reader=Propose())
    assert [c for c, _ in chain(res, Node.FORM_INTAKE)] == ["PROPOSE", "ESCALATE", "APPLY_AS_SUBMITTED"]
    review = {"at": "D-1 11:45", "role": "asset_manager", "action": "confirm"}
    res = run(
        [NOTE_FORM], approvals=(APPROVE_1, {**APPROVE_PENDING, "at": "D-1 11:55"}), reviews=[review], reader=Propose()
    )
    assert [c for c, _ in chain(res, Node.FORM_INTAKE)][-1] == "CONFIRMED"
    g = gate(res)
    plan = res.plans[g.plan_hash]
    assert g.choice == "FREEZE" and max(max(s.p_ch_mw, s.p_dis_mw) for s in plan.slots[WINDOW]) <= 0.3 + 1e-9
    assert not open_rows(res)


def test_switched_off_nothing_follows_an_escalation():
    off = S.model_copy(update={"escalations": S.escalations.model_copy(update={"enabled": False})})
    res = run([notice()], settings=off)
    assert chain(res, Node.NOTICE_TRIAGE) == [("ESCALATE", ("SITE_NAME_MENTIONED",))]
    assert gate(res).choice == "FREEZE" and peak(res, gate(res)) > 0.3  # the known failure the fallback addresses
    assert not open_rows(res)
