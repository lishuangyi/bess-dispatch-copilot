"""The situation brief the model reads, and the system prompt. No date or year appears in either (a model that
knows a date could recall the prices of that date); weekdays, the month name and holiday names do.

Two briefs, for the ablation:
  full   calendar, recent prices, forecasts of D and D+1, weather, reserve markets, the option values and the
         experience table
  table  only the start level, the option values and the experience table (the numbers a rule would use, no
         situation)
"""

from __future__ import annotations

import numpy as np

from copilot.brain.situation import Situation, Weather
from copilot.brain.valuation import LEVELS

PROMPT_VERSION = "brain_dayend/3"

BLOCKS = (
    ("night 00-06", 0, 6),
    ("morning 06-10", 6, 10),
    ("midday 10-16", 10, 16),
    ("evening 16-21", 16, 21),
    ("late 21-24", 21, 24),
)

SYSTEM = f"""You are the brain of a battery trading agent in the German power market. The battery has 1.0 MW and \
2.0 MWh, 95 % charge and 95 % discharge efficiency. It earns money by buying energy when the day-ahead price is low \
and selling it when it is high, and by selling FCR and aFRR reserve capacity, which keeps part of its power and \
energy reserved.

Every day you make one decision for the next delivery day D: how much energy the battery holds at the end of D, \
i.e. carries over midnight into D+1. An optimiser then plans every quarter hour of D to reach that level; you do \
not plan the hours. Holding energy at the end of D is worth it when D+1 offers a better use for it (high prices in \
the night or morning of D+1, before the battery could refill cheaply) than selling it in the evening of D; ending \
low is right when D+1 will offer cheap energy early (for example a windy night, a weekend or holiday morning, a \
sunny midday) and D's evening pays well. Energy carried also costs the efficiency losses.

You receive a situation brief written at D-1 08:00. Understand what is happening on D and D+1 and why prices should \
behave as they do: weekdays versus weekends and holidays, wind and sun, temperature, the recent price regime, the \
reserve markets. The price forecasts come from a statistical model of past prices only: it knows the calendar but \
not the weather, and it is often wrong on unusual days.

Two tools help you. The option table values each choice on those forecasts with a simplified energy-only \
optimiser; it ignores the reserve commitments, which need stored energy in both directions, so it tends to favour \
the lowest level too often. The experience table shows what the real plans earned per day, on recent settled \
days, when the battery started and ended every day at the same level: it tells you which levels pay in the \
current market regime, but not what is special about D and D+1.

How to decide:
1. Regime. In the experience table, every level within about 10 EUR/day of the best (last 28 days) is a reasonable \
choice; smaller differences are noise.
2. What is special about D and D+1. A cheap D+1 (weekend, holiday, windy night, sunny midday) means the battery \
can refill cheaply on D+1, so sell on D and choose the low end of the reasonable range. Expensive D+1 night and \
morning with no cheap hours before its evening peak, after a cheap D evening, argue for the high end.
3. Leave the reasonable range only for a clear reason that you name.

Answer in JSON: "situation" (what is going on, in at most three sentences), "reasoning" (why your level, at most \
three sentences) and "end_level_mwh", one of {", ".join(f"{x:.2f}" for x in LEVELS)}."""

SCHEMA = {
    "type": "object",
    "properties": {
        "situation": {"type": "string", "maxLength": 600},
        "reasoning": {"type": "string", "maxLength": 600},
        "end_level_mwh": {"type": "number", "enum": list(LEVELS)},
    },
    "required": ["situation", "reasoning", "end_level_mwh"],
    "additionalProperties": False,
}


def wall_hours(n: int) -> np.ndarray:
    """Local wall-clock hour of each hourly slot of a German delivery day: 23 slots skip 02 (end of March), 25
    slots repeat 02 (end of October)."""
    h = np.arange(24)
    if n == 23:
        return np.delete(h, 2)
    if n == 25:
        return np.insert(h, 3, 2)
    if n != 24:
        raise ValueError(f"{n} hourly slots")
    return h


def _within(x: np.ndarray, a: int, b: int) -> np.ndarray:
    h = wall_hours(len(x))
    return x[(h >= a) & (h < b)]


def _blocks(x: np.ndarray) -> str:
    h = wall_hours(len(x))
    parts = [f"{name} {_within(x, a, b).mean():.0f}" for name, a, b in BLOCKS]
    lo, hi = int(np.argmin(x)), int(np.argmax(x))
    return f"{'; '.join(parts)}; lowest {x[lo]:.0f} at hour {h[lo]}, highest {x[hi]:.0f} at hour {h[hi]}"


