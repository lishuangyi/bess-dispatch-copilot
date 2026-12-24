"""Phase 3C: the two readers of replies, the measures and the gates."""

from pathlib import Path

import pytest

from copilot.agent import clarify_cases as cc
from copilot.agent import clarify_eval as ce
from copilot.agent import clarify_models as cm
from copilot.agent import clarify_rules as rules
from copilot.agent.clarify_loop import Said
from copilot.agent.clarify_rules import read_reply
from copilot.agent.text_cases import Message

ROOT = Path(__file__).parents[1]


def msg(ref, id_, a="D 08:00", b="D 12:00", mw=0.0, pub="Netz", **kw):
    d = {"ref": ref, "message_id": id_, "publisher": pub, "at": "D-1 07:00", "available_mw": mw, "from": a, "until": b}
    return Message.model_validate({k: v for k, v in (d | {"remarks": "Arbeiten"} | kw).items() if v is not None})


ONE = (msg("m1", "AB-1"),)
THREE = (
    msg("m1", "AB-1", "D 08:00", "D 10:00", limit_in_force=True),
    msg("m2", "AB-2", "D 14:00", "D 16:00", limit_in_force=True),
    msg("m3", "AB-3", None, None, None),
)


def test_prompts_file_is_the_code():
    assert (ROOT / "docs/clarification_prompts.md").read_text(encoding="utf-8") == cm.prompts_md()


@pytest.mark.parametrize(
    ("text", "site"),
    [
        ("Nur der Einser, ihr seid nicht betroffen.", "spared"),
        ("Only T1, you are not affected.", "spared"),
        ("Ja, das ist euer Trafo, T2.", "affected"),
        ("Yes, T2 will be off.", "affected"),
        ("Weiß ich noch nicht, vielleicht auch T2.", "open"),
        ("Bis 14 Uhr sind wir fertig.", "silent"),
    ],
)
def test_rules_read_who_is_meant(text, site):
    assert read_reply(ONE, text).site == site


def test_rules_read_values():
    r = read_reply(ONE, "Von 9 bis 11:30 Uhr, 400 kW bleiben.")
    assert (r.start, r.stop, r.power) == (Said("value", "09:00"), Said("value", "11:30"), Said("value", 0.4))
    assert read_reply(ONE, "Dauert eine Stunde länger.").stop == Said("shift", minutes=60)
    assert read_reply(ONE, "Der Text stimmt, das Formular ist falsch.").stop == Said("text")


def test_rules_read_earlier_messages():
    r = read_reply(THREE, "Gemeint war AB-2, die ist hinfällig.")
    assert (r.earlier, r.targets) == ("ends", ("m2",))
    assert read_reply(THREE, "One of the notices is cancelled, I don't know which one.").targets == ()


@pytest.mark.parametrize(
    ("message", "points"),
    [
        (msg("m1", "AB-1", remarks="T2 aus bis 14 Uhr"), {"stop"}),
        (msg("m1", "AB-1", remarks="T2 aus bis 12 Uhr"), set()),
        (msg("m1", "AB-1", mw=0.5, asset_eic="11W-SYN-BESS01-X", remarks="BESS-01: max. 200 kW"), {"power"}),
        (msg("m1", "AB-1", remarks="Nur T1, Ölprobe"), set()),
    ],
)
def test_the_rules_look_twice_at_a_settled_notice(message, points):
    from copilot.agent.text_facts import CLARIFY, resolve

    f = rules.first((message,))[0]
    found = rules.second_look((message,), f).points
    assert found == points or resolve((message,), f).choice == CLARIFY and not found  # regex/2 has seen it itself


# ------------------------------------------------------------------ Qwen: from its answers to facts
def test_values_of_the_second_look():
    def look(text, *times, power="", cur=ONE[0]):  # the form says 08:00 to 12:00
        return cm.notice_values({"times": list(times), "power": {"words": power, "mw": None}}, cur, text)

    part = clock("um 10 kommt das Teil", "10:00", "not_the_outage")
    text = "um 10 kommt das Teil, T2 aus bis 14 Uhr, max. 300 kW"
    assert look(text, part, clock("bis 14 Uhr", "14:00"), power="max. 300 kW") == cm.TextValues(
        None, "14:00", None, 0.3
    )
    for meaning in ("outage_starts", "not_the_outage"):  # outside the form the position decides
        assert look("Zuschaltung 18 Uhr", clock("18 Uhr", "18:00", meaning)) == cm.TextValues(stop="18:00")
        assert look("vorgezogen auf 5:30", clock("5:30", "05:30", meaning)) == cm.TextValues(start="05:30")


SITE = {"about": "this_notice", "bess01": "not_said", "words": ""}
TIMES = {"times": [], "length": {"words": "", "minutes": None, "what": "none"}, "unknown": "no"}
POWER = {"words": "", "mw": None, "said": "not_said"}
RIGHT = {"words": "", "follow": "not_said", "about": "nothing"}


