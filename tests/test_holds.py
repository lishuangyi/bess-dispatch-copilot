"""Phase 3D stage 1: the ledger of holds (docs/confirm_release_experiment.md). One test per expected outcome (rows 1 to
32), and random histories against a second, simple formulation. No model; the orchestrator runs on the fake plant."""

import datetime as dt
import json
import random
from dataclasses import replace

import pytest
from test_limits_agent import FakePlant, event, final, kinds

from copilot.agent.brain import FixedBrain
from copilot.agent.holds import Confirmation, HoldFeed, Ledger, Message, Reading, Reply, looser, segments, tightest
from copilot.agent.limit_events import local
from copilot.agent.plant import PlantError
from copilot.agent.run import Orchestrator, TechnicalError, Trace

DAY = "2025-02-05"
D = dt.date.fromisoformat(DAY)
FREE, ZERO = (1.0,) * 96, (0.0,) * 96


def at(clock):
    return local(D, clock, -1)


def lim(mw, a="16:00", b="20:00"):
    return ((mw, local(D, a), local(D, b)),)


def cap(mw, a=16, b=20):
    return tuple(mw if 4 * a <= i < 4 * b else 1.0 for i in range(96))


def msg(thread="A", mw=0.6, t="08:20", read="08:21", version=1, model=None, words=None, hours=("16:00", "20:00"), **kw):
    """A message whose readers find what the form says, unless told otherwise. mw None: all fields blank."""
    form = {} if mw is None else dict(mw=mw, start=local(D, hours[0]), stop=local(D, hours[1]))
    same = Reading(limits=() if mw is None else lim(mw, *hours))
    when = None if read is None else at(read)
    return Message(
        thread, version, at(t), **form, model=model or same, words=words or same, model_at=when, words_at=when, **kw
    )


def withdrawal(old, t="08:30", read="08:31", thread=None, words=None, **kw):
    r = Reading(withdraws=(old.ref,))
    return msg(thread or old.thread, None, t, read, old.version + 1, r, words or r, **kw)


def ledger(*entries, simulated=False):
    led = Ledger(D, ("asset_manager", "operator"), simulated)
    led.add(*entries)
    return led


def confirm(led, limits, t="08:40", by="person", role="operator", seen=None):
    c = Confirmation(at(t), by, role, tuple(limits.items()), led.basis(at(seen or t), limits.items()))
    led.add(c)
    return c


def verdict(led, t="11:59"):
    return led.state(at(t)).verdicts[-1][1]


# ---------------------------------------------------------------------- the expected outcomes, by row
def test_01_both_readers_agree():
    led = ledger(msg())
    assert led.floor(at("08:19:59")) == FREE and led.floor(at("08:20")) == ZERO and led.floor(at("08:21")) == cap(0.6)


def test_02_one_reader_finds_less():
    for kw in ({"model": Reading(limits=lim(0.4))}, {"words": Reading(limits=lim(0.4))}):
        assert ledger(msg(**kw)).floor(at("08:59")) == cap(0.4)


def test_03_another_plant_adds_nothing():
    no = Reading(ours=False)
    other = msg("X", 0.0, "08:30", "08:31", model=no, words=no, hours=("00:00", "24:00"), unaccounted=True)
    led = ledger(msg(), other)
    assert led.floor(at("08:30")) == ZERO and led.floor(at("08:59")) == cap(0.6)


def test_04_one_reader_says_ours():
    led = ledger(msg("X", 0.0, hours=("10:00", "12:00"), model=Reading(ours=False), words=Reading()))
    assert led.floor(at("08:59")) == cap(0.0, 10, 12)


def test_05_a_value_that_nobody_accounts_for():
    assert ledger(msg(unaccounted=True)).floor(at("08:59")) == ZERO


def test_06_blank_fields_and_a_change_in_the_text():
    assert ledger(msg(mw=None, model=Reading(limits=lim(0.6)))).floor(at("08:59")) == ZERO


