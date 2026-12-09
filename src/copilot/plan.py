"""A day-ahead draft plan: the schedule the solver proposes, with everything it was solved on.

Data only: the solver writes plans and the independent validator reads them, and neither shares code with the other
through this module. A plan's identity is the hash of its content. It does not include the snapshot it was solved
on, so the same schedule kept on a newer snapshot keeps its plan hash; an approval binds both the plan hash and the
snapshot hash (brief 3.7).

Units: MW (grid side, >= 0 per direction), MWh (stored energy), EUR, EUR/MWh. `e_mwh` has one point more than
`slots`: the stored energy at the start of each slot and at the end of the day.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field

from copilot.hashing import sha256_obj
from copilot.schemas import Frozen, Sha256, UtcDatetime

N_BLOCKS = 6


class Limits(Frozen):
    """Asset and operator limits on top of the battery's own parameters, per slot of the day (None: none).

    `caps_mw`: available power per slot, both directions. `e_min_mwh` / `e_max_mwh`: stored-energy bounds at the end
    of each slot. `max_cycles`: a daily cycle cap on `cycle_basis`. `sources`: the event ids they come from."""

    caps_mw: tuple[float, ...] | None = None
    e_min_mwh: tuple[float, ...] | None = None
    e_max_mwh: tuple[float, ...] | None = None
    max_cycles: float | None = Field(default=None, ge=0)
    cycle_basis: Literal["stored_charge", "discharge"] | None = None
    sources: tuple[str, ...] = ()


class BlockReserve(Frozen):
    """Reserve commitments of one 4-hour block the plan was solved with (fixed before the DA gate)."""

    block: int = Field(ge=0, lt=N_BLOCKS)
    fcr_share: float = Field(ge=0, le=1)  # share of P_VL
    afrr_pos_mw: float = Field(ge=0)
    afrr_neg_mw: float = Field(ge=0)


class PlanSlot(Frozen):
    delivery_start_utc: UtcDatetime
    price_forecast_eur_mwh: float  # the price the schedule was optimised against
    p_ch_mw: float = Field(ge=0)
    p_dis_mw: float = Field(ge=0)

    @property
    def p_net_mw(self) -> float:
        """Day-ahead position: net injection, discharge positive."""
        return self.p_dis_mw - self.p_ch_mw


class Plan(Frozen):
    site_id: str
    delivery_day: dt.date
    resolution: Literal["hour", "quarterhour"]
    dt_h: float = Field(gt=0)
    forecast_source: Literal["xgb", "naive"]
    forecast_model_id: str
    forecast_sha256: Sha256  # hash of the forecast rows the schedule was optimised against
    e_start_mwh: float
    e_end_mwh: float | None  # None: free day end
    reserves: tuple[BlockReserve, ...] = Field(min_length=N_BLOCKS, max_length=N_BLOCKS)
    fcr_band_h: float  # PQ band of the day plus the planning margin, hours of P_VL
    reserves_relaxed: bool = False  # bess's fallback: committed MW x (1 - 1e-6) at a binding energy limit
    limits: Limits = Limits()
    rules: str
    slots: tuple[PlanSlot, ...] = Field(min_length=1)
    e_mwh: tuple[float, ...]
    objective_da_eur: float  # forecast-valued day-ahead revenue minus degradation; reserve pay is excluded

    @property
    def sha256(self) -> str:
        return sha256_obj(self)

    @property
    def plan_id(self) -> str:
        return f"plan:{self.sha256[:16]}"
