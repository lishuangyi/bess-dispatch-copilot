"""Draft solver and independent validator on synthetic days."""

import ast
import datetime as dt
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from synthetic import RELEASE, berlin, issue_event, plan_frame, sources

from copilot.events import EventStore
from copilot.plan import Limits
from copilot.settings import SiteSettings, SolverRules, load_yaml
from copilot.snapshot import build_snapshot
from copilot.solver import load_battery, solve_plan
from copilot.validator import validate_plan

D = dt.date(2026, 3, 10)
S = SiteSettings.load()
BAT = load_battery(S.battery_file)
BAT_DICT = load_yaml(S.battery_file)
SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "copilot"


def content(hhmm="11:00", src=None, **kw):
    src = src or sources(**kw)
    at = berlin(D - dt.timedelta(days=1), hhmm)
    return build_snapshot(
        site_id="BESS-01",
        day=D,
        as_of=at,
        src=src,
        release=RELEASE,
        events=EventStore([issue_event(D, at)]),
        bess_commit="0" * 40,
        settings_sha256="0" * 64,
    ).content


@pytest.fixture(scope="module")
def snap():
    return content()


@pytest.fixture(scope="module")
def plan(snap):
    r = solve_plan(snap, "xgb", BAT, S.solver)
    assert r.ok, r.detail
    return r.plan


def check(plan, snap, battery=BAT_DICT):
    return validate_plan(plan, snap, battery, S.validator)


def rebuild(plan, pc, pd_, **upd):
    """The plan with new powers and its energy path and objective recomputed (so only the mutated rule breaks)."""
    b = BAT_DICT
    e0 = upd.get("e_start_mwh", plan.e_start_mwh)
    e = np.concatenate([[e0], e0 + np.cumsum((b["eta_ch"] * pc - pd_ / b["eta_dis"]) * plan.dt_h)])
    slots = tuple(
        s.model_copy(update={"p_ch_mw": float(c), "p_dis_mw": float(d)})
        for s, c, d in zip(upd.pop("slots", plan.slots), pc, pd_, strict=True)
    )
    price = np.asarray([s.price_forecast_eur_mwh for s in slots])
    obj = float(np.sum(price * (pd_ - pc)) * plan.dt_h)
    return plan.model_copy(update={"slots": slots, "e_mwh": tuple(map(float, e)), "objective_da_eur": obj, **upd})


def powers(plan):
    return np.array([s.p_ch_mw for s in plan.slots]), np.array([s.p_dis_mw for s in plan.slots])


# --------------------------------------------------------------------------- solver


def test_draft_is_optimal_valid_and_respects_commitments(plan, snap):
    v = check(plan, snap)
    assert v.passed, v.failed
    assert [r.fcr_share for r in plan.reserves] == [0.8, 0, 0, 0, 0, 0.8]
    assert plan.reserves[3].afrr_pos_mw == 0.2 and plan.reserves[2].afrr_neg_mw == pytest.approx(0.1)
    assert plan.e_mwh[0] == 1.0 and plan.e_mwh[-1] == pytest.approx(1.4, abs=1e-9)
    assert plan.forecast_source == "xgb" and len(plan.slots) == 96


def test_plan_identity_is_deterministic_and_independent_of_the_snapshot_instant(plan):
    again = solve_plan(content("11:30"), "xgb", BAT, S.solver).plan
    assert again.sha256 == plan.sha256 and again.plan_id == plan.plan_id
    assert plan.plan_id.startswith("plan:") and len(plan.plan_id) == 21


def test_known_optimum_on_a_flat_price():
    # D-1 at a flat 50 EUR/MWh -> the lag forecast of D is flat: the only cost is the 0.4 MWh the day end adds.
    snap = content(src=sources(market_data=_flat_market()))
    r = solve_plan(snap, "xgb", BAT, S.solver)
    assert r.ok
    assert r.plan.objective_da_eur == pytest.approx(-50 * 0.4 / 0.95, abs=1e-6)
    assert check(r.plan, snap).passed