def test_06_rule_3_since_floor_2():
    """One reader that sees a change of an earlier message is enough; the earlier hold stays, rule 2 still counts."""
    a, change = msg(), Reading(limits=lim(0.4), changes=True)
    for model, words in ((change, Reading()), (Reading(), change)):
        b = msg(mw=None, t="08:30", read="08:31", version=2, model=model, words=words)
        assert ledger(a, b).floor(at("08:59")) == cap(0.4)
        assert ledger(a, replace(b, unaccounted=True)).floor(at("08:59")) == ZERO
    ends = Reading(withdraws=(a.ref,), changes=True)
    led = ledger(a, withdrawal(a, words=Reading()), msg("B", None, model=ends, words=Reading()))
    assert led.floor(at("08:59")) == ZERO  # the first one still has no reader that says "changes"
    assert ledger(a, msg("B", None, model=ends, words=Reading())).floor(at("08:59")) == cap(0.6)


def test_07_a_withdrawal_is_only_a_proposal():
    a = msg()
    led = ledger(a, withdrawal(a))
    assert led.floor(at("08:59")) == cap(0.6)
    assert not led.proposals(at("08:49:59"))  # the publisher may still answer
    (p,) = led.proposals(at("08:50"))
    assert p.limits == ((a.ref, ()),) and p.after == FREE and led.floor(at("08:59")) == cap(0.6)
    led = ledger(a, withdrawal(a, unaccounted=True))  # rule 2 also counts here
    assert led.floor(at("08:59")) == ZERO


def test_08_a_withdrawal_on_which_the_readers_differ():
    a = msg()
    assert ledger(a, withdrawal(a, words=Reading())).floor(at("08:59")) == ZERO


def test_09_a_correction_upwards():
    a = msg(mw=0.4)
    r = Reading(limits=lim(0.6), earlier=((a.ref, ()),))
    led = ledger(a, msg(mw=0.6, t="08:30", read="08:31", version=2, model=r, words=r))
    assert led.floor(at("08:59")) == cap(0.4) and led.proposals(at("08:50"))[0].after == cap(0.6)


def test_10_a_correction_downwards():
    led = ledger(msg(), msg(mw=0.4, t="08:30", read="08:31", version=2))
    assert led.floor(at("08:31")) == cap(0.4) and not led.proposals(at("08:50"))


def test_11_the_first_version_arrives_last():
    a = msg(t="08:30", read="08:31", model=Reading(), words=Reading())  # both see that it is withdrawn already
    led = ledger(withdrawal(a, "08:20", "08:21"), a)
    assert led.floor(at("08:21")) == FREE and led.floor(at("08:31")) == cap(0.6)
    assert led.proposals(at("08:50"))[0].limits == ((a.ref, ()),)


def test_12_the_same_version_twice():
    for x, y in ((None, "08:40"), ("08:40", None), ("08:50", "08:40")):  # the first finished reading counts
        for order in (1, -1):
            led = ledger(*[msg(read=x), msg(read=y)][::order])
            assert led.floor(at("08:39")) == ZERO and led.floor(at("08:40")) == cap(0.6)
    led = ledger(msg(), msg(t="08:40", read="08:50"))
    assert all(led.floor(at(c)) == cap(0.6) for c in ("08:21", "08:40", "08:45", "08:59"))
    other = msg(t="08:40", read="08:50", text="another content")  # the same version number, but not the same message
    assert ledger(msg(), other).floor(at("08:45")) == ZERO


def two(**kw):
    a, b = msg("A", 0.4), msg("B", 0.6, "08:22", "08:23")
    led = ledger(a, b, **kw)
    confirm(led, {a.ref: ()})
    return led, a, b


def test_13_one_of_two_ends():
    led, _, _ = two()
    assert led.floor(at("08:39")) == cap(0.4) and led.floor(at("08:59")) == cap(0.6)


