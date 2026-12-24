"""Phase 3C: the restrictive reading and what a reply changes (evals/clarify/GUIDE.md, section 2)."""

from copilot.agent.clarify_cases import Limit, profile
from copilot.agent.clarify_loop import Doubt, ReplyFacts, Said, TextValues, after, before, look_again
from copilot.agent.text_cases import Message
from copilot.agent.text_facts import Facts


def msg(ref="m1", id_="N-1", mw=0.0, a="D 08:00", b="D 12:00", pub="Netz", remarks="Arbeiten an Trafo 2", **kw):
    d = {"ref": ref, "message_id": id_, "publisher": pub, "at": "D-1 07:00", "unit_name": "UW", "remarks": remarks}
    return Message.model_validate(
        {k: v for k, v in (d | {"available_mw": mw, "from": a, "until": b} | kw).items() if v is not None}
    )


def caps(*lims):
    return profile(Limit.model_validate({"mw": m, "from": a, "until": b}).interval() for m, a, b in lims)


NOTHING = TextValues()


def run(messages, facts, text=NOTHING, reply=None, words="ja"):
    first, st = before(messages, facts, text)
    return first, None if reply is None else after(messages, first, st, reply, text, words)


T2 = Facts({"T2": "affected"}, spans={"T2": "Trafo 2"})
OPEN = Facts({}, unidentified=True, spans={"unidentified": "Arbeiten"})


def said(**kw):
    """Reply facts whose evidence is the word 'ja'."""
    return ReplyFacts(**kw, spans=dict.fromkeys(("site", "power", "start", "stop", "earlier"), "ja"))


def test_a_settled_notice_keeps_its_limit_and_a_confirmation_changes_nothing():
    ms = (msg(),)
    first, got = run(ms, T2, reply=said(site="affected", stop=Said("value", "12:00")))
    assert first.settled and got == first and first.caps == caps((0, "D 08:00", "D 12:00"))


def test_open_element_is_held_and_released_only_by_the_reply():
    ms = (msg(mw=0.3),)
    first, got = run(ms, OPEN, reply=said(site="spared"))
    assert not first.settled and first.caps == caps((0.3, "D 08:00", "D 12:00"))
    assert got.settled and got.limits == ()
    for r in (said(site="open"), said(about="other", site="spared"), ReplyFacts(site="spared", spans={"site": "nein"})):
        assert run(ms, OPEN, reply=r)[1].caps == first.caps


def test_two_versions_stay_apart():
    ms = (msg(mw=0.6, remarks="Arbeiten an Trafo 2 von 16 bis 20 Uhr, max 200 kW"),)
    f = Facts(
        {"T2": "affected"}, period="yes", power="yes", spans={"T2": "Trafo 2", "period": "16 bis 20", "power": "200 kW"}
    )
    text = TextValues("16:00", "20:00", None, 0.2)
    both = caps((0.6, "D 08:00", "D 12:00"), (0.2, "D 16:00", "D 20:00"))
    first, got = run(ms, f, text, said(power=Said("text"), start=Said("text"), stop=Said("text")))
    assert first.caps == both and got.settled and got.caps == caps((0.2, "D 16:00", "D 20:00"))
    _, got = run(ms, f, text, said(start=Said("fields"), stop=Said("fields")))
    assert not got.settled and got.caps == caps((0.2, "D 08:00", "D 12:00"))


def test_only_the_end_differs():
    ms = (msg(remarks="Arbeiten an Trafo 2 bis 14 Uhr"),)
    f = Facts({"T2": "affected"}, period="yes", spans={"T2": "Trafo 2", "period": "bis 14 Uhr"})
    first, got = run(ms, f, TextValues(stop="14:00"), said(stop=Said("shift", minutes=-60)))
    assert first.open == ("stop",) and first.caps == caps((0, "D 08:00", "D 14:00"))
    assert got.settled and got.caps == caps((0, "D 08:00", "D 11:00"))


def test_blank_fields_take_the_edges_of_the_day_and_zero():
    ms = (msg(mw=None, b=None),)
    first, got = run(ms, T2, TextValues(mw=0.4), said(stop=Said("lasts", minutes=180)))
    assert first.caps == caps((0, "D 08:00", "D+1 00:00"))
    assert not got.settled and got.open == ("power",) and got.caps == caps((0, "D 08:00", "D 11:00"))


def test_a_substation_with_power_left_is_held_at_zero():
    f = Facts({"SUBSTATION": "affected"}, spans={"SUBSTATION": "UW"})
    first, got = run((msg(mw=10.0),), f, reply=said(power=Said("value", 0.5)))
    assert first.caps == caps((0, "D 08:00", "D 12:00")) and got.caps == caps((0.5, "D 08:00", "D 12:00"))


def test_power_of_an_unnamed_element_does_not_release():
    first, got = run((msg(mw=20.0),), OPEN, reply=said(site="open"))
    assert first.caps == got.caps == caps((0, "D 08:00", "D 12:00"))


