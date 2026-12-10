"""As-of snapshots: what the agent may see about delivery day D at the instant `as_of` before the DA gate.

The replay clock injects `as_of`; nothing here reads the wall clock. Each input is cut at its own release time:

  DA prices      bess MarketData.known_at(t, publication): only delivery days published by t (D-1's prices at
                 D-2 13:00 under bess's conservative rule). Target-day prices are never in a pre-gate snapshot.
  XGB forecast   visible only once a forecast_issued event for D has been processed; computed by the bess gate
                 forecaster on the information set at the job's run time (not forecast_day(), which fixes the cut
                 at 12:00 and attaches realised prices). Injected faults show up as empty slots.
  naive forecast bess SeasonalNaive (D-7, then D-14, D-21) on the information set at as_of: the fallback.
  quality        a gate-time backtest over the last published days: both forecasters re-run at each past day's
                 gate, scored against prices published by as_of. Only aggregates are exposed.
  FCR results    D's six block prices, from their release (nominal D-1 08:30).
  aFRR results   D's capacity prices per direction and block, from their release (D-1 10:00).
  commitments    the bess candidate plan's FCR share (with FCR results) and accepted aFRR MW (with aFRR results).
  targets        the candidate plan's stored energy at the start of D (the end level of D-1's plan, fixed at D-2's
                 FCR gate) and its day-end level for D (decided by the plan's RL layer at D-1's FCR gate, 08:00).
  events         asset status, notices and operator forms already processed, latest version of each fact.

Only whitelisted fields leave this module: the snapshot types forbid extra fields, so stage-two schedules, SoC
paths, realised DA prices of D, cash and activation never enter a pre-gate view.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal, Protocol

import numpy as np
import polars as pl
from bess.core import calendar as cal
from bess.forecasting.naive import SeasonalNaive
from bess.input.fcr import block_of_steps
from bess.input.prices import MarketData, PriceSeries, last_published_day
from pydantic import Field

from copilot.events import EventStore
from copilot.hashing import sha256_frame, sha256_obj
from copilot.schemas import (
    Event,
    EventKind,
    ForecastIssuedPayload,
    Frozen,
    InputRef,
    SnapshotManifest,
    UtcDatetime,
)
from copilot.settings import ReadinessRules, Release

N_BLOCKS = 6
PLAN_COLUMNS = ("day", "q", "fcr_share", "afrr_pos_mw", "afrr_neg_mw", "e_start_day", "e_end_day")
FCR_COLUMNS = ("day", "block", "price_eur_mw")
AFRR_COLUMNS = ("day", "direction", "block", "min", "avg", "marginal")
NAIVE_ID = "seasonal_naive_d7"
SHOWN_EVENT_KINDS = (EventKind.ASSET_STATUS, EventKind.OUTAGE_NOTICE, EventKind.POLICY_FORM)


class LookAheadError(RuntimeError):
    """An input carried information from after the instant it was meant for."""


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
    make_forecaster: Callable[[], Forecaster]  # a fresh instance per use: wrappers may cache fitted state
    forecaster_id: str
    qh_start: dt.date
    fcr: pl.DataFrame  # FCR_COLUMNS, first tender, complete days
    afrr: pl.DataFrame  # AFRR_COLUMNS
    plan: pl.DataFrame  # PLAN_COLUMNS of the candidate plan
    # Last training day of the model bess picks when the latest known day is d - 1 (bess selects the fold by the
    # year of last_known + 1, not by the delivery day). None: unknown.
    training_cutoff: Callable[[dt.date], dt.date | None] = lambda d: None
    make_naive: Callable[[], Forecaster] = SeasonalNaive
    # bess's settlement of the reserve legs of the candidate plan (day, fcr_eur, afrr_eur): what the simulated
    # settlement statement reports for them. Never shown to a pre-gate snapshot. None: the simulator computes them.
    statement: pl.DataFrame | None = None
    cache: dict = field(default_factory=dict, compare=False, repr=False)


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
    forecast_eur_mwh: float | None  # None: the slot is missing


class ForecastView(Frozen):
    status: Literal["not_issued", "ok", "unavailable"]
    reason: str | None = None
    model_id: str
    resolution: Literal["hour", "quarterhour"]
    expected_slots: int
    issued_at: UtcDatetime | None = None  # when the forecast became available (None for the naive fallback)
    info_at: UtcDatetime | None = None  # information instant the forecast was computed at
    last_published_day: dt.date | None = None  # latest DA day in its information set
    prev_day_complete: bool | None = None  # D-1 prices complete in its information set
    rows: tuple[ForecastRow, ...] = ()


class ForecastQuality(Frozen):
    """Gate-time backtest: both forecasters re-run at each past day's gate and scored on published prices.
    Daily MAEs are averaged so that 23- and 25-hour days weigh the same as others."""

    status: Literal["ok", "insufficient_history"]
    window_days: int
    scored_days: tuple[dt.date, ...] = ()
    mae_xgb_eur_mwh: float | None = None
    mae_naive_eur_mwh: float | None = None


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
    released_at: UtcDatetime | None = None
    fcr: tuple[FcrBlock, ...] = ()
    afrr: tuple[AfrrBlock, ...] = ()


class BlockCommitment(Frozen):
    block: int = Field(ge=0, lt=N_BLOCKS)
    fcr_share: float | None = Field(default=None, ge=0, le=1)  # share of P_VL (P_max / 1.25), None until released
    afrr_pos_mw: float | None = Field(default=None, ge=0)
    afrr_neg_mw: float | None = Field(default=None, ge=0)


class PlanTargets(Frozen):
    """Stored energy the draft starts from and ends at (MWh), None until visible or when the plan lacks it."""

    e_start_mwh: float | None = Field(default=None, ge=0)
    e_end_mwh: float | None = Field(default=None, ge=0)


class VisibleEvent(Frozen):
    event_id: str
    event: Event


class SnapshotContent(Frozen):
    site_id: str
    delivery_day: dt.date
    as_of: UtcDatetime
    stage: Stage
    forecast: ForecastView
    naive: ForecastView
    quality: ForecastQuality
    fcr_results: ReserveResults
    afrr_results: ReserveResults
    commitments: tuple[BlockCommitment, ...]
    targets: PlanTargets
    events: tuple[VisibleEvent, ...]


class Snapshot(Frozen):
    content: SnapshotContent
    manifest: SnapshotManifest

    @property
    def sha256(self) -> str:
        """Identity of the snapshot: the hash of its manifest, which includes the content hash."""
        return sha256_obj(self.manifest)


# --------------------------------------------------------------------------- information sets


def _series_sha(s: PriceSeries) -> str:
    h = hashlib.sha256()
    h.update(np.int64(s.t0_ms).tobytes())
    h.update(np.int64(s.step_ms).tobytes())
    h.update(np.ascontiguousarray(s.price, dtype="<f8").tobytes())
    return h.hexdigest()


def info_at(market: MarketData, t: dt.datetime, publication_local: str) -> MarketData:
    """bess's information set at `t`, with an independent check that nothing later slipped in."""
    info = market.known_at(t, publication_local)
    last_day = last_published_day(t, publication_local)
    if cal.publication_utc(last_day, publication_local) > t:
        raise LookAheadError(f"day {last_day} is not published at {t}")
    latest = info.latest_timestamp()
    if latest is not None and latest >= cal.day_end_utc(last_day):
        raise LookAheadError(f"information set reaches {latest}, after the last published day {last_day}")
    return info