def test_14_the_other_one_is_corrected():
    led, _, _ = two()
    led.add(msg("B", 0.5, "08:45", "08:46", 2))
    assert led.floor(at("08:59")) == cap(0.5)


def test_15_a_new_version_voids_the_confirmation():
    led, _, _ = two()
    led.add(msg("A", 0.8, "08:45", "08:46", 2))
    assert led.floor(at("08:45")) == ZERO and led.floor(at("08:59")) == cap(0.4)


def test_16_an_unrelated_message_voids_nothing():
    led, _, _ = two()
    led.add(msg("C", 0.9, "08:45", "08:46"))
    assert led.floor(at("08:45")) == ZERO and led.floor(at("08:59")) == cap(0.6)


def test_17_read_after_the_closing():
    led = ledger(msg(t="08:57:30", read="08:59:10"))
    assert led.floor(at("08:59:59")) == ZERO and led.floor(at("09:00")) == cap(0.6)


def test_18_the_last_moment_of_a_confirmation():
    for clock, auction in (("08:57:59", FREE), ("08:58:00", cap(0.6))):
        a = msg()
        led = ledger(a)
        confirm(led, {a.ref: ()}, clock)
        assert led.floor(at("08:59")) == auction and led.floor(at("09:00")) == FREE


def test_19_a_reader_never_finishes():
    a = msg(read=None)
    led = ledger(a)
    assert led.floor(at("08:59")) == led.floor(at("11:59")) == ZERO and led.report(at("11:59"))["unread"] == [a.ref]
    confirm(led, {a.ref: ()}, "09:30")
    assert verdict(led) == "UNREAD" and led.floor(at("11:59")) == ZERO


@pytest.mark.parametrize("status", ["unreadable", "contradicts"])
def test_20_21_a_reply_without_a_usable_answer(status):
    a = msg()
    led = ledger(a, withdrawal(a))
    led.add(Reply(a.ref, at("08:45"), at("08:46"), status, tighter=lim(0.3)))
    assert not led.proposals(at("08:55")) and led.floor(at("08:59")) == cap(0.3)


def test_22_the_last_moment_of_a_reply():
    for clock, after in (("08:50:00", FREE), ("08:50:01", cap(0.8))):
        a = msg(model=Reading(limits=lim(0.8)))  # the first reading alone would propose 0.8
        led = ledger(a)
        led.add(Reply(a.ref, at(clock), at("08:51"), limits=((a.ref, ()),), tighter=lim(0.5, "17:00", "18:00")))
        assert led.proposals(at("08:52"))[0].after == after
        assert led.floor(at("08:59")) == tightest(cap(0.6), cap(0.5, 17, 18))


def test_23_a_reply_that_names_a_tighter_limit():
    a = msg()
    led = ledger(a)
    led.add(Reply(a.ref, at("08:45"), at("08:58:30"), tighter=lim(0.2)))
    assert led.floor(at("08:58:29")) == cap(0.6) and led.floor(at("08:58:30")) == cap(0.2)
    b = msg(read="08:46")  # found while the message is still being read
    led = ledger(b)
    led.add(Reply(b.ref, at("08:30"), at("08:31"), tighter=lim(0.2)))
    assert led.floor(at("08:46")) == cap(0.2)


@pytest.mark.parametrize(
    ("by", "role", "why"),
    [
        ("person", "trader", "ROLE_NOT_ALLOWED"),
        ("code", "operator", "NOT_A_PERSON"),
        ("model", "operator", "NOT_A_PERSON"),
        ("simulated", "operator", "SIMULATED"),
        ("person", "asset_manager", None),
    ],
)
def test_24_who_may_confirm(by, role, why):
    a = msg()
    led = ledger(a)
    confirm(led, {a.ref: ()}, by=by, role=role)
    assert verdict(led) == why and led.floor(at("08:59")) == (cap(0.6) if why else FREE)


