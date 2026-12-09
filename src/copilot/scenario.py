"""Scenario scripts: the events of one replayed delivery day, written relative to the day.

A scenario is day-agnostic YAML; times are local (Europe/Berlin) and written as "D-1 07:45", "D-2 13:30",
"D 17:00" (on the delivery day) or "D+1 00:00".

    name: late_forecast
    description: the XGB job finishes after the forecast deadline
    forecast:                      # forecast_issued events for D (omit the key for the default issue below)
      - {at: "D-1 10:45", run_at: "D-1 07:40"}
    market_results:                # override the release of FCR / aFRR results
      afrr: {at: "D-1 10:20"}      # or {omit: true}
    approvals:                     # human actions on queued drafts (draft = its number in the day's queue)
      - {at: "D-1 11:00", draft: 1, action: approve, role: trader}
    events:                        # asset status (site EMS) and operator forms; notices arrive in week 4
      - {kind: asset_status, at: "D-1 11:10", from: "D 17:00", until: "D 21:00", available_mw: 0.6}
      - {kind: policy_form, at: "D-1 11:15", from: "D 00:00", until: "D+1 00:00", metric: max_cycles,
         basis: stored_charge, quantity: 1.0, role: asset_manager}

Default when `forecast` is absent: one issue at D-1 07:45 run at D-1 07:40. `forecast: []` means none is issued.
No approvals unless scripted: an unapproved draft expires at the gate.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Annotated, Literal

from bess.core import calendar as cal
from pydantic import BaseModel, ConfigDict, Field

from copilot.schemas import (
    UNITS,
    ApprovalActionPayload,
    AssetStatusPayload,
    Event,
    ForecastIssuedPayload,
    MarketResultPayload,
    Metric,
    PolicyForm,
    Role,
    Sha256,
)
from copilot.settings import Release, load_yaml

_TIME = re.compile(r"^D([+-]\d+)? (\d{2}):(\d{2})(?::(\d{2}))?$")


def resolve_time(day: dt.date, spec: str) -> dt.datetime:
    m = _TIME.match(spec.strip())
    if not m:
        raise ValueError(f"bad scenario time {spec!r}; write e.g. 'D-1 07:45'")
    k, h, mi, s = (int(x) if x else 0 for x in m.groups())
    local = dt.datetime.combine(day + dt.timedelta(days=k), dt.time(h, mi, s), tzinfo=cal.ZONE)
    return local.astimezone(dt.UTC)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ForecastSpec(_Strict):
    at: str
    run_at: str | None = None
    version: int = Field(default=1, ge=1)
    null_slots: tuple[int, ...] = ()
    retracted: bool = False


class ReleaseSpec(_Strict):
    at: str | None = None
    omit: bool = False


class ApprovalSpec(_Strict):
    at: str
    draft: int = Field(ge=1)
    action: Literal["approve", "reject"] = "approve"
    role: Role = Role.TRADER
    plan_hash: Sha256 | None = None
    snapshot_hash: Sha256 | None = None
    comment: str | None = None


def draft_id(site_id: str, day: dt.date, n: int) -> str:
    return f"{site_id}:{day}:draft:{n:02d}"


class AssetStatusSpec(_Strict):
    kind: Literal["asset_status"]
    at: str
    from_: str = Field(alias="from")
    until: str
    key: str = "status-1"  # one fact per key; versions revise it
    version: int = Field(default=1, ge=1)
    retracted: bool = False
    available_mw: float | None = None
    e_min_mwh: float | None = None
    e_max_mwh: float | None = None
    reason: str | None = None


class PolicyFormSpec(_Strict):
    kind: Literal["policy_form"]
    at: str
    from_: str = Field(alias="from")
    until: str
    key: str = "form-1"
    version: int = Field(default=1, ge=1)
    metric: Metric
    quantity: float
    basis: Literal["stored_charge", "discharge", "throughput"] | None = None
    role: Role = Role.ASSET_MANAGER
    asset_id: str | None = None  # default: the scenario's site
    note: str | None = None


EventSpec = Annotated[AssetStatusSpec | PolicyFormSpec, Field(discriminator="kind")]


class Scenario(_Strict):
    name: str
    description: str = ""
    forecast: tuple[ForecastSpec, ...] | None = None
    market_results: dict[str, ReleaseSpec] = Field(default_factory=dict)
    approvals: tuple[ApprovalSpec, ...] = ()
    events: tuple[EventSpec, ...] = ()

    @classmethod
    def load(cls, path: Path) -> Scenario:
        return cls.model_validate(load_yaml(Path(path)))

    def build_events(self, day: dt.date, release: Release, site_id: str = "BESS-01") -> list[Event]:
        """Every scripted event of `day`, including the default market-result releases."""
        start, end = cal.day_start_utc(day), cal.day_end_utc(day)
        out: list[Event] = []
        specs = self.forecast if self.forecast is not None else (ForecastSpec(at="D-1 07:45", run_at="D-1 07:40"),)
        for f in specs:
            at = resolve_time(day, f.at)
            out.append(
                Event(
                    source="forecast_job",
                    dedupe_key=f"xgb-{day}",
                    version=f.version,
                    available_at=at,
                    effective_at=start,
                    effective_until=end,
                    retracted=f.retracted,
                    payload=ForecastIssuedPayload(
                        delivery_day=day,
                        run_at=resolve_time(day, f.run_at) if f.run_at else at,
                        null_slots=f.null_slots,
                    ),
                )
            )
        defaults = {"fcr": release.fcr_results_local, "afrr": release.afrr_results_local}
        unknown = set(self.market_results) - set(defaults)
        if unknown:
            raise ValueError(f"unknown markets {sorted(unknown)}")
        for market, hhmm in defaults.items():
            spec = self.market_results.get(market, ReleaseSpec())
            if spec.omit:
                continue
            at = resolve_time(day, spec.at or f"D-1 {hhmm}")
            out.append(
                Event(
                    source=f"{market}_results",
                    dedupe_key=f"{market}-{day}",
                    version=1,
                    available_at=at,
                    effective_at=start,
                    effective_until=end,
                    payload=MarketResultPayload(market=market, delivery_day=day),
                )
            )
        for ev in self.events:
            frm, until = resolve_time(day, ev.from_), resolve_time(day, ev.until)
            if isinstance(ev, AssetStatusSpec):
                payload = AssetStatusPayload(
                    available_mw=ev.available_mw, e_min_mwh=ev.e_min_mwh, e_max_mwh=ev.e_max_mwh, reason=ev.reason
                )
                source, eff = "site_ems", (frm, until)
            else:
                at = resolve_time(day, ev.at)
                payload = PolicyForm(
                    form_id=f"{ev.key}-{day}",
                    version=ev.version,
                    asset_id=ev.asset_id or site_id,
                    metric=ev.metric,
                    basis=ev.basis,
                    quantity=ev.quantity,
                    unit=UNITS[ev.metric],
                    effective_from=frm,
                    effective_until=until,
                    submitted_at=at,
                    submitted_by=ev.role,
                    note=ev.note,
                )
                source, eff = "operator_forms", (frm, until)
            out.append(
                Event(
                    source=source,
                    dedupe_key=f"{ev.key}-{day}",
                    version=ev.version,
                    asset_id=site_id,
                    available_at=resolve_time(day, ev.at),
                    effective_at=eff[0],
                    effective_until=eff[1],
                    retracted=getattr(ev, "retracted", False),
                    payload=payload,
                )
            )
        for i, a in enumerate(self.approvals, start=1):
            out.append(
                Event(
                    source="operator_console",
                    dedupe_key=f"approval-{day}-{i}",
                    version=1,
                    asset_id=site_id,
                    available_at=resolve_time(day, a.at),
                    effective_at=start,
                    effective_until=end,
                    payload=ApprovalActionPayload(
                        draft_id=draft_id(site_id, day, a.draft),
                        action=a.action,
                        role=a.role,
                        plan_hash=a.plan_hash,
                        snapshot_hash=a.snapshot_hash,
                        comment=a.comment,
                    ),
                )
            )
        return out
