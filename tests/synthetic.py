"""Synthetic market data for tests: real bess MarketData objects built from generated prices, so the tests exercise
bess's own information cut (known_at) without any download."""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
from bess.core import calendar as cal
from bess.input.fcr import block_of_steps
from bess.input.prices import MarketData, PriceSeries, last_published_day

from copilot.settings import Release
from copilot.snapshot import Sources

QH_START = dt.date(2025, 10, 1)
FIRST = dt.date(2026, 1, 1)
LAST = dt.date(2026, 11, 30)


def price_frames(first=FIRST, last=LAST, seed=0, override: dict | None = None) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Hourly and 15-min price frames (ts_utc, price). `override` maps a day to a constant price for that day."""
    rng = np.random.default_rng(seed)
    out = {}
    for res, dt_h in (("hour", 1.0), ("quarterhour", 0.25)):
        ts, px = [], []
        for d in cal.daterange(first, last):
            idx = cal.day_index(d, dt_h)
            base = 80 + 30 * np.sin(np.arange(len(idx)) * 2 * np.pi / len(idx)) + rng.normal(0, 5, len(idx))
            if override and d in override:
                base = np.full(len(idx), float(override[d]))
            ts.append(idx.astype("int64"))
            px.append(base)
        out[res] = pl.DataFrame(
            {"ts_utc": pl.Series(np.concatenate(ts)).cast(pl.Datetime("ms", "UTC")), "price": np.concatenate(px)}
        )
    return out["hour"], out["quarterhour"]


def market(**kw) -> MarketData:
    h, q = price_frames(**kw)
    return MarketData(PriceSeries.from_frame(h, 1.0), PriceSeries.from_frame(q, 0.25))


class LagForecaster:
    """Stand-in for the XGB gate forecaster: the D-1 hourly profile, with bess's own look-ahead guard and a hard
    failure when a lag day is missing (as the real forecaster does)."""

    def __init__(self, bias: float = 0.0, horizon: int = 1):
        self.calls: list[tuple[dt.date, dt.datetime | None]] = []
        self.bias, self.horizon = bias, horizon  # horizon 2: also forecasts from D-2 (as XGB's second model)

    def predict(self, day, info: MarketData, resolution: str) -> np.ndarray:
        from bess.forecasting.base import check_information

        check_information(day, info)
        self.calls.append((day, info.latest_timestamp()))
        prev = day - dt.timedelta(days=1)
        if not info.hour.is_complete(prev) and self.horizon >= 2:
            prev = day - dt.timedelta(days=2)
        if not info.hour.is_complete(prev):
            raise RuntimeError(f"lag day {prev} incomplete")
        hourly = info.hour.day_prices(prev)
        n = cal.expected_steps(day, cal.RESOLUTION_HOURS[resolution])
        per = 1 if resolution == "hour" else 4
        vals = np.repeat(hourly, per)
        return np.resize(vals, n) + self.bias


def reserve_frames(days) -> tuple[pl.DataFrame, pl.DataFrame]:
    fcr = pl.DataFrame(
        [{"day": d, "block": b, "price_eur_mw": 10.0 + b} for d in days for b in range(6)],
        schema={"day": pl.Date, "block": pl.Int8, "price_eur_mw": pl.Float64},
    )
    afrr = pl.DataFrame(
        [
            {"day": d, "direction": di, "block": b, "min": 1.0, "avg": 5.0 + b, "marginal": 9.0 + b}
            for d in days
            for di in ("NEG", "POS")
            for b in range(6)
        ],
        schema={
            "day": pl.Date,
            "direction": pl.String,
            "block": pl.Int8,
            "min": pl.Float64,
            "avg": pl.Float64,
            "marginal": pl.Float64,
        },
    )
    return fcr, afrr


def plan_frame(days, leaky: bool = True) -> pl.DataFrame:
    """A candidate plan. With `leaky`, it also carries stage-two and settlement columns that must never be read."""
    rows = []
    for d in days:
        blocks = block_of_steps(d, 0.25)
        for q, b in enumerate(blocks):
            r = {
                "day": d,
                "q": q,
                "fcr_share": 0.8 if b in (0, 5) else 0.0,
                "afrr_pos_mw": 0.2 if b == 3 else 0.0,
                "afrr_neg_mw": 0.1 * (b == 2),
                "e_start_day": 1.0,
                "e_end_day": 1.4,
            }
            if leaky:
                r |= {"p_plan_mw": 0.5, "e_plan": 1.0, "fcr_eur_q": 3.0, "realised_eur_mwh": 999.0}
            rows.append(r)
    return pl.DataFrame(rows)


def sources(
    days=(dt.date(2026, 3, 10),),
    market_data: MarketData | None = None,
    forecaster=None,
    plan: pl.DataFrame | None = None,
    **kw,
) -> Sources:
    fcr, afrr = reserve_frames(days)
    fc = forecaster or LagForecaster()
    return Sources(
        market=market_data or market(),
        make_forecaster=lambda: fc,
        forecaster_id="synthetic-lag1",
        qh_start=QH_START,
        fcr=fcr,
        afrr=afrr,
        plan=plan if plan is not None else plan_frame(days),
        **kw,
    )


def issue_event(day: dt.date, at: dt.datetime, run_at: dt.datetime | None = None, version: int = 1, **kw):
    from copilot.schemas import Event, ForecastIssuedPayload

    return Event(
        source="forecast_job",
        dedupe_key=f"xgb-{day}",
        version=version,
        available_at=at,
        effective_at=cal.day_start_utc(day),
        effective_until=cal.day_end_utc(day),
        payload=ForecastIssuedPayload(delivery_day=day, run_at=run_at or at, **kw),
    )


def berlin(day: dt.date, hhmm: str) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return dt.datetime.combine(day, dt.time(h, m), tzinfo=cal.ZONE)


RELEASE = Release()
__all__ = ["RELEASE", "berlin", "last_published_day", "market", "plan_frame", "sources", "LagForecaster"]