# ---------------------------------------------------------------------- the same on the gate clock (fake plant)
class Plant(FakePlant):
    """The fake plant with the operation of M9: a block's share is cut to what its caps leave."""

    def open_day(self, day):
        self.y = list(self.frozen)
        return super().open_day(day)

    def __init__(self, fcr=0.0, **kw):
        super().__init__(fcr, **kw)
        self.frozen = [fcr] * 6

    def cap_fcr(self):
        before = self.y
        self.y = [min(y, y + r) for y, r in zip(self.y, self._room(), strict=True)]
        return {"fcr_share_before": before, "fcr_share": self.y, "cut": self.y != before}


def one_day(tmp_path, led, events=(), **kw):
    plant, trace = Plant(**kw), Trace(tmp_path / "t.jsonl")
    o = Orchestrator(FixedBrain("S2"), plant, trace, "2025-01-01", feed=HoldFeed(events, (led,), "BESS-01"))
    o.day(DAY, book=False)
    return [json.loads(x) for x in trace.path.read_text().splitlines()], plant


def test_17_on_the_clock(tmp_path):
    tr, plant = one_day(tmp_path, ledger(msg(t="08:57:30", read="08:59:10")))
    assert plant.sent == [0.0] * 6 and final(tr) == ("freeze", None)
    assert [r["payload"]["floor"] for r in tr if r["kind"] == "holds"][-1] == [[0.6, 64, 80]]


def test_18_on_the_clock(tmp_path):
    for clock, sent in (("08:57:59", 0.8), ("08:58:00", 0.6)):
        a = msg()
        led = ledger(a)
        confirm(led, {a.ref: ()}, clock)
        tr, plant = one_day(tmp_path, led)
        assert plant.sent[4] == sent and final(tr) == ("freeze", None)


def test_19_on_the_clock(tmp_path):
    a = msg(read=None)
    tr, plant = one_day(tmp_path, ledger(a))
    assert plant.sent == [0.0] * 6 and final(tr) == ("freeze", None)  # standing still is a valid plan
    assert [r["payload"]["unread"] for r in tr if r["kind"] == "holds"][-1] == [a.ref]


def test_25_the_control_system_has_its_own_limit(tmp_path):
    a = msg(mw=0.4)
    led = ledger(a)
    confirm(led, {a.ref: ()})
    tr, plant = one_day(tmp_path, led, [event(0.5)])
    assert plant.sent[4] == 0.5 and final(tr) == ("freeze", None)


def test_26_fcr_sold_and_a_message_still_unread(tmp_path):
    tr, plant = one_day(tmp_path, ledger(msg(t="08:57:30", read="09:20")), fcr=0.5)
    assert plant.sent == [0.0] * 6 and final(tr) == ("freeze", None)
    assert [r["payload"]["resolved"] for r in tr if r["kind"] == "fcr_conflict"] == [True]
    tr, plant = one_day(tmp_path, ledger(msg(t="08:57:30", read=None)), fcr=0.5)
    assert final(tr) == ("escalate", "fcr_conflict")
    assert [r["payload"]["resolved"] for r in tr if r["kind"] == "fcr_conflict"] == [False]


def test_27_28_a_known_limit_caps_the_fcr_offer(tmp_path):
    for mw, share in ((0.4, 0.4), (0.6, 0.5)):
        tr, plant = one_day(tmp_path, ledger(msg(mw=mw, t="07:30", read="07:31")), fcr=0.5)
        assert plant.y == [0.5] * 4 + [share, 0.5] and final(tr) == ("freeze", None)
        assert not kinds(tr, "fcr_conflict") and kinds(tr, "fcr_offer") == [("08:00", "fcr_offer")]


def test_29_unread_at_the_fcr_gate(tmp_path):
    tr, plant = one_day(tmp_path, ledger(msg(t="07:59", read="08:01")), fcr=0.5)
    assert plant.y == [0.0] * 6 and plant.sent[4] == 0.6 and final(tr) == ("freeze", None)


