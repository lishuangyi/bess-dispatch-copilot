"""Golden check of the draft solver and the validator against bess's own candidate plan.

For a delivery day D the bess candidate plan (rl_fqi) holds the schedule bess's stage two produced from the same
forecast, the same fixed commitments and the same start and day-end levels. At the DA gate the snapshot has all of
them, so the draft solver must reproduce it: the same schedule, or (where bess kept its stage-one schedule because
every offer was accepted, or where the optimum is not unique) a forecast-valued objective at least as high. The
independent validator must pass both our plan and bess's.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass

import numpy as np
import polars as pl
from bess.core import calendar as cal

from copilot.events import EventStore
from copilot.plan import Plan
from copilot.schemas import Event, ForecastIssuedPayload
from copilot.settings import SiteSettings, load_yaml
from copilot.snapshot import Snapshot, Sources, build_snapshot
from copilot.solver import load_battery, solve_plan
from copilot.validator import validate_plan

SLOT_TOL_MW = 1e-6
OBJ_TOL_EUR = 1e-4


@dataclass(frozen=True)
class GoldenDay:
    day: str
    status: str
    detail: str = ""
    same_schedule: bool | None = None
    max_slot_diff_mw: float | None = None
    objective_ours_eur: float | None = None
    objective_bess_eur: float | None = None
    ours_failed: tuple[str, ...] = ()
    bess_failed: tuple[str, ...] = ()

    @property
    def agrees(self) -> bool:
        """Solved, both plans valid, and ours equal to bess's or at least as good."""
        return (
            self.status == "optimal"
            and not self.ours_failed
            and not self.bess_failed
            and (self.same_schedule or self.objective_ours_eur >= self.objective_bess_eur - OBJ_TOL_EUR)
        )

    def row(self) -> dict:
        return asdict(self) | {"agrees": self.agrees}


def gate_snapshot(settings: SiteSettings, src: Sources, day: dt.date, settings_sha: str) -> Snapshot:
    """The snapshot at D's DA gate with the forecast job issued at the FCR gate (as the normal scenario)."""
    gate = cal.gate_closure_utc(day, settings.release.da_gate_local)
    issued = cal.gate_closure_utc(day, settings.release.fcr_gate_local)
    ev = Event(
        source="forecast_job",
        dedupe_key=f"xgb-{day}",
        version=1,
        available_at=issued,
        effective_at=cal.day_start_utc(day),
        effective_until=cal.day_end_utc(day),
        payload=ForecastIssuedPayload(delivery_day=day, run_at=issued),
    )
    return build_snapshot(
        site_id=settings.site_id,
        day=day,
        as_of=gate,
        src=src,
        release=settings.release,
        events=EventStore([ev]),
        bess_commit=settings.bess_commit,
        settings_sha256=settings_sha,
    )


def bess_rows_as_plan(template: Plan, rows: pl.DataFrame, battery: dict) -> Plan:
    """bess's plan rows of one day (per quarter hour) in the shape of `template` (our plan of that day), so the
    validator can judge them. The stored energy is recomputed from bess's powers and checked against its e_plan."""
    rep = 4 if template.resolution == "hour" else 1
    p = rows.sort("q")["p_plan_mw"].to_numpy()[::rep]
    pc, pd_ = np.where(p < 0, -p, 0.0), np.where(p > 0, p, 0.0)
    e0 = float(rows["e_start_day"][0])
    e = np.concatenate([[e0], e0 + np.cumsum((battery["eta_ch"] * pc - pd_ / battery["eta_dis"]) * template.dt_h)])
    if not np.allclose(e[:-1], rows.sort("q")["e_plan"].to_numpy()[::rep], rtol=0, atol=1e-6):
        raise ValueError("bess's e_plan does not follow from its powers")
    slots = tuple(
        s.model_copy(update={"p_ch_mw": float(c), "p_dis_mw": float(d)})
        for s, c, d in zip(template.slots, pc, pd_, strict=True)
    )
    price = np.asarray([s.price_forecast_eur_mwh for s in slots])
    obj = float(np.sum(price * (pd_ - pc)) * template.dt_h - battery["c_deg_eur_per_mwh"] * pd_.sum() * template.dt_h)
    return template.model_copy(update={"slots": slots, "e_mwh": tuple(map(float, e)), "objective_da_eur": obj})


def golden_day(
    settings: SiteSettings, src: Sources, plan_rows: pl.DataFrame, day: dt.date, settings_sha: str
) -> GoldenDay:
    battery = load_yaml(settings.battery_file)
    snap = gate_snapshot(settings, src, day, settings_sha)
    r = solve_plan(snap.content, "xgb", load_battery(settings.battery_file), settings.solver)
    if not r.ok:
        return GoldenDay(str(day), r.status, r.detail)
    ours = r.plan
    rows = plan_rows.filter(pl.col("day") == day)
    theirs = bess_rows_as_plan(ours, rows, battery)
    a = np.asarray([s.p_net_mw for s in ours.slots])
    b = np.asarray([s.p_net_mw for s in theirs.slots])
    diff = float(np.max(np.abs(a - b)))
    v_ours = validate_plan(ours, snap.content, battery, settings.validator, settings.solver.day_end)
    v_bess = validate_plan(theirs, snap.content, battery, settings.validator, settings.solver.day_end)
    return GoldenDay(
        day=str(day),
        status=r.status,
        same_schedule=diff <= SLOT_TOL_MW,
        max_slot_diff_mw=diff,
        objective_ours_eur=ours.objective_da_eur,
        objective_bess_eur=theirs.objective_da_eur,
        ours_failed=v_ours.failed,
        bess_failed=v_bess.failed,
    )