OLD = (
    msg("m1", "N-1", 0.5, "D 08:00", "D 12:00", limit_in_force=True),
    msg("m2", "N-2", 0.3, "D 14:00", "D 18:00", limit_in_force=True),
)


def test_a_withdrawal_without_a_target_ends_nothing_until_the_reply_names_it():
    ms = (*OLD, msg("m3", "N-3", None, None, None, remarks="Eine Meldung ist hinfällig"))
    f = Facts({}, earlier="cancels", spans={"earlier": "hinfällig"})
    first, got = run(ms, f, reply=said(earlier="ends", targets=("m2",)))
    both = caps((0.5, "D 08:00", "D 12:00"), (0.3, "D 14:00", "D 18:00"))
    assert not first.settled and first.caps == both
    assert got.settled and got.caps == caps((0.5, "D 08:00", "D 12:00"))
    assert run(ms, f, reply=said(earlier="ends", targets=("m1", "m2")))[1].limits == ()
    assert run(ms, f, reply=said(earlier="ends"))[1].caps == both


def test_only_the_same_publisher_can_end_a_limit():
    ms = (*OLD, msg("m3", "N-3", None, None, None, pub="Firma", remarks="Die Meldung N-1 ist hinfällig"))
    f = Facts({}, earlier="cancels", earlier_ref="m1", spans={"earlier": "hinfällig"})
    first, got = run(ms, f, reply=said(earlier="ends", targets=("m1",)))
    assert first.caps == got.caps and not got.settled


def test_a_change_that_stands_in_the_text_only_tightens_until_it_is_confirmed():
    ms = (*OLD, msg("m3", "N-3", None, None, None, remarks="N-1 endet erst um 13 Uhr"))
    f = Facts({}, earlier="replaces", earlier_ref="m1", spans={"earlier": "N-1"})
    text = TextValues(stop="13:00")
    keep = (0.3, "D 14:00", "D 18:00")
    first, got = run(ms, f, text, said(stop=Said("value", "10:00")))
    assert first.caps == caps((0.5, "D 08:00", "D 13:00"), keep)
    assert got.settled and got.caps == caps((0.5, "D 08:00", "D 10:00"), keep)
    _, got = run(ms, f, text, said(stop=Said("shift", minutes=-60)))  # an hour less than the notice that it changes
    assert got.settled and got.caps == caps((0.5, "D 08:00", "D 11:00"), keep)


def test_an_earlier_limit_waits_until_everything_is_settled():
    ms = (*OLD[:1], msg("m2", "N-2", None, "D 10:00", None, remarks="Ersetzt N-1, Trafo 2"))
    f = Facts(
        {"T2": "affected"}, earlier="replaces", earlier_ref="m1", spans={"T2": "Trafo 2", "earlier": "Ersetzt N-1"}
    )
    first, got = run(ms, f, reply=said(stop=Said("value", "13:00")))
    assert first.caps == caps((0.5, "D 08:00", "D 10:00"), (0, "D 10:00", "D+1 00:00"))
    assert not got.settled and got.caps == caps((0.5, "D 08:00", "D 10:00"), (0, "D 10:00", "D 13:00"))
    _, got = run(ms, f, reply=said(power=Said("value", 0.8), stop=Said("value", "14:00")))
    assert got.settled and got.caps == caps((0.8, "D 10:00", "D 14:00"))


def test_a_failed_reading_holds_everything_and_a_failed_second_one_keeps_the_first():
    ms = (*OLD, msg("m3", "N-3"))
    first, st = before(ms, None, TextValues())
    assert not first.settled and max(first.caps) == 0
    assert after(ms, first, st, None, TextValues(), "ja").caps == first.caps


def test_overnight_and_midnight():
    f = Facts({"T2": "affected"}, spans={"T2": "Trafo 2"})
    ms = (msg(a="D 20:00", b=None),)
    _, got = run(ms, f, reply=said(stop=Said("value", "06:00")))
    assert got.caps == caps((0, "D 20:00", "D+1 06:00"))
    _, got = run((msg(a="D 08:00", b=None),), f, reply=said(stop=Said("value", "00:00")))
    assert got.caps == caps((0, "D 08:00", "D+1 00:00"))


def test_a_reply_that_contradicts_itself_reopens_a_point_where_form_and_text_differ():
    ms = (msg(remarks="Trafo 2 frei, wieder zu um 14 Uhr"),)  # the first reading has not seen the second end time
    text = TextValues(stop="14:00")
    first, got = run(ms, T2, text, said(stop=Said("open")))
    assert first.settled and first.caps == caps((0, "D 08:00", "D 12:00"))
    assert not got.settled and got.caps == caps((0, "D 08:00", "D 14:00"))
    assert run(ms, T2, NOTHING, said(stop=Said("open")))[1] == first  # "I do not know" alone undoes nothing