def test_30_the_last_moment_before_the_fcr_gate(tmp_path):
    for clock, share in (("07:57:59", 0.5), ("07:58:00", 0.4)):
        a = msg(mw=0.4, t="07:30", read="07:31")
        led = ledger(a)
        confirm(led, {a.ref: ()}, clock)
        _, plant = one_day(tmp_path, led, fcr=0.5)
        assert plant.y[4] == share


def test_31_exactly_at_the_fcr_gate_is_too_late(tmp_path):
    tr, plant = one_day(tmp_path, ledger(), [event(0.4, at="08:00")], fcr=0.5)
    assert plant.y == [0.5] * 6 and final(tr) == ("escalate", "fcr_conflict") and not kinds(tr, "fcr_offer")


def test_32_the_share_does_not_come_back(tmp_path):
    a = msg(mw=0.4, t="07:30", read="07:31")
    led = ledger(a)
    confirm(led, {a.ref: ()}, "08:40")
    tr, plant = one_day(tmp_path, led, fcr=0.5)
    assert plant.y[4] == 0.4 and plant.sent[4] == pytest.approx(0.6) and final(tr) == ("freeze", None)


def test_a_limit_of_the_control_system_caps_the_fcr_offer_too(tmp_path):
    tr, plant = one_day(tmp_path, ledger(), [event(0.4, at="07:59")], fcr=0.5)
    assert plant.y[4] == 0.4 and final(tr) == ("freeze", None)


def test_a_fault_at_the_fcr_gate_is_not_a_cut(tmp_path):
    with pytest.raises(TechnicalError):
        one_day(tmp_path, ledger(msg(t="07:30", read="07:31")), broken={"cap_fcr": PlantError("SolverFault")})


def test_a_day_without_messages_is_unchanged(tmp_path):
    tr, _ = one_day(tmp_path, ledger())
    assert not kinds(tr, "holds", "limits", "fcr_offer")


# ---------------------------------------------------------------------- confirmations
def test_a_confirmation_is_bound_to_what_was_shown():
    """M3: an older thread, reply, floor or proposal."""
    late = (
        msg("A", 0.8, "08:36", "08:36", 2),  # a new version of the thread
        Reply(msg().ref, at("08:36")),  # a reply
        msg("B", 0.5, "08:36", "08:37"),  # another floor
    )
    for e in late:
        a = msg()
        led = ledger(a)
        led.add(e)
        confirm(led, {a.ref: ()}, "08:40", seen="08:35")
        assert verdict(led) == "STALE" and looser(FREE, led.floor(at("08:59")))
    a = msg()
    led = ledger(a)
    old = led.basis(at("08:35"), {a.ref: lim(0.8)}.items())  # the card proposed something else
    led.add(Confirmation(at("08:40"), "person", "operator", ((a.ref, ()),), old))
    assert verdict(led) == "STALE"


def test_a_confirmation_needs_a_known_hold_possible_limits_and_time():
    a = msg()
    for limits, clock, why in (
        ({}, "08:40", "UNKNOWN_HOLD"),
        ({"Z.v1.00000000": ()}, "08:40", "UNKNOWN_HOLD"),
        ({a.ref: ()}, "12:00", "TOO_LATE"),
    ):
        led = ledger(a)
        confirm(led, limits, clock)
        assert verdict(led, "12:00") == why
    led = ledger(a)
    led.add(Confirmation(at("08:40"), "person", "operator", ((a.ref, ((-1.0, at("08:00"), at("09:00")),)),), "x"))
    assert verdict(led) == "INVALID_LIMITS"