def resolution_of(day: dt.date, qh_start: dt.date) -> str:
    return "quarterhour" if day >= qh_start else "hour"


def _run(fc: Forecaster, day: dt.date, info: MarketData, res: str) -> tuple[np.ndarray | None, str | None]:
    try:
        y = np.asarray(fc.predict(day, info, res), dtype=float)
    except (RuntimeError, ValueError, KeyError) as e:  # missing lags, fold or horizon: never filled in
        return None, str(e)[:300]
    if len(y) != cal.expected_steps(day, cal.RESOLUTION_HOURS[res]):
        return None, f"forecast has {len(y)} slots"
    return y, None


def _rows(day: dt.date, res: str, y: np.ndarray, null_slots=()) -> tuple[ForecastRow, ...]:
    ts = cal.day_index(day, cal.RESOLUTION_HOURS[res]).astype("int64")
    if len(set(ts.tolist())) != len(ts):
        raise ValueError(f"duplicate delivery slots for {day}")
    drop = set(null_slots)
    return tuple(
        ForecastRow(
            delivery_start_utc=cal.from_ms(int(t)),
            forecast_eur_mwh=None if (k in drop or not np.isfinite(v)) else float(v),
        )
        for k, (t, v) in enumerate(zip(ts, y, strict=True))
    )


