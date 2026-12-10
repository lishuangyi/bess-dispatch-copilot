"""Late snapshots for reconciliation: what the agent may see about D after the DA gate.

Separate from the pre-gate snapshots (copilot.snapshot), which refuse any instant after the gate. A late snapshot
holds the frozen bid (from the gate record's plan), D's clearing prices once published (bess's publication rule),
the reserve commitments and FCR results, and the latest DA result and settlement events processed so far. It never
feeds a pre-gate decision.
"""

from __future__ import annotations

import datetime as dt

from bess.core import calendar as cal

from copilot.events import EventStore
from copilot.hashing import sha256_obj
from copilot.nodes.reconciliation import BidSlot, GateRef, PriceRow, ReconContent, ReconSnapshot
from copilot.plan import Plan
from copilot.schemas import EventKind, InputRef, SnapshotManifest
from copilot.snapshot import Sources, commitments_view, fcr_view, info_at, resolution_of


def build_late_snapshot(
    *,
    site_id: str,
    day: dt.date,
    as_of: dt.datetime,
    stage: str,
    gate: GateRef,
    plan: Plan | None,
    src: Sources,
    events: EventStore,
    publication_local: str,
    fcr_released: dt.datetime | None,
    p_vl_mw: float,
    bess_commit: str,
    settings_sha256: str,
) -> ReconSnapshot:
    res = resolution_of(day, src.qh_start)
    dt_h = cal.RESOLUTION_HOURS[res]
    starts = [cal.from_ms(int(t)) for t in cal.day_index(day, dt_h).astype("int64")]
    if plan is not None:
        if [s.delivery_start_utc for s in plan.slots] != starts:
            raise ValueError("the frozen plan's slots differ from the day's slots")
        bid = tuple(BidSlot(delivery_start_utc=s.delivery_start_utc, net_mw=s.p_dis_mw - s.p_ch_mw) for s in plan.slots)
    else:
        bid = tuple(BidSlot(delivery_start_utc=t, net_mw=0.0) for t in starts)
    info = info_at(src.market, as_of, publication_local)
    series = info.series(res)
    published = bool(series.is_complete(day))
    prices = (
        tuple(
            PriceRow(delivery_start_utc=t, price_eur_mwh=float(p))
            for t, p in zip(starts, series.day_prices(day), strict=True)
        )
        if published
        else ()
    )
    com, com_ref = commitments_view(src, day, True, True)
    fcr, fcr_ref = fcr_view(src, day, fcr_released)
    vis = [e for e in events.visible(as_of, asset_id=site_id)]
    da = [e for e in vis if e.kind == EventKind.DA_RESULT and e.payload.delivery_day == day]  # type: ignore[union-attr]
    st = [e for e in vis if e.kind == EventKind.SETTLEMENT and e.payload.delivery_day == day]  # type: ignore[union-attr]
    content = ReconContent(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=stage,  # type: ignore[arg-type]
        gate=gate,
        resolution=res,  # type: ignore[arg-type]
        dt_h=dt_h,
        bid=bid,
        prices_published=published,
        da_prices=prices,
        commitments=com,
        fcr_results=fcr,
        p_vl_mw=p_vl_mw,
        da_result=da[-1] if da else None,
        settlement=st[-1] if st else None,
    )
    manifest = SnapshotManifest(
        site_id=site_id,
        delivery_day=day,
        as_of=as_of,
        stage=f"reconciliation_{stage}",
        bess_commit=bess_commit,
        settings_sha256=settings_sha256,
        inputs=(
            InputRef(name="frozen_plan", detail={"gate_record": gate.record_id, "plan_hash": gate.plan_hash}),
            InputRef(
                name="da_prices",
                sha256=sha256_obj([p.model_dump(mode="json") for p in prices]),
                detail={"published": published, "publication_local": publication_local},
            ),
            com_ref,
            fcr_ref,
        ),
        events=tuple(e.event_id for e in (da[-1:] + st[-1:])),
        content_sha256=sha256_obj(content),
    )
    return ReconSnapshot(content=content, manifest=manifest)