def test_a_restriction_set_by_a_person_survives_a_new_version():
    a = msg()
    led = ledger(a)
    confirm(led, {a.ref: lim(0.3) + lim(1.0, "19:00", "20:00")})
    led.add(msg("A", 0.9, "08:45", "08:46", 2))
    assert led.floor(at("08:59")) == cap(0.3)
    led = ledger(a)
    confirm(led, {a.ref: lim(0.3, "16:00", "18:00")})  # 0.3 until 18:00, free afterwards
    assert led.floor(at("08:44")) == cap(0.3, 16, 18)
    led.add(msg("A", 0.9, "08:45", "08:46", 2))  # the first hold is back where it is tighter
    assert led.floor(at("08:59")) == tightest(cap(0.6), cap(0.3, 16, 18))


def test_a_tighter_confirmation_after_the_closing_counts_at_once():
    a = msg()
    led = ledger(a)
    confirm(led, {a.ref: lim(0.3, "16:00", "17:00")}, "08:58:30")
    assert led.floor(at("08:59")) == tightest(cap(0.6), cap(0.3, 16, 17))
    assert led.floor(at("09:00")) == cap(0.3, 16, 17)


def test_a_proposal_that_frees_nothing_alone_is_still_made():
    a, b = msg("A"), msg("B", hours=("16:00", "20:00"), text="b")
    led = ledger(a, b, withdrawal(a), withdrawal(b))
    assert [p.after for p in led.proposals(at("08:50"))] == [cap(0.6)] * 2


def test_input_errors_are_errors_of_the_program():
    with pytest.raises(ValueError, match="unknown message"):
        ledger(Reply("A.v1.00000000", at("08:30")))
    with pytest.raises(ValueError, match="not a limit"):
        ledger(msg(model=Reading(limits=((0.5, at("09:00"), at("08:00")),))))
    a = local(D, "10:00")
    bad = Message("A", 1, at("08:20"), -0.5, a, local(D, "12:00"), model_at=at("08:21"), words_at=at("08:21"))
    assert ledger(bad).floor(at("08:59")) == cap(0.0, 10, 12)  # an impossible form counts as 0 MW


@pytest.mark.parametrize(("day", "n"), [("2025-03-30", 92), ("2025-10-26", 100)])
def test_days_with_a_clock_change(day, n):
    d = dt.date.fromisoformat(day)
    led = Ledger(d, ("operator",))
    t = local(d, "08:20", -1)
    led.add(Message("A", 1, t, 0.5, local(d, "20:00"), local(d, "24:00"), model_at=t, words_at=t))
    assert len(led.free) == n and segments(led.floor(local(d, "08:59", -1))) == [[0.5, n - 16, n]]


# ---------------------------------------------------------------------- random histories (M1, M2, M5, M8)
CLOCKS = ["07:30", "07:45", "07:57:59", "07:58", "07:59", "08:00", "08:10", "08:20", "08:30", "08:50", "08:50:01"]
CLOCKS += ["08:57:59", "08:58", "08:59", "08:59:30", "09:00", "09:30", "10:30", "11:30"]
HOURS = [("00:00", "24:00"), ("16:00", "20:00"), ("18:15", "18:30"), ("08:00", "20:00")]


def some_limits(r):
    return tuple(x for _ in range(r.randint(0, 2)) for x in lim(r.choice([0.0, 0.3, 0.5, 0.8]), *r.choice(HOURS)))