def _training_ok(src: Sources, info: MarketData, last_published: dt.date) -> bool:
    """The model bess picks for this information set was trained only on days published by its instant.

    bess selects the forward fold by the year after the last hourly price in the information set (which can be
    earlier than the last published day when data are missing), so the fold is derived the same way here."""
    if info.hour.empty:
        return True
    cutoff = src.training_cutoff(cal.local_date(info.hour.last_ts) + dt.timedelta(days=1))
    return cutoff is None or cutoff <= last_published


def forecast_view(
    src: Sources, day: dt.date, issue: Event | None, publication_local: str
) -> tuple[ForecastView, InputRef]:
    res = resolution_of(day, src.qh_start)
    n = cal.expected_steps(day, cal.RESOLUTION_HOURS[res])
    base = dict(model_id=src.forecaster_id, resolution=res, expected_slots=n)
    if issue is None:
        return ForecastView(status="not_issued", **base), InputRef(name="xgb_forecast")
    p = issue.payload
    assert isinstance(p, ForecastIssuedPayload)
    info = info_at(src.market, p.run_at, publication_local)
    last_day = last_published_day(p.run_at, publication_local)
    if cal.day_end_utc(last_day) > cal.day_start_utc(day):
        raise LookAheadError(f"prices of {day} were published before the forecast job ran")
    if not _training_ok(src, info, last_day):
        raise LookAheadError(f"the forecaster used with prices through {last_day} was trained on later data")
    meta = dict(
        issued_at=issue.available_at,
        info_at=p.run_at,
        last_published_day=last_day,
        prev_day_complete=bool(info.series(res).is_complete(day - dt.timedelta(days=1))),
    )
    ref = InputRef(
        name="xgb_forecast",
        cutoff_utc=cal.day_end_utc(last_day),
        released_at=issue.available_at,
        sha256=sha256_obj([_series_sha(info.hour), _series_sha(info.quarterhour)]),
        detail={"event_id": issue.event_id},
    )
    y, err = _run(src.make_forecaster(), day, info, res)
    if y is None:
        return ForecastView(status="unavailable", reason=err, **base, **meta), ref
    return ForecastView(status="ok", rows=_rows(day, res, y, p.null_slots), **base, **meta), ref


def naive_view(src: Sources, day: dt.date, info: MarketData, as_of: dt.datetime, publication_local: str):
    res = resolution_of(day, src.qh_start)
    n = cal.expected_steps(day, cal.RESOLUTION_HOURS[res])
    meta = dict(
        model_id=NAIVE_ID,
        resolution=res,
        expected_slots=n,
        info_at=as_of,
        last_published_day=last_published_day(as_of, publication_local),
        prev_day_complete=bool(info.series(res).is_complete(day - dt.timedelta(days=1))),
    )
    y, err = _run(src.make_naive(), day, info, res)
    if y is None:
        return ForecastView(status="unavailable", reason=err, **meta)
    return ForecastView(status="ok", rows=_rows(day, res, y), **meta)


def _daily_errors(src: Sources, x: dt.date, rules: ReleaseRules, info_now: MarketData) -> tuple[float, float] | None:
    """MAE of XGB and naive on past day `x`, both forecast at x's gate; None if x cannot be scored."""
    key = ("daily_err", src.forecaster_id, x)
    if key not in src.cache:
        res = resolution_of(x, src.qh_start)
        series = info_now.series(res)
        out = None
        gate_x = rules.da_gate(x)
        info_x = info_at(src.market, gate_x, rules.release.da_publication_local)
        last_x = last_published_day(gate_x, rules.release.da_publication_local)
        if series.is_complete(x) and _training_ok(src, info_x, last_x):
            yx, _ = _run(src.make_forecaster(), x, info_x, res)
            yn, _ = _run(src.make_naive(), x, info_x, res)
            real = series.day_prices(x)
            if yx is not None and yn is not None and np.all(np.isfinite(yx)) and np.all(np.isfinite(yn)):
                out = (float(np.mean(np.abs(yx - real))), float(np.mean(np.abs(yn - real))))
        src.cache[key] = out
    return src.cache[key]