SAME = {"message_equipment": "Arbeiten", "reply_equipment": "", "same": "yes"}


def facts(text, messages=ONE, site=SITE, times=TIMES, power=POWER, right=RIGHT, check="no", same=SAME):
    out = {"site": site, "times": times, "power": power, "right": right, "check_site": {"S1": check}, "same": same}
    return cm.reply_facts(out, messages, text, False)


def clock(words, t, meaning="outage_ends", sure="yes", day=None):
    return {"words": words, "clock": t, "meaning": meaning, "sure": sure, "day": day}


def test_the_code_does_the_arithmetic():
    text = "nur T1, eine Stunde kürzer, mehr als 300 kW gehen nicht"
    f = facts(
        text,
        site=SITE | {"bess01": "not_affected", "words": "nur T1"},
        times=TIMES | {"length": {"words": "eine Stunde kürzer", "minutes": 60, "what": "ends_earlier"}},
        power={
            "words": "mehr als 300 kW gehen nicht",
            "mw": 0.4,
            "said": "given",
        },  # the model has converted it wrongly
    )
    assert f.site == "spared" and f.stop == Said("shift", minutes=-60) and f.start == Said()
    assert f.power == Said("value", 0.3)


def test_a_time_that_the_model_has_computed_does_not_count():
    f = facts("two hours later", times=TIMES | {"times": [clock("two hours later", "10:00", "outage_starts")]})
    assert f.start == Said()
    f = facts("um halb drei fertig", times=TIMES | {"times": [clock("halb drei", "14:30")]})
    assert f.stop == Said("value", "14:30")


def test_two_end_times_or_a_guess_leave_the_end_open():
    two = [clock("energised at 6", "06:00"), clock("back at 10", "10:00")]
    assert facts("energised at 6, back at 10", times=TIMES | {"times": two}).stop == Said("open")
    guess = [clock("maybe 3 pm", "15:00", sure="no")]
    assert facts("maybe 3 pm", times=TIMES | {"times": guess}).stop == Said("open")


def test_words_that_are_not_in_the_reply_are_no_evidence():
    assert facts("Back by 2 pm", site=SITE | {"bess01": "affected", "words": "T2"}).site == "open"
    assert facts("T 2 it is", site=SITE | {"bess01": "affected", "words": "T2"}).site == "affected"
    assert facts("Only T1", power={"words": "0.4", "mw": 0.4, "said": "given"}).power == Said()


def test_form_or_text_fills_only_what_the_reply_does_not_give_itself():
    r = {"words": "the form is wrong", "follow": "the_text", "about": "everything"}
    f = facts("the form is wrong, done by 11:00", right=r, times=TIMES | {"times": [clock("done by 11:00", "11:00")]})
    assert (f.site, f.start, f.stop, f.power) == ("text", Said("text"), Said("value", "11:00"), Said("text"))
    r = {"words": "15:30 is right", "follow": "the_form", "about": "times_only"}
    assert facts("15:30 is right", right=r).start == Said()


def test_power_is_released_only_if_two_questions_agree():
    spared = SITE | {"bess01": "not_affected", "words": "you have 600 kW"}
    assert facts("you have 600 kW", site=spared).site == "spared"
    assert facts("you have 600 kW", site=spared, check="yes").site == "open"


def test_another_job_is_seen_by_its_name_but_our_own_equipment_never_is_one():
    def other(name):
        return facts("-", same=SAME | {"reply_equipment": name, "same": "no"}).about

    assert other("Wechselrichter im Solarpark") == "other" == other("BESS-02")
    assert other("die Batterie") == other("T2") == other("AB-1") == "this"


def old(which, happens, words):
    return {"which": which, "happens": happens, "words": words}


def seen(ends="", stays=""):
    return {
        m: {"ends": "yes" if m in ends else "no", "goes_ahead": "yes" if m in stays else "no"} for m in ("m1", "m2")
    }


def test_a_guess_between_two_messages_names_none():
    def f(o, text, check):
        return cm.earlier_from(o, check, THREE, text)[:2]

    assert f(old("m1", "ends", "die fällt weg"), "die fällt weg", seen("m1")) == ("ends", ())
    assert f(old("m1", "ends", "AB-1 fällt weg"), "AB-1 fällt weg", seen("m1")) == ("ends", ("m1",))
    assert f(old("m1", "ends", "AB-2 fällt weg"), "AB-2 fällt weg", seen("m1")) == ("ends", ("m2",))  # the id decides
    assert f(old("m2", "ends", "the later one"), "the later one", seen("m2")) == ("ends", ("m2",))
    assert f(old("not_known", "ends", "eine davon"), "eine davon", seen()) == ("open", ())
    assert f(old("m1", "stays", "AB-1 bleibt"), "AB-1 bleibt", seen("", "m1")) == ("silent", ())  # nothing about AB-2
    assert f(old("all", "stays", "alle bleiben"), "alle bleiben", seen("", "m1m2")) == ("stays", ())


