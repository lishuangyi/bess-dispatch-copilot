"""As-of snapshots: what the agent may see about delivery day D at the instant `as_of` before the DA gate.

The replay clock injects `as_of`; nothing here reads the wall clock. Each input is cut at its own release time:

  DA prices      bess MarketData.known_at(as_of, publication): only delivery days published by `as_of` (D-1 13:00
                 for D under bess's conservative rule). Target-day prices are never in a pre-gate snapshot.
  XGB forecast   the bess gate forecaster run on exactly that information set (not forecast_day(), which fixes
                 the cut at 12:00 and attaches realised prices).
  FCR results    D's six block prices, from the configured release time (nominal D-1 08:30).
  aFRR results   D's capacity prices per direction and block, from D-1 10:00 (bess planning assumption).
  commitments    the bess candidate plan's FCR share (frozen at FCR results) and accepted aFRR MW (at aFRR results).
  events         notices and operator forms whose available_at <= as_of, latest version of each fact.

Only whitelisted fields leave this module: the snapshot types forbid extra fields, so stage-two schedules, SoC
paths, realised DA prices, cash and activation never enter a pre-gate view.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

import numpy as np
import polars as pl
from bess.core import calendar as cal
from bess.input.fcr import block_of_steps
from bess.input.prices import MarketData, PriceSeries, last_published_day
from pydantic import Field

from copilot.events import EventStore
from copilot.hashing import sha256_frame, sha256_obj
from copilot.schemas import Event, Frozen, InputRef, SnapshotManifest, UtcDatetime
from copilot.settings import Release

N_BLOCKS = 6
PLAN_COLUMNS = ("day", "q", "fcr_share", "afrr_pos_mw", "afrr_neg_mw")
FCR_COLUMNS = ("day", "block", "price_eur_mw")
AFRR_COLUMNS = ("day", "direction", "block", "min", "avg", "marginal")


class LookAheadError(RuntimeError):
    """An input carried information from after `as_of`."""


class Stage(StrEnum):
    PRE_FCR_GATE = "pre_fcr_gate"
    PRE_AFRR_GATE = "pre_afrr_gate"
    PRE_DA_GATE = "pre_da_gate"


class Forecaster(Protocol):
    def predict(self, day, info: MarketData, resolution: str) -> np.ndarray: ...


@dataclass(frozen=True)
class Sources:
    """Full inputs, before any cut. `market` holds every cached price; the snapshot decides what is visible."""

    market: MarketData
    make_forecaster: Callable[[], Forecaster]  # a fresh instance per snapshot: wrappers may cache fitted state
    forecaster_id: str
    qh_start: dt.date
    fcr: pl.DataFrame  # FCR_COLUMNS, first tender, complete days
    afrr: pl.DataFrame  # AFRR_COLUMNS
    plan: pl.DataFrame  # PLAN_COLUMNS of the candidate plan


# --------------------------------------------------------------------------- release rules


@dataclass(frozen=True)
class ReleaseRules:
    release: Release

    def da_gate(self, day: dt.date) -> dt.datetime:
        return cal.gate_closure_utc(day, self.release.da_gate_local)

    def fcr_gate(self, day: dt.date) -> dt.datetime:
        return cal.gate_closure_utc(day, self.release.fcr_gate_local)

    def afrr_gate(self, day: dt.date) -> dt.datetime:
        return cal.gate_closure_utc(day, self.release.afrr_gate_local)

    def fcr_results(self, day: dt.date) -> dt.datetime:
        return cal.gate_closure_utc(day, self.release.fcr_results_local)

    def afrr_results(self, day: dt.date) -> dt.datetime:
        return cal.gate_closure_utc(day, self.release.afrr_results_local)

    def stage(self, day: dt.date, as_of: dt.datetime) -> Stage:
        if as_of > self.da_gate(day):
            raise ValueError(f"as_of {as_of} is after the DA gate of {day}; pre-gate snapshots only")
        if as_of < self.fcr_gate(day):
            return Stage.PRE_FCR_GATE
        if as_of < self.afrr_gate(day):
            return Stage.PRE_AFRR_GATE
        return Stage.PRE_DA_GATE


# --------------------------------------------------------------------------- whitelisted views


class ForecastRow(Frozen):
    delivery_start_utc: UtcDatetime
    forecast_eur_mwh: float


class ForecastView(Frozen):
    status: Literal["ok", "unavailable"]
    reason: str | None = None
    resolution: Literal["hour", "quarterhour"]
    model_id: str
    last_published_day: dt.date
    info_cutoff_utc: UtcDatetime  # end of the last published delivery day
    rows: tuple[ForecastRow, ...] = ()


class FcrBlock(Frozen):
    block: int = Field(ge=0, lt=N_BLOCKS)
    price_eur_mw: float  # EUR per MW per 4-hour block


class AfrrBlock(Frozen):
    block: int = Field(ge=0, lt=N_BLOCKS)
    direction: Literal["POS", "NEG"]
    min_eur_mw_h: float
    avg_eur_mw_h: float
    marginal_eur_mw_h: float


class ReserveResults(Frozen):
    market: Literal["fcr", "afrr"]
    status: Literal["pending", "released", "missing"]
    release_at: UtcDatetime
    fcr: tuple[FcrBlock, ...] = ()
    afrr: tuple[AfrrBlock, ...] = ()


class BlockCommitment(Frozen):
    block: int = Field(ge=0, lt=N_BLOCKS)
    fcr_share: float | None = Field(default=None, ge=0, le=1)  # share of the rated power, None until released
    afrr_pos_mw: float | None = Field(default=None, ge=0)
    afrr_neg_mw: float | None = Field(default=None, ge=0)


class VisibleEvent(Frozen):
    event_id: str
    event: Event


class SnapshotContent(Frozen):
    site_id: str
    delivery_day: dt.date
    as_of: UtcDatetime
    stage: Stage
    forecast: ForecastView
    fcr_results: ReserveResults
    afrr_results: ReserveResults
    commitments: tuple[BlockCommitment, ...]
    events: tuple[VisibleEvent, ...]


class Snapshot(Frozen):
    content: SnapshotContent
    manifest: SnapshotManifest

    @property
    def sha256(self) -> str:
        return self.manifest.content_sha256


# --------------------------------------------------------------------------- builders


def _series_sha(s: PriceSeries) -> str:
    h = hashlib.sha256()
    h.update(np.int64(s.t0_ms).tobytes())
    h.update(np.int64(s.step_ms).tobytes())
    h.update(np.ascontiguousarray(s.price, dtype="<f8").tobytes())
    return h.hexdigest()


def info_at(market: MarketData, as_of: dt.datetime, publication_local: str) -> MarketData:
    """bess's information set at `as_of`, with an independent check that nothing later slipped in."""
    info = market.known_at(as_of, publication_local)
    last_day = last_published_day(as_of, publication_local)
    if cal.publication_utc(last_day, publication_local) > as_of:
        raise LookAheadError(f"day {last_day} is not published at {as_of}")
    latest = info.latest_timestamp()
    if latest is not None and latest >= cal.day_end_utc(last_day):
        raise LookAheadError(f"information set reaches {latest}, after the last published day {last_day}")
    return info