def _flat_market():
    from synthetic import market

    return market(override={D - dt.timedelta(days=1): 50.0})


def test_naive_source_solves_on_the_naive_rows(snap):
    r = solve_plan(snap, "naive", BAT, S.solver)
    assert r.ok and r.plan.forecast_source == "naive"
    assert [s.price_forecast_eur_mwh for s in r.plan.slots] == [x.forecast_eur_mwh for x in snap.naive.rows]
    assert check(r.plan, snap).passed


def test_refuses_before_reserve_results():
    assert solve_plan(content("09:30"), "xgb", BAT, S.solver).status == "reserves_pending"


def test_refuses_without_a_complete_forecast(snap):
    rows = list(snap.forecast.rows)
    rows[5] = rows[5].model_copy(update={"forecast_eur_mwh": None})
    holed = snap.model_copy(update={"forecast": snap.forecast.model_copy(update={"rows": tuple(rows)})})
    assert solve_plan(holed, "xgb", BAT, S.solver).status == "no_forecast"


def test_refuses_without_the_day_end_level():
    plan = plan_frame([D]).drop("e_end_day")
    assert solve_plan(content(plan=plan), "xgb", BAT, S.solver).status == "no_targets"


def test_day_end_level_is_hidden_before_the_fcr_gate():
    early = content("07:30")
    assert early.targets.e_start_mwh == 1.0 and early.targets.e_end_mwh is None
    assert content("08:00").targets.e_end_mwh == 1.4


def test_timeout_is_not_infeasible(snap):
    r = solve_plan(snap, "xgb", BAT, SolverRules(time_limit_s=1e-9))
    assert r.status == "timeout" and r.plan is None


def test_infeasible_limits(snap):
    # stored energy capped at 0.5 MWh while the plan must end at 1.4 MWh
    r = solve_plan(snap, "xgb", BAT, S.solver, Limits(e_max_mwh=(0.5,) * 96))
    assert r.status == "infeasible" and r.plan is None


def test_derate_below_the_committed_reserve_is_undeliverable(snap):
    caps = [1.0] * 96
    caps[2] = 0.5  # block 0 holds 0.8 x P of FCR
    r = solve_plan(snap, "xgb", BAT, S.solver, Limits(caps_mw=tuple(caps)))
    assert r.status == "commitment_undeliverable" and "first slot 2" in r.detail


def test_derate_is_respected(snap, plan):
    caps = np.ones(96)
    caps[68:80] = 0.3  # 17:00-20:00 local, block 4: no reserves
    r = solve_plan(snap, "xgb", BAT, S.solver, Limits(caps_mw=tuple(caps), sources=("asset:derate:v1",)))
    assert r.ok
    pc, pd_ = powers(r.plan)
    assert np.all(pc <= caps + 1e-9) and np.all(pd_ <= caps + 1e-9)
    assert r.plan.objective_da_eur <= plan.objective_da_eur + 1e-9
    assert r.plan.sha256 != plan.sha256  # the limits are part of the plan


def test_cycle_cap(snap, plan):
    r = solve_plan(snap, "xgb", BAT, S.solver, Limits(max_cycles=0.5, cycle_basis="discharge"))
    assert r.ok
    _, pd_ = powers(r.plan)
    assert pd_.sum() * 0.25 <= 0.5 * 2.0 + 1e-9


# --------------------------------------------------------------------------- validator: each rule can veto


