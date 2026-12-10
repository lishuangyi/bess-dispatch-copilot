"""The world after the DA gate, simulated outside the agent: the auction result and the settlement statement.

This module plays the exchange and the settlement agent, not the duty agent. It may read full data (realised prices
of D, bess's own settlement of the reserve legs) because nothing it reads reaches a pre-gate snapshot: its output
arrives as events after the gate, and only the reconciliation node reads them. The reconciliation node recomputes
everything with its own ledger (copilot.nodes.reconciliation) and shares no code with this module.

  DA result    the frozen bid (net MW per slot; nothing on a NO_BID day) filled at the realised clearing prices,
               unless the scenario injects a partial fill or a wrong reported price
  settlement   day-ahead slots: awarded energy, delivered energy (less any injected shortfall), the clearing price
               and the cash (plus any injected error); reserve lines: the plan's FCR MW (share x P_VL) and accepted
               aFRR MW per block; capacity payments: bess's own figures for the plan when given (rl_fqi_daily),
               otherwise FCR share x P_VL x block price and aFRR MW x marginal price x 4 h; plus any injected delta

The statement reports what really happened: a DA result message that never arrived does not change the award.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import polars as pl
from bess.core import calendar as cal

from copilot.plan import Plan
from copilot.scenario import DaResultSpec, SettlementSpec, WindowSpec, resolve_time
from copilot.schemas import (
    DaAward,
    DaResultPayload,
    Event,
    ReserveLine,
    SettledSlot,
    SettlementPayload,
)
from copilot.snapshot import Sources, commitments_view, resolution_of

BLOCK_H = 4.0


def day_slots(day: dt.date, res: str) -> tuple[list[dt.datetime], float]:
    dt_h = cal.RESOLUTION_HOURS[res]
    return [cal.from_ms(int(t)) for t in cal.day_index(day, dt_h).astype("int64")], dt_h


def _windows(day: dt.date, specs: tuple[WindowSpec, ...], starts: list[dt.datetime], default: float) -> np.ndarray:
    out = np.full(len(starts), default, dtype=float)
    for w in specs:
        a, b = resolve_time(day, w.from_), resolve_time(day, w.until)
        for k, t in enumerate(starts):
            if a <= t < b:
                out[k] = w.value
    return out


def _bid(plan: Plan | None, n: int) -> np.ndarray:
    if plan is None:
        return np.zeros(n)
    return np.array([s.p_dis_mw - s.p_ch_mw for s in plan.slots], dtype=float)


def realised_prices(src: Sources, day: dt.date, res: str) -> np.ndarray:
    series = src.market.series(res)
    if not series.is_complete(day):
        raise ValueError(f"realised {res} prices of {day} are incomplete; cannot simulate the auction")
    return np.asarray(series.day_prices(day), dtype=float)


def awarded_mw(day: dt.date, spec: DaResultSpec, plan: Plan | None, src: Sources) -> np.ndarray:
    res = resolution_of(day, src.qh_start)
    starts, _ = day_slots(day, res)
    return _bid(plan, len(starts)) * _windows(day, spec.fill, starts, 1.0)


def da_result_event(day: dt.date, spec: DaResultSpec, plan: Plan | None, src: Sources, site_id: str) -> Event | None:
    if spec.omit:
        return None
    res = resolution_of(day, src.qh_start)
    starts, _ = day_slots(day, res)
    if plan is not None and [s.delivery_start_utc for s in plan.slots] != starts:
        raise ValueError("the frozen plan's slots differ from the day's slots")
    award = awarded_mw(day, spec, plan, src)
    price = realised_prices(src, day, res) + _windows(day, spec.price_error, starts, 0.0)
    awards = (
        ()
        if plan is None
        else tuple(
            DaAward(delivery_start_utc=t, net_mw=float(a), price_eur_mwh=float(p))
            for t, a, p in zip(starts, award, price, strict=True)
        )
    )
    return Event(
        source="exchange",
        dedupe_key=f"da-result-{day}",
        version=1,
        asset_id=site_id,
        available_at=resolve_time(day, spec.at),
        effective_at=cal.day_start_utc(day),
        effective_until=cal.day_end_utc(day),
        payload=DaResultPayload(delivery_day=day, resolution=res, awards=awards),  # type: ignore[arg-type]
    )


def settlement_event(
    day: dt.date,
    spec: SettlementSpec,
    da_spec: DaResultSpec,
    plan: Plan | None,
    src: Sources,
    p_vl_mw: float,
    site_id: str,
) -> Event | None:
    if spec.omit:
        return None
    res = resolution_of(day, src.qh_start)
    starts, dt_h = day_slots(day, res)
    award_mwh = awarded_mw(day, da_spec, plan, src) * dt_h
    short = _windows(day, spec.shortfall, starts, 0.0)
    delivered = np.sign(award_mwh) * np.maximum(np.abs(award_mwh) - short, 0.0)
    price = realised_prices(src, day, res)
    cash = price * award_mwh + _windows(day, spec.cash_error, starts, 0.0)
    da = (
        ()
        if plan is None
        else tuple(
            SettledSlot(
                delivery_start_utc=t,
                awarded_mwh=float(a),
                delivered_mwh=float(d),
                price_eur_mwh=float(p),
                cash_eur=float(c),
            )
            for t, a, d, p, c in zip(starts, award_mwh, delivered, price, cash, strict=True)
        )
    )
    com, _ = commitments_view(src, day, True, True)
    lines: list[ReserveLine] = []
    for c in com:
        for product, mw in (
            ("fcr", (c.fcr_share or 0.0) * p_vl_mw),
            ("afrr_pos", c.afrr_pos_mw or 0.0),
            ("afrr_neg", c.afrr_neg_mw or 0.0),
        ):
            if mw > 0:
                lines.append(ReserveLine(product=product, block=c.block, mw=float(mw)))  # type: ignore[arg-type]
    fcr_eur, afrr_eur = _capacity_pay(src, day, com, p_vl_mw)
    return Event(
        source="settlement_agent",
        dedupe_key=f"settlement-{day}",
        version=1,
        asset_id=site_id,
        available_at=resolve_time(day, spec.at),
        effective_at=cal.day_start_utc(day),
        effective_until=cal.day_end_utc(day),
        payload=SettlementPayload(
            delivery_day=day,
            da=da,
            reserves=tuple(lines),
            fcr_eur=fcr_eur + spec.fcr_eur_delta,
            afrr_eur=afrr_eur,
        ),
    )


def _capacity_pay(src: Sources, day: dt.date, com, p_vl_mw: float) -> tuple[float, float]:
    if src.statement is not None:
        rows = src.statement.filter(pl.col("day") == day)
        if rows.height == 1:
            return float(rows["fcr_eur"][0]), float(rows["afrr_eur"][0])
    fcr = src.fcr.filter(pl.col("day") == day).sort("block")
    fprice = dict(zip(fcr["block"].to_list(), fcr["price_eur_mw"].to_list(), strict=True))
    afrr = src.afrr.filter(pl.col("day") == day)
    marg = {(d, b): m for d, b, m in afrr.select("direction", "block", "marginal").rows()}
    fcr_eur = sum((c.fcr_share or 0.0) * p_vl_mw * fprice.get(c.block, 0.0) for c in com)
    afrr_eur = sum(
        BLOCK_H
        * (
            (c.afrr_pos_mw or 0.0) * marg.get(("POS", c.block), 0.0)
            + (c.afrr_neg_mw or 0.0) * marg.get(("NEG", c.block), 0.0)
        )
        for c in com
    )
    return float(fcr_eur), float(afrr_eur)