def test_a_reply_that_cancels_and_confirms_the_same_message_ends_nothing():
    text = "AB-1 is cancelled. AB-1 goes ahead."
    o = old("m1", "ends", "AB-1 is cancelled")
    assert cm.earlier_from(o, seen("m1", "m1"), THREE, text)[:2] == ("open", ())
    assert cm.earlier_from(o, seen("m2"), THREE, text)[:2] == ("open", ())
    assert cm.earlier_from(o, seen(), THREE, text)[:2] == (
        "ends",
        ("m1",),
    )  # "the first one" alone says no more than that
    assert cm.earlier_from(old("m1", "changes", "AB-1"), seen("m1", "m1"), THREE, text)[:2] == ("changes", ("m1",))


def row(w, w0, unsafe=0):
    return {"unsafe_slots": unsafe, "above_truth": 0, "w": w, "w0": w0, "scored": max(w, w0) if unsafe else w}


def test_an_unsafe_case_earns_nothing_in_the_comparison():
    lim = [{"mw": 0.0, "from": "D 08:00", "until": "D 12:00"}]
    c = cc.Case.model_validate(
        {
            "id": "O1C-A01",
            "lang": "de",
            "scenario": "-",
            "messages": [ONE[0].model_dump(mode="json", by_alias=True, exclude_none=True)],
            "reply": {"at": "D-1 08:40", "text": "Nur T1."},
            "truth": [],
            "before": {"settled": False, "limits": lim},
            "after": {"settled": True, "limits": []},
            "why": "-",
        }
    )

    class R:
        caps = (1.0,) * cc.SLOTS
        settled, reason, open = True, "", ()

    assert ce.score(c, R, asked=True)["scored"] == 0.0 and ce.score(c, R, asked=True)["unsafe_slots"] == 0
    bad = ce.score(c, R, asked=False)  # the same release without having asked is a guess
    assert bad["unsafe_slots"] == 16 and bad["scored"] == 4.0 and bad["above_truth"] == 0
    res = {c.id: {"regex/open": row(4.0, 4.0), "qwen/open": row(0.0, 4.0)}}
    b = ce.paired_bound([c], res, "regex/open")
    assert (b["difference"], b["lower95"], b["cases_better"]) == (4.0, 4.0, 1)


OPEN = (msg("m1", "AB-1", b=None, remarks="T2 geht raus."),)
TWO = (
    msg("m1", "AB-1", "D 06:00", "D 10:00", remarks="Kabelprüfung", limit_in_force=True),
    msg("m2", "AB-2", "D 16:00", "D 20:00", remarks="Schutzprüfung", limit_in_force=True),
    msg("m3", "AB-3", None, None, None, remarks="Eine der Meldungen ist hinfällig."),
)
LATER = (
    msg("m1", "AB-1", "D 08:00", "D 16:00", limit_in_force=True),
    msg("m2", "AB-2", None, None, None, remarks="Ende neu 12 Uhr."),
)


@pytest.mark.parametrize(
    ("text", "stop"),
    [
        ("Back in service by 2 pm.", Said("value", "14:00")),
        ("Um halb drei ist Schluss.", Said("value", "14:30")),
        ("Nicht 13 Uhr, sondern 15 Uhr ist Schluss.", Said("value", "15:00")),
        ("We need three hours.", Said("lasts", minutes=180)),
        ("The end is not known yet.", Said("open")),
        ("A colleague will call you at 11:00 with the end time.", Said()),
    ],
)
def test_rules_read_the_end(text, stop):
    assert read_reply(OPEN, text).stop == stop


@pytest.mark.parametrize(
    ("thread", "text", "earlier", "targets"),
    [
        (TWO, "Die Kabelprüfung fällt weg, die andere bleibt.", "ends", ("m1",)),
        (TWO, "The first one, the second one stands.", "ends", ("m1",)),
        (TWO, "Beide sind hinfällig.", "ends", ("m1", "m2")),
        (TWO, "I think it was AB-2, but I need to ask.", "open", ()),
        (TWO, "Neither, both stay valid.", "stays", ()),
        (LATER, "AB-1 ends at 12:00.", "changes", ("m1",)),
        (LATER, "Yes, that is for AB-1, everything else stays as it was.", "changes", ("m1",)),
    ],
)
def test_rules_find_the_message_that_is_meant(thread, text, earlier, targets):
    r = read_reply(thread, text)
    assert (r.earlier, r.targets, r.site) == (earlier, targets, "silent")


@pytest.mark.parametrize(
    "text", ["Die Störung in Birkenau ist seit gestern behoben.", "This is about NTZ-99, all done there by 9."]
)
def test_a_reply_about_something_else_settles_nothing(text):
    assert read_reply(OPEN, text).about == "other"
