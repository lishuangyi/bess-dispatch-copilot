"""The situation at the day-end decision for D (D-1 08:00 local), from gate-time information only.

Sources (all under $BESS_ARTIFACT_ROOT, read-only):
  forecasts     results/brain/inputs/forecasts.parquet of this project (scripts/brain_forecasts.py): hourly XGB
                forecasts of D (horizon 1) and D+1 (horizon 2) on bess's information cut at D-1 08:00
  prices        data/prices_hour.parquet: realised DA prices of days up to D-1 (published by D-2 13:00)
  features      results/three_market/rl/features.parquet: bess's gate-time state of the FQI layer (7-day means of
                the DA level, spread and volatility, aFRR capacity prices, FCR price)
  weather       data/weather/icon_seamless_previous_runs.parquet: ICON forecasts issued two days (D) and three days
                (D+1) before the target day, i.e. both issued by D-2; a baseline from the same lead over D-7..D-1
  calendar      German national public holidays
  experience    results/three_market/rl/grid: the planned settlement (DA at the realised price, FCR and aFRR
                capacity at their results) of bess's grid plan that starts and ends at each level, on the settled
                days D-2-k (k < EXPERIENCE_DAYS); every term is published by D-2 13:00
The day itself is kept for bookkeeping and never shown to the model (see brief.py).
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import Path

import holidays
import numpy as np
import polars as pl

from copilot.brain.valuation import Valuer

TZ = "Europe/Berlin"
WIND = ("bb", "he_th", "mv", "ni_e", "ni_nw", "nw", "off_baltic", "off_north_sea", "sh", "st")
SOLAR = ("bb_pv", "bw", "by_n", "by_s", "ni_pv", "nw_pv", "rp", "sn")
TEMP = ("berlin", "cologne", "frankfurt", "hamburg", "munich", "stuttgart")
DE_HOLIDAYS = holidays.country_holidays("DE", years=range(2018, 2031))
EXPERIENCE_DAYS = 28


@dataclass
class Weather:
    wind_ms: float | None
    solar_wm2: float | None
    temp_c: float | None


@dataclass
class Situation:
    day: dt.date  # bookkeeping only
    start_level: float
    weekday_d: str
    weekday_d1: str
    holiday_d: str | None
    holiday_d1: str | None
    month: str
    fc_d: np.ndarray
    fc_d1: np.ndarray
    yesterday: np.ndarray  # realised hourly prices of D-1
    week: list[tuple[float, float, float]]  # (mean, min, max) of D-7..D-1
    state: dict  # bess's FQI gate-time features
    weather_d: Weather
    weather_d1: Weather
    weather_base: Weather  # D-7..D-1, same lead as D
    mark: float  # EUR/MWh of stored energy: 7-day mean price x eta_dis
    options: list[dict] = field(default_factory=list)
    experience: dict = field(default_factory=dict)  # level -> {"d7": EUR/day, "d28": EUR/day} on settled days


class Inputs:
    """Everything loaded once; `situation(day, start_level)` cuts it at the decision time of `day`."""

    def __init__(self, root: Path, forecasts: Path, battery):
        self.b = battery
        self.valuer = Valuer(battery.p_max_mw, battery.e_max_mwh, battery.eta_ch, battery.eta_dis)
        f = pl.read_parquet(forecasts)
        self.fc = {
            (d, h): np.asarray(g.sort("hour")["forecast_eur_mwh"].to_list())
            for (d, h), g in f.group_by(["day", "horizon"])
        }
        p = pl.read_parquet(root / "data/prices_hour.parquet").with_columns(
            pl.col("ts_utc").dt.convert_time_zone(TZ).dt.date().alias("day")
        )
        self.prices = {d: np.asarray(g.sort("ts_utc")["price"].to_list()) for (d,), g in p.group_by(["day"])}
        feats = pl.read_parquet(root / "results/three_market/rl/features.parquet")
        self.state = {r["day"]: r for r in feats.iter_rows(named=True)}
        w = pl.read_parquet(root / "data/weather/icon_seamless_previous_runs.parquet").filter(
            pl.col("value").is_not_nan()
        )
        w = w.with_columns(pl.col("ts_utc").dt.convert_time_zone(TZ).dt.date().alias("day"))
        daily = w.group_by("day", "lead_days", "variable", "site").agg(pl.col("value").mean())
        agg = {}
        for var, sites in (("wind_speed_100m", WIND), ("shortwave_radiation", SOLAR), ("temperature_2m", TEMP)):
            sub = daily.filter((pl.col("variable") == var) & pl.col("site").is_in(sites))
            for d, lead, v in sub.group_by("day", "lead_days").agg(pl.col("value").mean()).iter_rows():
                agg[(var, lead, d)] = v
        self.weather = agg
        from copilot.brain.valuation import LEVELS

        g = root / "results/three_market/rl/grid"
        self.stay: dict = {}
        for i, lv in enumerate(LEVELS):
            d = pl.read_parquet(g / f"g{i}_{i}_daily.parquet")
            for day, v in d.select("day", pl.col("da_eur") + pl.col("fcr_eur") + pl.col("afrr_eur")).iter_rows():
                self.stay[(day, lv)] = v

    def _weather(self, d: dt.date, lead: int) -> Weather:
        g = self.weather.get
        return Weather(
            g(("wind_speed_100m", lead, d)), g(("shortwave_radiation", lead, d)), g(("temperature_2m", lead, d))
        )

    def _base(self, d: dt.date) -> Weather:
        days = [d - dt.timedelta(days=k) for k in range(1, 8)]

        def mean(var):
            v = [self.weather[(var, 2, x)] for x in days if (var, 2, x) in self.weather]
            return float(np.mean(v)) if v else None

        return Weather(mean("wind_speed_100m"), mean("shortwave_radiation"), mean("temperature_2m"))

    def experience(self, d: dt.date) -> dict:
        """Mean planned settlement per day of staying at each level, over the last 7 and 28 settled days."""
        from copilot.brain.valuation import LEVELS

        out = {}
        for lv in LEVELS:
            vals = [self.stay.get((d - dt.timedelta(days=2 + k), lv)) for k in range(EXPERIENCE_DAYS)]
            v7 = [v for v in vals[:7] if v is not None]
            v28 = [v for v in vals if v is not None]
            out[lv] = {"d7": float(np.mean(v7)) if v7 else None, "d28": float(np.mean(v28)) if v28 else None}
        return out

    def available(self, d: dt.date) -> bool:
        y = d - dt.timedelta(days=1)
        return (d, 1) in self.fc and (d, 2) in self.fc and y in self.prices and d in self.state

    def situation(self, d: dt.date, start_level: float) -> Situation:
        week = []
        for k in range(1, 8):
            x = self.prices.get(d - dt.timedelta(days=k))
            if x is not None:
                week.append((float(x.mean()), float(x.min()), float(x.max())))
        mark = math.fsum(m for m, _, _ in week) / len(week) * self.b.eta_dis
        d1 = d + dt.timedelta(days=1)
        s = Situation(
            day=d,
            start_level=start_level,
            weekday_d=d.strftime("%A"),
            weekday_d1=d1.strftime("%A"),
            holiday_d=DE_HOLIDAYS.get(d),
            holiday_d1=DE_HOLIDAYS.get(d1),
            month=d.strftime("%B"),
            fc_d=self.fc[(d, 1)],
            fc_d1=self.fc[(d, 2)],
            yesterday=self.prices[d - dt.timedelta(days=1)],
            week=week,
            state=self.state[d],
            weather_d=self._weather(d, 2),
            weather_d1=self._weather(d1, 3),
            weather_base=self._base(d),
            mark=mark,
        )
        s.options = self.valuer.options(s.fc_d, s.fc_d1, start_level, mark)
        s.experience = self.experience(d)
        return s