def forecast_view(
    src: Sources, day: dt.date, as_of: dt.datetime, publication_local: str
) -> tuple[ForecastView, InputRef]:
    info = info_at(src.market, as_of, publication_local)
    last_day = last_published_day(as_of, publication_local)
    cutoff = cal.day_end_utc(last_day)
    res = "quarterhour" if day >= src.qh_start else "hour"
    ref = InputRef(
        name="da_prices",
        cutoff_utc=cutoff,
        sha256=sha256_obj([_series_sha(info.hour), _series_sha(info.quarterhour)]),
        detail={"publication_local": publication_local, "last_published_day": str(last_day)},
    )
    base = dict(resolution=res, model_id=src.forecaster_id, last_published_day=last_day, info_cutoff_utc=cutoff)
    if cutoff > cal.day_start_utc(day):
        raise LookAheadError(f"prices of {day} are already published at {as_of}; this is not a pre-gate instant")
    try:
        yhat = np.asarray(src.make_forecaster().predict(day, info, res), dtype=float)
    except RuntimeError as e:  # missing lag days or no fold for the decision year: never filled in
        return ForecastView(status="unavailable", reason=str(e)[:300], **base), ref
    ts = cal.day_index(day, cal.RESOLUTION_HOURS[res]).astype("int64")
    if len(yhat) != len(ts) or not np.all(np.isfinite(yhat)):
        return ForecastView(
            status="unavailable", reason="forecast has the wrong length or non-finite values", **base
        ), ref
    rows = tuple(
        ForecastRow(delivery_start_utc=cal.from_ms(int(t)), forecast_eur_mwh=float(v))
        for t, v in zip(ts, yhat, strict=True)
    )
    return ForecastView(status="ok", rows=rows, **base), ref


def _project(df: pl.DataFrame, cols: tuple[str, ...], name: str) -> pl.DataFrame:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"{name}: missing columns {missing}")
    return df.select(cols)


def fcr_view(src: Sources, day: dt.date, as_of: dt.datetime, rules: ReleaseRules) -> tuple[ReserveResults, InputRef]:
    at = rules.fcr_results(day)
    rows = _project(src.fcr, FCR_COLUMNS, "fcr").filter(pl.col("day") == day).sort("block")
    if as_of < at:
        return ReserveResults(market="fcr", status="pending", release_at=at), InputRef(
            name="fcr_results", released_at=None
        )
    ref = InputRef(name="fcr_results", released_at=at, sha256=sha256_frame(rows))
    if rows.height != N_BLOCKS or rows["price_eur_mw"].null_count():
        return ReserveResults(market="fcr", status="missing", release_at=at), ref
    blocks = tuple(
        FcrBlock(block=int(b), price_eur_mw=float(p)) for b, p in rows.select("block", "price_eur_mw").rows()
    )
    return ReserveResults(market="fcr", status="released", release_at=at, fcr=blocks), ref