def quality_view(
    src: Sources, day: dt.date, as_of: dt.datetime, info: MarketData, rules: ReleaseRules, rr: ReadinessRules
) -> tuple[ForecastQuality, InputRef]:
    pub = rules.release.da_publication_local
    window = [day - dt.timedelta(days=k) for k in range(rr.window_days, 0, -1)]
    published = [x for x in window if cal.publication_utc(x, pub) <= as_of]  # realised prices known at as_of
    scored = {x: e for x in published if (e := _daily_errors(src, x, rules, info)) is not None}
    ref = InputRef(name="forecast_quality", detail={"scored_days": [str(x) for x in scored]})
    if len(scored) < rr.min_valid_days:
        return ForecastQuality(
            status="insufficient_history", window_days=rr.window_days, scored_days=tuple(scored)
        ), ref
    mx = float(np.mean([e[0] for e in scored.values()]))
    mn = float(np.mean([e[1] for e in scored.values()]))
    return ForecastQuality(
        status="ok", window_days=rr.window_days, scored_days=tuple(scored), mae_xgb_eur_mwh=mx, mae_naive_eur_mwh=mn
    ), ref


# --------------------------------------------------------------------------- reserves and commitments


def _project(df: pl.DataFrame, cols: tuple[str, ...], name: str) -> pl.DataFrame:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"{name}: missing columns {missing}")
    return df.select(cols)


def fcr_view(src: Sources, day: dt.date, released: dt.datetime | None) -> tuple[ReserveResults, InputRef]:
    if released is None:
        return ReserveResults(market="fcr", status="pending"), InputRef(name="fcr_results")
    rows = _project(src.fcr, FCR_COLUMNS, "fcr").filter(pl.col("day") == day).sort("block")
    ref = InputRef(name="fcr_results", released_at=released, sha256=sha256_frame(rows))
    if rows.height != N_BLOCKS or rows["price_eur_mw"].null_count():
        return ReserveResults(market="fcr", status="missing", released_at=released), ref
    blocks = tuple(
        FcrBlock(block=int(b), price_eur_mw=float(p)) for b, p in rows.select("block", "price_eur_mw").rows()
    )
    return ReserveResults(market="fcr", status="released", released_at=released, fcr=blocks), ref


def afrr_view(src: Sources, day: dt.date, released: dt.datetime | None) -> tuple[ReserveResults, InputRef]:
    if released is None:
        return ReserveResults(market="afrr", status="pending"), InputRef(name="afrr_results")
    rows = _project(src.afrr, AFRR_COLUMNS, "afrr").filter(pl.col("day") == day).sort("direction", "block")
    ref = InputRef(name="afrr_results", released_at=released, sha256=sha256_frame(rows))
    if rows.height != 2 * N_BLOCKS:
        return ReserveResults(market="afrr", status="missing", released_at=released), ref
    blocks = tuple(
        AfrrBlock(
            block=int(b),
            direction=d,
            min_eur_mw_h=float(mn),
            avg_eur_mw_h=float(av),
            marginal_eur_mw_h=float(mg),
        )
        for _, d, b, mn, av, mg in rows.rows()
    )
    return ReserveResults(market="afrr", status="released", released_at=released, afrr=blocks), ref


def commitments_view(
    src: Sources, day: dt.date, show_fcr: bool, show_afrr: bool
) -> tuple[tuple[BlockCommitment, ...], InputRef]:
    """Per-block commitments of the candidate plan, each revealed with the result that fixes it."""
    if not (show_fcr or show_afrr):
        return tuple(BlockCommitment(block=b) for b in range(N_BLOCKS)), InputRef(name="plan_commitments")
    shown = [c for c, on in (("fcr_share", show_fcr), ("afrr_pos_mw", show_afrr), ("afrr_neg_mw", show_afrr)) if on]
    plan = _project(src.plan, ("day", "q", *shown), "plan").filter(pl.col("day") == day).sort("q")
    blocks = block_of_steps(day, 0.25)
    if plan.height != len(blocks) or plan["q"].to_list() != list(range(len(blocks))):
        raise ValueError(f"plan for {day} has {plan.height} quarter hours, expected {len(blocks)}")
    plan = plan.select("q", *shown).with_columns(pl.Series("block", blocks))  # unreleased fields never read
    per_block = (
        plan.group_by("block")
        .agg(*[pl.col(c).n_unique().alias(f"n_{c}") for c in shown], *[pl.col(c).first() for c in shown])
        .sort("block")
    )
    if any(per_block[f"n_{c}"].max() > 1 for c in shown):
        raise ValueError(f"plan for {day}: a commitment changes inside a block")
    out = tuple(
        BlockCommitment(block=int(r["block"]), **{c: float(r[c]) for c in shown})
        for r in per_block.iter_rows(named=True)
    )
    ref = InputRef(name="plan_commitments", sha256=sha256_frame(plan.select("q", *shown)), detail={"fields": shown})
    return out, ref