def _cmp(v: float | None, base: float | None, unit: str, fmt: str = ".1f") -> str:
    if v is None:
        return "n/a"
    s = f"{v:{fmt}} {unit}"
    return s if base is None else f"{s} (last week {base:{fmt}})"


def _weather(w: Weather, base: Weather) -> str:
    return (
        f"wind at 100 m {_cmp(w.wind_ms, base.wind_ms, 'm/s')}, solar radiation "
        f"{_cmp(w.solar_wm2, base.solar_wm2, 'W/m2', '.0f')}, temperature {_cmp(w.temp_c, base.temp_c, 'C')}"
    )


def _options(s: Situation) -> str:
    rows = [
        "end level MWh | D cash | best D+1 cash from that level (energy left at its end at "
        f"{s.mark:.0f} EUR/MWh) | total"
    ]
    best = max(o["total_eur"] for o in s.options)
    for o in s.options:
        mark = "  <- highest" if o["total_eur"] == best else ""
        rows.append(f"{o['level']:.2f} | {o['d_eur']:.0f} | {o['d1_eur']:.0f} | {o['total_eur']:.0f}{mark}")
    return "\n".join(rows)


def _n(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.1f}"


def _experience(s: Situation) -> str:
    rows = [
        "level MWh | last 7 days | last 28 days | 28 days vs the best "
        "(EUR/day, real plans, ending every day at that level)"
    ]
    v28 = [e["d28"] for e in s.experience.values() if e["d28"] is not None]
    best = max(v28) if v28 else None
    for lv, e in s.experience.items():
        gap = "n/a" if best is None or e["d28"] is None else f"{e['d28'] - best:+.0f}"
        rows.append(f"{lv:.2f} | {_n0(e['d7'])} | {_n0(e['d28'])} | {gap}")
    return "\n".join(rows)


def _carry(s: Situation) -> str:
    """The comparison that decides most days: D's evening against D+1's early hours, on the forecasts."""
    ev = _within(s.fc_d, 16, 24)
    early = _within(s.fc_d1, 0, 12)
    lo = int(np.argmin(s.fc_d1))
    return (
        f"Carry-over check on the forecasts: D after 16:00 mean {ev.mean():.0f}, highest {ev.max():.0f}; "
        f"D+1 before 12:00 mean {early.mean():.0f}, highest {early.max():.0f}; "
        f"D+1 lowest {s.fc_d1[lo]:.0f} at hour {wall_hours(len(s.fc_d1))[lo]}."
    )


def _n0(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0f}"


def _day(name: str, weekday: str, holiday: str | None) -> str:
    return f"{name} is a {weekday}" + (f" and a German public holiday ({holiday})" if holiday else "")


def render(s: Situation, kind: str) -> str:
    start = f"The battery starts D with {s.start_level:.2f} MWh stored (your previous decision)."
    opts = "Option values on the forecasts (EUR, approximate):\n" + _options(s)
    opts += "\n\nExperience on recent settled days:\n" + _experience(s)
    if kind == "table":
        return f"{start}\n\n{opts}\n\nChoose the end level of D."
    if kind != "full":
        raise ValueError(kind)
    week_mean = np.mean([m for m, _, _ in s.week])
    week_spread = np.mean([hi - lo for _, lo, hi in s.week])
    st = s.state
    return "\n".join(
        [
            start,
            "",
            f"Calendar: {_day('D', s.weekday_d, s.holiday_d)}; {_day('D+1', s.weekday_d1, s.holiday_d1)}. "
            f"Month: {s.month}.",
            "",
            "Day-ahead prices known so far (EUR/MWh, local hours):",
            f"- yesterday (D-1): {_blocks(s.yesterday)}",
            f"- last 7 days: mean {week_mean:.0f}, mean daily max-min spread {week_spread:.0f}",
            "",
            "Statistical price forecast (EUR/MWh):",
            f"- D: {_blocks(s.fc_d)}",
            f"- D+1: {_blocks(s.fc_d1)}",
            _carry(s),
            "",
            "Weather forecast, German averages (daily means):",
            f"- D: {_weather(s.weather_d, s.weather_base)}",
            f"- D+1: {_weather(s.weather_d1, s.weather_base)}",
            "",
            f"Reserve capacity prices, 7-day means: aFRR up {_n(st['afrr_pos'])}, aFRR down {_n(st['afrr_neg'])}, "
            f"FCR {_n(st['fcr'])} EUR/MW per hour.",
            "",
            opts,
            "",
            "Assess the situation and choose the end level of D.",
        ]
    )