def afrr_view(src: Sources, day: dt.date, as_of: dt.datetime, rules: ReleaseRules) -> tuple[ReserveResults, InputRef]:
    at = rules.afrr_results(day)
    rows = _project(src.afrr, AFRR_COLUMNS, "afrr").filter(pl.col("day") == day).sort("direction", "block")
    if as_of < at:
        return ReserveResults(market="afrr", status="pending", release_at=at), InputRef(name="afrr_results")
    ref = InputRef(name="afrr_results", released_at=at, sha256=sha256_frame(rows))
    if rows.height != 2 * N_BLOCKS:
        return ReserveResults(market="afrr", status="missing", release_at=at), ref
    blocks = tuple(
        AfrrBlock(
            block=int(b), direction=d, min_eur_mw_h=float(mn), avg_eur_mw_h=float(av), marginal_eur_mw_h=float(mg)
        )
        for _, d, b, mn, av, mg in rows.rows()
    )
    return ReserveResults(market="afrr", status="released", release_at=at, afrr=blocks), ref


def commitments_view(
    src: Sources, day: dt.date, as_of: dt.datetime, rules: ReleaseRules
) -> tuple[tuple[BlockCommitment, ...], InputRef]:
    """Per-block commitments of the candidate plan, each revealed when the result that fixes it is released."""
    plan = _project(src.plan, PLAN_COLUMNS, "plan").filter(pl.col("day") == day).sort("q")
    blocks = block_of_steps(day, 0.25)
    show_fcr, show_afrr = as_of >= rules.fcr_results(day), as_of >= rules.afrr_results(day)
    if not (show_fcr or show_afrr):
        return tuple(BlockCommitment(block=b) for b in range(N_BLOCKS)), InputRef(name="plan_commitments")
    if plan.height != len(blocks) or plan["q"].to_list() != list(range(len(blocks))):
        raise ValueError(f"plan for {day} has {plan.height} quarter hours, expected {len(blocks)}")
    plan = plan.with_columns(pl.Series("block", blocks))
    per_block = (
        plan.group_by("block")
        .agg(
            *[pl.col(c).n_unique().alias(f"n_{c}") for c in PLAN_COLUMNS[2:]],
            *[pl.col(c).first() for c in PLAN_COLUMNS[2:]],
        )
        .sort("block")
    )
    if any(per_block[f"n_{c}"].max() > 1 for c in PLAN_COLUMNS[2:]):
        raise ValueError(f"plan for {day}: a commitment changes inside a block")
    out = tuple(
        BlockCommitment(
            block=int(r["block"]),
            fcr_share=float(r["fcr_share"]) if show_fcr else None,
            afrr_pos_mw=float(r["afrr_pos_mw"]) if show_afrr else None,
            afrr_neg_mw=float(r["afrr_neg_mw"]) if show_afrr else None,
        )
        for r in per_block.iter_rows(named=True)
    )
    shown = [c for c, on in (("fcr_share", show_fcr), ("afrr_pos_mw", show_afrr), ("afrr_neg_mw", show_afrr)) if on]
    ref = InputRef(name="plan_commitments", sha256=sha256_frame(plan.select("q", *shown)), detail={"fields": shown})
    return out, ref


def build_snapshot(
    *,
    site_id: str,
    day: dt.date,
    as_of: dt.datetime,
    src: Sources,
    release: Release,
    events: EventStore,
    bess_commit: str,
    settings_sha256: str,
) -> Snapshot:
    """The agent's view of delivery day `day` at `as_of` (an instant at or before the DA gate of `day`)."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    as_of = as_of.astimezone(dt.UTC)
    day = cal.to_date(day)
    rules = ReleaseRules(release)
    stage = rules.stage(day, as_of)
    fc, fc_ref = forecast_view(src, day, as_of, release.da_publication_local)
    fcr, fcr_ref = fcr_view(src, day, as_of, rules)
    afrr, afrr_ref = afrr_view(src, day, as_of, rules)
    com, com_ref = commitments_view(src, day, as_of, rules)
    vis = events.overlapping(as_of, cal.day_start_utc(day), cal.day_end_utc(day), asset_id=site_id)
    content = SnapshotContent(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=stage,
        forecast=fc,
        fcr_results=fcr,
        afrr_results=afrr,
        commitments=com,
        events=tuple(VisibleEvent(event_id=e.event_id, event=e) for e in vis),
    )
    fc_model = InputRef(name="forecaster", detail={"model_id": src.forecaster_id})
    manifest = SnapshotManifest(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=stage.value,
        bess_commit=bess_commit,
        settings_sha256=settings_sha256,
        inputs=(fc_ref, fc_model, fcr_ref, afrr_ref, com_ref),
        events=tuple(e.event_id for e in vis),
        content_sha256=sha256_obj(content),
    )
    return Snapshot(content=content, manifest=manifest)