def targets_view(src: Sources, day: dt.date, show_end: bool) -> tuple[PlanTargets, InputRef]:
    """The plan's start level (known since D-2) and, from the FCR gate on, its day-end level. A missing column
    leaves that target empty; the solver then refuses to draft."""
    cols = [c for c, on in (("e_start_day", True), ("e_end_day", show_end)) if on and c in src.plan.columns]
    rows = src.plan.select("day", *cols).filter(pl.col("day") == day).unique()
    if not cols or rows.height != 1:
        if rows.height > 1:
            raise ValueError(f"plan for {day}: the day's start or end level is not unique")
        return PlanTargets(), InputRef(name="plan_targets")
    r = rows.row(0, named=True)
    vals = {
        k: (None if r.get(c) is None else float(r[c]))
        for k, c in (("e_start_mwh", "e_start_day"), ("e_end_mwh", "e_end_day"))
        if c in cols
    }
    ref = InputRef(name="plan_targets", sha256=sha256_obj(vals), detail={"fields": cols})
    return PlanTargets(**vals), ref


# --------------------------------------------------------------------------- builder


def forecast_issue(events: EventStore, as_of: dt.datetime, day: dt.date, site_id: str) -> Event | None:
    """The latest processed forecast_issued event for `day` (site-wide or for this site), if any."""
    found = [
        e
        for e in events.visible(as_of, asset_id=site_id)
        if e.kind == EventKind.FORECAST_ISSUED and e.payload.delivery_day == day  # type: ignore[union-attr]
    ]
    return found[-1] if found else None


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
    readiness: ReadinessRules | None = None,
    releases: Mapping[str, dt.datetime | None] | None = None,
) -> Snapshot:
    """The agent's view of delivery day `day` at `as_of` (an instant at or before the DA gate of `day`).

    `events` must hold only events already processed at `as_of` (the replay passes its processed prefix).
    `releases` gives the release instants of the FCR and aFRR results as the replay processed them (None: not
    released); without it, the configured release times apply."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    as_of = as_of.astimezone(dt.UTC)
    day = cal.to_date(day)
    rules = ReleaseRules(release)
    rr = readiness or ReadinessRules()
    stage = rules.stage(day, as_of)
    pub = release.da_publication_local
    if releases is None:
        releases = {
            m: (t if as_of >= t else None)
            for m, t in (("fcr", rules.fcr_results(day)), ("afrr", rules.afrr_results(day)))
        }
    for m, t in releases.items():
        if t is not None and t > as_of:
            raise LookAheadError(f"{m} results released at {t}, after {as_of}")
    info = info_at(src.market, as_of, pub)
    fc, fc_ref = forecast_view(src, day, forecast_issue(events, as_of, day, site_id), pub)
    naive = naive_view(src, day, info, as_of, pub)
    quality, q_ref = quality_view(src, day, as_of, info, rules, rr)
    fcr, fcr_ref = fcr_view(src, day, releases.get("fcr"))
    afrr, afrr_ref = afrr_view(src, day, releases.get("afrr"))
    com, com_ref = commitments_view(src, day, releases.get("fcr") is not None, releases.get("afrr") is not None)
    targets, t_ref = targets_view(src, day, show_end=as_of >= rules.fcr_gate(day))
    vis = events.overlapping(as_of, cal.day_start_utc(day), cal.day_end_utc(day), asset_id=site_id)
    shown = [e for e in vis if e.kind in SHOWN_EVENT_KINDS]
    content = SnapshotContent(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=stage,
        forecast=fc,
        naive=naive,
        quality=quality,
        fcr_results=fcr,
        afrr_results=afrr,
        commitments=com,
        targets=targets,
        events=tuple(VisibleEvent(event_id=e.event_id, event=e) for e in shown),
    )
    da_ref = InputRef(
        name="da_prices",
        cutoff_utc=cal.day_end_utc(last_published_day(as_of, pub)),
        sha256=sha256_obj([_series_sha(info.hour), _series_sha(info.quarterhour)]),
        detail={"publication_local": pub},
    )
    models = InputRef(name="forecasters", detail={"xgb": src.forecaster_id, "naive": NAIVE_ID, "rules": rr.version})
    manifest = SnapshotManifest(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=stage.value,
        bess_commit=bess_commit,
        settings_sha256=settings_sha256,
        inputs=(da_ref, fc_ref, models, q_ref, fcr_ref, afrr_ref, com_ref, t_ref),
        events=tuple(e.event_id for e in vis),
        content_sha256=sha256_obj(content),
    )
    return Snapshot(content=content, manifest=manifest)