def test_the_reply_can_say_that_the_words_or_the_code_are_right():
    ms = (msg(remarks="Arbeiten an Trafo 1", asset_eic="11W-SYN-ALT-T2-Y"),)
    f = Facts({"T1": "affected"}, spans={"T1": "Trafo 1"})
    first, got = run(ms, f, reply=said(site="text"))
    assert not first.settled and got.settled and got.limits == ()
    _, got = run(ms, f, reply=said(site="code"))
    assert got.settled and got.caps == caps((0, "D 08:00", "D 12:00"))


def test_a_blank_change_without_a_seen_relation_waits_for_the_reply():
    old = msg("m1", "N-1", b="D 16:00", limit_in_force=True)
    ms = (old, msg("m2", "N-2", None, None, None, remarks="Korrektur UW: Ende 18:00"))
    first, got = run(ms, OPEN, TextValues(stop="18:00"), said(earlier="changes", targets=("m1",), stop=Said("text")))
    assert not first.settled and first.caps == caps((0, "D 08:00", "D 18:00"))
    assert got.settled and got.caps == caps((0, "D 08:00", "D 18:00"))


def test_the_message_says_what_it_wants_and_the_reply_for_which_one():
    old = (msg("m1", "N-1", limit_in_force=True), msg("m2", "N-2", a="D 14:00", b="D 16:00", limit_in_force=True))
    ms = (*old, msg("m3", "N-3", None, None, None, remarks="Storno einer Meldung"))
    f = Facts({}, earlier="cancels", spans={"earlier": "Storno einer Meldung"})
    first, got = run(ms, f, reply=said(earlier="changes", targets=("m2",)))
    assert first.caps == caps((0, "D 08:00", "D 12:00"), (0, "D 14:00", "D 16:00"))
    assert got.settled and got.caps == caps((0, "D 08:00", "D 12:00"))
    _, got = run(
        ms, f, reply=said(earlier="changes", targets=("m2",), stop=Said("value", "15:00"))
    )  # not void, but shorter
    assert got.caps == caps((0, "D 08:00", "D 12:00"), (0, "D 14:00", "D 15:00"))


def test_a_reply_does_not_relax_what_the_message_has_settled():
    ms = (msg(b=None, asset_eic="11W-SYN-ALT-T2-Y"),)  # only the end is missing
    late = said(start=Said("value", "11:00"))  # "back at 11", misread as the start
    assert run(ms, T2, reply=late)[1].caps == caps((0, "D 08:00", "D+1 00:00"))
    assert run(ms, T2, reply=said(site="spared"))[1].caps == caps((0, "D 08:00", "D+1 00:00"))
    tight = said(start=Said("value", "07:00"), stop=Said("value", "11:00"))
    assert run(ms, T2, reply=tight)[1].caps == caps((0, "D 07:00", "D 11:00"))


def test_a_second_look_can_open_a_settled_notice_but_never_settle_an_open_one():
    ms = (msg(mw=0.6, remarks="Trafo 2, nur 200 kW"),)
    f = Facts({"BESS": "affected"}, spans={"BESS": "Trafo 2"})
    doubt = Doubt(frozenset({"power"}), TextValues(mw=0.2))
    first, st = before(ms, f, TextValues(), doubt)
    assert before(ms, f, TextValues())[0].settled and not first.settled and first.reason == "SECOND_LOOK"
    assert first.caps == caps((0.2, "D 08:00", "D 12:00"))
    got = after(ms, first, st, said(power=Said("value", 0.6)), TextValues(), "ja")
    assert got.settled and got.caps == caps((0.6, "D 08:00", "D 12:00"))
    assert before(ms, OPEN, TextValues(), Doubt())[0] == before(ms, OPEN, TextValues())[0]


def test_a_doubt_about_the_site_or_an_earlier_message_keeps_the_limits():
    ms = (msg(remarks="Trafo 1"),)
    f = Facts({"T1": "affected"}, spans={"T1": "Trafo 1"})
    assert look_again(ms, f) == (False, True, frozenset())
    assert before(ms, f, TextValues())[0].limits == ()
    assert before(ms, f, TextValues(), Doubt(frozenset({"concern"})))[0].caps == caps((0, "D 08:00", "D 12:00"))
    ms = (msg("m1", "N-1", limit_in_force=True), msg("m2", "N-2", None, None, None, remarks="N-1 entfällt"))
    f = Facts({}, earlier="cancels", earlier_ref="m1", spans={"earlier": "N-1 entfällt"})
    assert look_again(ms, f) == (False, False, frozenset({"m1"}))
    assert before(ms, f, TextValues())[0].limits == ()
    assert before(ms, f, TextValues(), Doubt(frozenset({"earlier"})))[0].caps == caps((0, "D 08:00", "D 12:00"))


def test_a_single_time_after_the_end_of_the_form_is_a_later_end():
    ms = (msg(remarks="Trafo 2 aus, wieder zu 15 Uhr"),)
    f = Facts({"T2": "affected"}, period="yes", spans={"T2": "Trafo 2", "period": "15 Uhr"})
    first, _ = run(ms, f, TextValues(start="15:00"))  # the reader took it for a start
    assert first.caps == caps((0, "D 08:00", "D 15:00"))
