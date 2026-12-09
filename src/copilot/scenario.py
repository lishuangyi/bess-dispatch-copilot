"""Scenario scripts: the events of one replayed delivery day, written relative to the day.

A scenario is day-agnostic YAML; times are local (Europe/Berlin) and written as "D-1 07:45" or "D-2 13:30".

    name: late_forecast
    description: the XGB job finishes after the forecast deadline
    forecast:                      # forecast_issued events for D (omit the key for the default issue below)
      - {at: "D-1 10:45", run_at: "D-1 07:40"}
    market_results:                # override the release of FCR / aFRR results
      afrr: {at: "D-1 10:20"}      # or {omit: true}
    approvals:                     # human actions on queued drafts (draft = its number in the day's queue)
      - {at: "D-1 11:00", draft: 1, action: approve, role: trader}
    events: []                     # further events (notices and forms; week 4)

Default when `forecast` is absent: one issue at D-1 07:45 run at D-1 07:40. `forecast: []` means none is issued.
No approvals unless scripted: an unapproved draft expires at the gate.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Literal

from bess.core import calendar as cal
from pydantic import BaseModel, ConfigDict, Field

from copilot.schemas import ApprovalActionPayload, Event, ForecastIssuedPayload, MarketResultPayload, Role, Sha256
from copilot.settings import Release, load_yaml

_TIME = re.compile(r"^D-(\d+) (\d{2}):(\d{2})(?::(\d{2}))?$")


def resolve_time(day: dt.date, spec: str) -> dt.datetime:
    m = _TIME.match(spec.strip())
    if not m:
        raise ValueError(f"bad scenario time {spec!r}; write e.g. 'D-1 07:45'")
    k, h, mi, s = (int(x) if x else 0 for x in m.groups())
    local = dt.datetime.combine(day - dt.timedelta(days=k), dt.time(h, mi, s), tzinfo=cal.ZONE)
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


class Scenario(_Strict):
    name: str
    description: str = ""
    forecast: tuple[ForecastSpec, ...] | None = None
    market_results: dict[str, ReleaseSpec] = Field(default_factory=dict)
    approvals: tuple[ApprovalSpec, ...] = ()
    events: tuple[dict, ...] = ()

    @classmethod
    def load(cls, path: Path) -> Scenario:
        return cls.model_validate(load_yaml(Path(path)))

    def build_events(self, day: dt.date, release: Release, site_id: str = "BESS-01") -> list[Event]:
        """Every scripted event of `day`, including the default market-result releases."""
        if self.events:
            raise NotImplementedError("notice and form events arrive in week 4")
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
