"""The day-end brain: the option tool, the brief (no dates), the decision loop and its fallbacks."""

import datetime as dt
import re

import numpy as np
import pytest

from copilot.brain import policy as pol
from copilot.brain.brief import SCHEMA, SYSTEM, render
from copilot.brain.situation import Situation, Weather
from copilot.brain.valuation import LEVELS, Valuer

V = Valuer(1.0, 2.0, 0.95, 0.95)


def test_the_option_tool_buys_low_and_sells_high_within_the_battery_limits():
    flat = np.full(24, 50.0)
    assert V.value(flat, 1.0, 1.0) == pytest.approx(0.0)
    spread = np.array([0.0] * 12 + [100.0] * 12)
    # charge 1 MW for 2 h (1.9 MWh stored would exceed 2.0 from 1.0: at most 1.0 MWh more), sell it all later
    v = V.value(spread, 1.0, 1.0)
    assert v > 0
    assert V.value(spread, 0.0, 2.0) < V.value(spread, 2.0, 0.0)  # ending full costs, ending empty earns


def test_the_option_table_has_every_level_and_its_total():
    fc = np.array([20.0] * 6 + [120.0] * 4 + [10.0] * 6 + [150.0] * 5 + [80.0] * 3)
    opts = V.options(fc, fc, 1.0, 60.0)
    assert [o["level"] for o in opts] == list(LEVELS)
    assert all(o["total_eur"] == pytest.approx(o["d_eur"] + o["d1_eur"]) for o in opts)


def situation(**kw) -> Situation:
    fc = np.linspace(20, 120, 24)
    w = Weather(6.0, 150.0, 10.0)
    base = dict(
        day=dt.date(2026, 7, 14),
        start_level=1.0,
        weekday_d="Tuesday",
        weekday_d1="Wednesday",
        holiday_d=None,
        holiday_d1=None,
        month="July",
        fc_d=fc,
        fc_d1=fc,
        yesterday=fc,
        week=[(70.0, 10.0, 130.0)] * 7,
        state={"afrr_pos": 10.0, "afrr_neg": None, "fcr": 60.0},
        weather_d=w,
        weather_d1=w,
        weather_base=w,
        mark=66.5,
        options=V.options(fc, fc, 1.0, 66.5),
        experience={lv: {"d7": 400.0 + 10 * k, "d28": None if k == 0 else 390.0 + k} for k, lv in enumerate(LEVELS)},
    )
    return Situation(**(base | kw))


@pytest.mark.parametrize("kind", ["full", "table"])
def test_no_date_or_year_reaches_the_model(kind):
    text = SYSTEM + render(situation(), kind)
    assert not re.search(r"\b(19|20)\d\d\b", text), "a year in the brief"
    for form in ("2026-07-14", "14.07", "14 July", "July 14", "07-14", "14/07", "7/14"):
        assert form not in text, f"the date ({form}) in the brief"
    assert "Tuesday" in text if kind == "full" else "Tuesday" not in text


def test_the_table_brief_has_no_situation():
    text = render(situation(), "table")
    for word in ("Calendar", "Weather", "forecast (EUR/MWh)", "Reserve"):
        assert word not in text
    assert "Experience on recent settled days" in text and "Option values" in text


def test_rules_read_the_tools():
    s = situation()
    assert pol.Lookahead().choose(s).level == max(s.options, key=lambda o: o["total_eur"])["level"]
    assert pol.Adaptive("d7").choose(s).level == LEVELS[-1]
    assert pol.Adaptive("d28").choose(s).level == LEVELS[-1]


class FakeClient:
    method = "fake"

    def __init__(self, content):
        self.content = content

        class M:
            name, seed, backend = "fake", 0, "llamacpp"

        self.m = M()

    def call(self, path, body, prompt):
        assert body["response_format"]["json_schema"]["schema"] == SCHEMA
        return {"reply": {"choices": [{"message": {"content": self.content}}]}, "latency_s": 0.1}, "k", True


def test_a_model_reply_outside_the_levels_falls_back():
    ok = pol.Model(FakeClient('{"situation": "s", "reasoning": "r", "end_level_mwh": 0.3}'), "full")
    assert ok.choose(situation()).level == 0.3
    bad = pol.Model(FakeClient('{"situation": "s", "reasoning": "r", "end_level_mwh": 0.5}'), "full")
    d = bad.choose(situation())
    assert d.level == pol.FALLBACK and "error" in d.info


class Inputs:
    """Two days, the second without inputs."""

    def available(self, d):
        return d == dt.date(2026, 7, 1)

    def situation(self, d, level):
        return situation(day=d, start_level=level)


def test_the_loop_chains_days_and_falls_back_on_missing_inputs_and_infeasible_pairs():
    days = {dt.date(2026, 7, 1), dt.date(2026, 7, 2)}
    grids = {(a, b): set(days) for a in LEVELS for b in LEVELS}
    acts = pol.run(pol.Adaptive("d7"), Inputs(), dt.date(2026, 7, 1), dt.date(2026, 7, 2), grids, None)
    assert acts["end_level_mwh"].to_list() == [LEVELS[-1], 1.0]
    assert acts["fallback"].to_list() == [None, "inputs"]
    grids[(1.0, LEVELS[-1])] = set()
    acts = pol.run(pol.Adaptive("d7"), Inputs(), dt.date(2026, 7, 1), dt.date(2026, 7, 1), grids, None)
    assert acts["end_level_mwh"].to_list() == [1.0] and acts["fallback"].to_list() == ["infeasible"]


def test_clock_change_days_use_wall_clock_hours():
    from copilot.brain.brief import _blocks, wall_hours

    assert list(wall_hours(23))[:4] == [0, 1, 3, 4] and len(wall_hours(23)) == 23
    assert list(wall_hours(25))[:5] == [0, 1, 2, 2, 3] and wall_hours(25)[-1] == 23
    x = np.arange(25, dtype=float)  # the most expensive slot is the last: 23:00
    assert "highest 24 at hour 23" in _blocks(x)
    assert "late 21-24 23" in _blocks(x)  # slots 22..24 are 21:00..23:00


def test_the_control_keeps_the_anchor_unless_a_near_equal_neighbour_has_a_clear_edge():
    exp = {lv: {"d7": None, "d28": 500.0} for lv in LEVELS}
    exp[0.30] = {"d7": None, "d28": 520.0}  # anchor
    exp[0.15] = {"d7": None, "d28": 515.0}  # within the band
    exp[0.60] = {"d7": None, "d28": 505.0}  # outside it
    opts = [{"level": lv, "d_eur": 0.0, "d1_eur": 0.0, "total_eur": 100.0} for lv in LEVELS]
    s = situation(experience=exp, options=opts)
    assert pol.AnchorCarry().choose(s).level == 0.30
    opts[0]["total_eur"] = 109.0  # 0.15: edge below 10
    assert pol.AnchorCarry().choose(situation(experience=exp, options=opts)).level == 0.30
    opts[0]["total_eur"] = 111.0
    assert pol.AnchorCarry().choose(situation(experience=exp, options=opts)).level == 0.15
    opts[2]["total_eur"] = 500.0  # 0.60 has a big edge but is outside the band
    assert pol.AnchorCarry().choose(situation(experience=exp, options=opts)).level == 0.15