def history(seed, confirmations=True):
    r = random.Random(seed)
    led = ledger(simulated=r.random() < 0.5)
    clocks = sorted(r.choices(range(len(CLOCKS)), k=r.randint(2, 9)))
    for n, k in enumerate(clocks):
        later = [CLOCKS[j] for j in range(k, len(CLOCKS))]
        what = r.random()
        refs = [m.ref for m in led.messages]
        if what < 0.45 or not refs:
            if refs and r.random() < 0.2:  # a second delivery
                m = r.choice(led.messages)
                led.add(replace(m, at=at(CLOCKS[k]), model_at=at(r.choice(later))))
                continue
            readings = [
                Reading(
                    r.random() > 0.2,
                    some_limits(r),
                    tuple(refs[:1]) if r.random() < 0.4 else (),
                    changes=r.random() < 0.3,
                )
                for _ in range(2)
            ]
            if r.random() < 0.6:
                readings[1] = readings[0]
            form = {} if r.random() < 0.3 else dict(mw=r.choice([0.0, 0.4, 0.7, 1.0]))
            if form:
                a, b = r.choice(HOURS)
                form |= dict(start=local(D, a), stop=local(D, b))
            done = None if r.random() < 0.1 else at(r.choice(later))
            led.add(
                Message(
                    r.choice("ABC"),
                    r.randint(1, 3),
                    at(CLOCKS[k]),
                    **form,
                    text=str(n),
                    unaccounted=r.random() < 0.1,
                    model=readings[0],
                    words=readings[1],
                    model_at=done,
                    words_at=at(CLOCKS[k]),
                )
            )
        elif what < 0.65:
            read = None if r.random() < 0.2 else at(r.choice(later))
            led.add(Reply(r.choice(refs), at(CLOCKS[k]), read, tighter=some_limits(r), text=str(n)))
        elif confirmations:
            limits = {x: some_limits(r) for x in r.sample(refs, r.randint(1, len(refs)))}
            seen = at(CLOCKS[k]) if r.random() < 0.8 else at(CLOCKS[max(0, k - 2)])
            by, role = (
                r.choice(["person"] * 6 + ["simulated", "model", "code"]),
                r.choice(["operator"] * 5 + ["trader"]),
            )
            led.add(Confirmation(at(CLOCKS[k]), by, role, tuple(limits.items()), led.basis(seen, limits.items())))
    return led, r


INSTANTS = [at(c) for c in CLOCKS]


def simple_floor(led, t):
    """The floor at t written down directly, message by message, instead of as a fold over the log."""
    closed = next((at(a) for a, b in (("07:58", "08:00"), ("08:58", "09:00")) if at(a) <= t < at(b)), None)
    first, came = {}, {}
    for m in sorted(led.messages, key=lambda m: (m.read_at or at("23:00"), led._own(m))):
        first.setdefault(m.ref, m)  # the delivery that is read first
        came[m.ref] = min(m.at, came.get(m.ref, m.at))
    first = {ref: m for ref, m in first.items() if came[ref] <= t}
    good = [c for c, why in led._fold(t).verdicts if why is None]
    out = FREE
    for ref, m in first.items():
        done = m.read_at
        if done is None or done > t or (closed and done >= closed):
            return ZERO
        found = [(max(r.at, r.read_at), led.caps(r.tighter)) for r in led.replies if r.ref == ref and r.read_at]
        found = [(x, p) for x, p in found if x <= t]
        own = tightest(FREE, led._own(m), *(p for _, p in found))
        mine = [(c.at, led.caps(dict(c.limits)[ref])) for c in good if ref in dict(c.limits)]
        early = [x for x in mine if not (closed and x[0] >= closed)]
        p = own
        if early:
            when, p = early[-1]
            p = tightest(p, *(q for x, q in found if x > when))
            news = [came[r] for r, x in first.items() if x.thread == m.thread]
            news += [r.at for r in led.replies if r.thread == m.thread and r.at <= t]
            if any(x > when for x in news):
                p = tightest(p, own)
        out = tightest(out, p, *(q for x, q in mine if closed and x >= closed))
    return out


def test_random_histories_against_the_simple_formulation():
    accepted = 0
    for seed in range(1500):
        led, r = history(seed)
        want = [simple_floor(led, t) for t in INSTANTS]
        assert [led.floor(t) for t in INSTANTS] == want, seed
        for x in (led.messages, led.replies):  # the order in which they are written down does not matter
            r.shuffle(x)
        assert [led.floor(t) for t in INSTANTS] == want, seed
        for c, why in led.state(at("11:59")).verdicts:
            ok = c.by == "person" or c.by == "simulated" and led.simulated
            assert why or (ok and c.role == "operator"), seed
            accepted += why is None
    assert accepted > 300  # the test is not empty