def test_validator_vetoes_power_above_rating(plan, snap):
    pc, pd_ = powers(plan)
    t = int(np.flatnonzero((pc == 0) & (np.arange(96) // 16 == 4))[0])
    pd_[t] = 1.2
    assert "power_bounds" in check(rebuild(plan, pc, pd_), snap).failed


def test_validator_vetoes_simultaneous_charge_and_discharge(plan, snap):
    pc, pd_ = powers(plan)
    pc[70], pd_[70] = 0.1, 0.1
    assert "no_simultaneous" in check(rebuild(plan, pc, pd_), snap).failed


def test_validator_vetoes_an_inconsistent_energy_path(plan, snap):
    e = list(plan.e_mwh)
    e[40] += 0.01
    v = check(plan.model_copy(update={"e_mwh": tuple(e)}), snap)
    assert v.failed == ("energy_path",)


def test_validator_vetoes_occupancy_beyond_the_committed_reserve(plan, snap):
    pc, pd_ = powers(plan)
    pc[48:64], pd_[48:64] = 0.0, 0.0
    pd_[50] = 0.9  # block 3 holds 0.2 MW of positive aFRR
    pc[52] = 0.9 / 0.95**2  # put the energy back so the day end stays
    assert "reserve_power" in check(rebuild(plan, pc, pd_), snap).failed


def test_validator_vetoes_energy_outside_the_reserve_band(plan, snap):
    low = snap.model_copy(update={"targets": snap.targets.model_copy(update={"e_start_mwh": 0.1})})
    pc, pd_ = powers(plan)
    v = check(rebuild(plan, pc, pd_, e_start_mwh=0.1), low)  # FCR in block 0 needs 0.8 x 0.8 x 0.25 MWh
    assert "reserve_energy" in v.failed and "start_level" not in v.failed


def test_validator_vetoes_the_cycle_limit(plan, snap):
    tight = dict(BAT_DICT, max_cycles_per_day=0.05)
    assert check(plan, snap, tight).failed == ("cycle_limit",)


def test_validator_vetoes_a_changed_forecast(plan, snap):
    slots = list(plan.slots)
    slots[10] = slots[10].model_copy(update={"price_forecast_eur_mwh": slots[10].price_forecast_eur_mwh + 1})
    pc, pd_ = powers(plan)
    assert check(rebuild(plan, pc, pd_, slots=tuple(slots)), snap).failed == ("forecast_matches_snapshot",)


def test_validator_vetoes_changed_commitments(plan, snap):
    res = list(plan.reserves)
    res[3] = res[3].model_copy(update={"afrr_pos_mw": 0.1})
    assert check(plan.model_copy(update={"reserves": tuple(res)}), snap).failed == ("reserves_match_commitments",)


def test_validator_vetoes_start_end_and_objective(plan, snap):
    other = snap.model_copy(update={"targets": snap.targets.model_copy(update={"e_end_mwh": 1.0})})
    assert check(plan, other).failed == ("end_level",)
    assert check(plan.model_copy(update={"objective_da_eur": plan.objective_da_eur + 1}), snap).failed == ("objective",)


def test_validator_vetoes_a_plan_for_other_slots(plan, snap):
    short = plan.model_copy(update={"slots": plan.slots[:-1], "e_mwh": plan.e_mwh[:-1]})
    assert check(short, snap).failed == ("day_slots",)


def test_validator_vetoes_commitments_not_released(plan):
    v = check(plan, content("09:30"))
    assert "reserves_match_commitments" in v.failed


# --------------------------------------------------------------------------- independence

FORBIDDEN = ("copilot.solver", "bess.milp", "bess.core.markets", "bess.planning", "scipy")


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


@pytest.mark.parametrize("module", ["validator.py", "plan.py", "settings.py", "schemas.py", "hashing.py"])
def test_validator_modules_do_not_import_the_solver(module):
    bad = {m for m in _imports(SRC_DIR / module) if m.startswith(FORBIDDEN) or m.startswith("bess")}
    assert not bad


def test_importing_the_validator_loads_no_solver_code():
    code = (
        "import sys, copilot.validator; "
        f"bad = [m for m in sys.modules if m.startswith({FORBIDDEN!r})]; print(','.join(bad))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert out == ""