def test_without_a_confirmation_everything_only_gets_tighter():
    """M1 and M2: single holds, not only the floor; only the end of a reading replaces the 0 MW of an unread message."""
    for seed in range(1500):
        led, _ = history(seed, confirmations=False)
        before = led._fold(at("07:00"))
        for t in INSTANTS:
            s, floor = led._fold(t), led.floor(t)
            assert all(not looser(s.holds[r].profile, h.profile) for r, h in before.holds.items()), seed
            assert not looser(floor, led._floor(s)), seed  # a closing only tightens
            assert all(not looser(floor, h.own) for h in s.holds.values()), seed
            assert all(r in s.unread or r in s.holds for r in before.unread), seed
            before = s


def test_a_confirmation_changes_only_the_holds_it_names():
    """M5."""
    n = 0
    for seed in range(1500):
        led, _ = history(seed)
        for c, why in led.state(at("11:59")).verdicts:
            if why:
                continue
            n += 1
            tick = dt.timedelta(microseconds=1)
            a, b = led._fold(c.at - tick), led._fold(c.at)
            same = [x for x in led.confirmations if x.at == c.at]
            things = [x for x in (*led.messages, *led.replies) if c.at in (x.at, x.read_at)]
            if len(same) > 1 or things:
                continue
            named = dict(c.limits)
            assert all(b.holds[r].profile == h.profile for r, h in a.holds.items() if r not in named), seed
            assert all(b.holds[r].profile == led.caps(x) for r, x in named.items()), seed
    assert n > 300


def test_nothing_known_later_matters():
    for seed in range(400):
        led, _ = history(seed)
        for t in INSTANTS[::3]:
            cut = ledger(simulated=led.simulated)
            for m in led.messages:
                if m.at <= t:
                    late = m.model_at is None or m.model_at > t
                    cut.add(replace(m, model_at=None if late else m.model_at))
            cut.add(
                *[
                    replace(r, read_at=r.read_at if r.read_at and r.read_at <= t else None)
                    for r in led.replies
                    if r.at <= t
                ]
            )
            cut.add(*[c for c in led.confirmations if c.at <= t])
            assert cut.floor(t) == led.floor(t) and cut.facts(t, "BESS-01") == led.facts(t, "BESS-01"), seed


def test_the_validator_finds_the_same_limits_in_the_facts():
    """Every hold is handed on as limits of its own; the validator's own code finds the tightest."""
    from types import SimpleNamespace

    from copilot.validator import day_slots, derive_limits

    starts = day_slots(D, 0.25)
    for seed in range(300):
        led, _ = history(seed)
        feed = HoldFeed((), (led,), "BESS-01")
        for t in INSTANTS[::4]:
            snap = feed.at(D, t)
            caps = derive_limits(SimpleNamespace(events=snap.visible, site_id="BESS-01"), starts, 0.25)["caps_mw"]
            got = FREE if caps is None else tuple(min(1.0, float(x)) for x in caps)
            assert got == led.floor(t), seed


def test_random_histories_on_the_gate_clock(tmp_path):
    """M8 without solver: no stale offer (the orchestrator raises), nothing offered above the floor of the auction."""
    for seed in range(150):
        led, r = history(seed)
        tr, plant = one_day(tmp_path, led, fcr=r.choice([0.0, 0.3]))
        floor = led.floor(at("08:59:59"))
        for b in range(6):
            room = min(floor[16 * b : 16 * b + 16])
            assert plant.sent[b] == 0 or plant.sent[b] + plant.y[b] <= room + 1e-9, seed
        assert final(tr)[0] in ("freeze", "escalate")
