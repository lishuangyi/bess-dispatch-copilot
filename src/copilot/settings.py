"""Site settings and artifact paths.

Configs live in the repository (configs/). Artifacts (market data, forecaster, bess plans) live outside it, under the
directory named by the environment variable BESS_ARTIFACT_ROOT; every artifact path in the config is relative to it.
"""

from __future__ import annotations

import datetime as dt
import os
from functools import cached_property
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

CONFIG_DIR = Path(__file__).resolve().parents[2] / "configs"
ARTIFACT_ENV = "BESS_ARTIFACT_ROOT"


class Artifacts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prices_dir: str
    forecaster: str
    fcr_results: str
    afrr_results: str
    plan: str
    plan_daily: str | None = None  # bess's daily settlement of the plan (reserve legs for the simulated statement)


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    da_gate_local: str = "12:00"
    da_publication_local: str = "13:00"
    fcr_gate_local: str = "08:00"
    fcr_results_local: str = "08:30"
    afrr_gate_local: str = "09:00"
    afrr_results_local: str = "10:00"


class Clock(BaseModel):
    """Deadlines the replay clock fires on D-1 (local time); a missing fact produces no event, so these do."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    forecast_deadline_local: str = "10:30"
    approval_reminder_local: str = "11:45"
    escalation_respond_by_local: str = "11:30"


class ReadinessRules(BaseModel):
    """Forecast-readiness thresholds. Lock them on development days only."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "forecast_readiness/1"
    window_days: int = Field(default=14, ge=1)
    min_valid_days: int = Field(default=7, ge=1)
    max_mae_ratio: float = Field(default=1.10, gt=0)  # XGB rolling MAE / seasonal-naive rolling MAE


class SolverRules(BaseModel):
    """Draft solver: bess's stage-two day-ahead re-solve with the reserve commitments fixed."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "solver/1"
    time_limit_s: float = Field(default=30.0, gt=0)
    mip_rel_gap: float = Field(default=1e-9, ge=0)
    fcr_margin_h: float = Field(default=0.125, ge=0)  # planning margin inside the PQ band (bess three_market.yaml)
    day_end: Literal["plan_level", "free"] = "plan_level"  # plan_level: the candidate plan's pre-gate day-end level


class FcrBand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    valid_from: dt.date | None = None  # delivery days from this date on (None: since always)
    hours: float = Field(gt=0)


class ValidatorRules(BaseModel):
    """Independent plan checks. The reserve rules are restated here from the PQ conditions, not taken from bess, so
    the validator does not share the solver's formulation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "validator/1"
    tol_mw: float = Field(default=1e-6, gt=0)
    tol_mwh: float = Field(default=1e-5, gt=0)
    tol_eur: float = Field(default=1e-4, gt=0)
    fcr_power_factor: float = Field(default=1.25, gt=1)  # P_max >= 1.25 x P_VL (PQ eq. 3.9)
    fcr_band: tuple[FcrBand, ...] = (FcrBand(hours=0.25), FcrBand(valid_from=dt.date(2026, 10, 7), hours=1 / 3))
    afrr_energy_h: float = Field(default=1.0, gt=0)  # PQ 60-minute rule per direction

    def band_hours(self, day: dt.date) -> float:
        valid = [b for b in self.fcr_band if b.valid_from is None or b.valid_from <= day]
        if not valid:
            raise ValueError(f"no FCR band rule for {day}")
        return max(valid, key=lambda b: b.valid_from or dt.date.min).hours


class ApprovalRules(BaseModel):
    """Approval queue. A draft is approved by a human in an allowed role; it expires at the DA gate."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "draft_approval/1"
    approver_roles: tuple[Literal["operator", "asset_manager", "trader"], ...] = ("trader",)
    escalation_owner: Literal["operator", "asset_manager", "trader"] = "operator"  # a blocked draft goes to


class EscalationRules(BaseModel):
    """What happens to an escalation nobody answers (escalation_fallback/1).

    follow_up_local  still open: escalate again, to the first of `follow_up_roles` that is not the first owner,
                     answer needed by the fallback time
    fallback_local   still open: apply the conservative value if the escalated item carries one and is authorised -
                     a notice's own available_mw over its own period (never a notice naming another asset's EIC),
                     a form as submitted without its note (submitter allowed to set limits, the site's asset); the
                     re-planned draft still needs a human approval. Anything else stays open and is named in the
                     gate record."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "escalation_fallback/1"
    enabled: bool = True
    follow_up_roles: tuple[Literal["operator", "asset_manager", "trader"], ...] = ("asset_manager", "operator")
    follow_up_local: str = "11:30"
    fallback_local: str = "11:40"


class FormRules(BaseModel):
    """Which operator policy forms apply as limits. A form with a free-text note never applies by itself."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    limit_roles: tuple[Literal["operator", "asset_manager", "trader"], ...] = ("asset_manager", "operator")
    intake_version: str = "form_intake/1"
    note_method: str = "rules"  # "rules" (escalate every note) or a chat model key of notices.models
    escalation_owner: Literal["operator", "asset_manager", "trader"] = "asset_manager"


class ExceptionRules(BaseModel):
    """Pre-gate exception node (rules baseline). Lock `min_uplift_eur` on development days only."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "pre_gate_exception/1"
    min_uplift_eur: float = Field(default=25.0, ge=0)  # re-plan a still-valid draft only above this gain
    escalation_owner: Literal["operator", "asset_manager", "trader"] = "asset_manager"


class SiteIdentity(BaseModel):
    """How third parties name the site in notices (synthetic identifiers, not real EIC codes)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    eic: tuple[str, ...] = ()  # the site's own unit and its dedicated grid connection
    names: tuple[str, ...] = ()  # names a publisher may write instead of an EIC (matched as whole words)
    description: str = ""  # one plain sentence for the model classifiers: what the site is and where it connects


class ModelSettings(BaseModel):
    """A local model behind the triage adapter. `digest` pins the model (Ollama: its digest; llama.cpp: the GGUF
    file's SHA-256); a recorded reply is used only for the same model, digest and request.

    backend ollama    the Ollama service (development)
    backend llamacpp  a pinned llama-server (sealed runs): one slot, no continuous batching, no prompt cache, no
                      thinking; `build` must match the server's build_info"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    digest: str = Field(pattern=r"^[0-9a-f]{12,64}$")
    api: Literal["chat", "systemone"]
    backend: Literal["ollama", "llamacpp"] = "ollama"
    build: str | None = None
    base_url: str = "http://localhost:11434"
    timeout_s: float = Field(default=300.0, gt=0)
    seed: int = 0


class NoticeRules(BaseModel):
    """Notice triage. `method` picks the label source (rules or a local model); the field checks after it are code
    and the same for every method. `min_adopt_probability` (systemone models only): an adopt scored below it becomes
    escalate. Lock thresholds on the development set only."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "notice_triage/2"
    method: str = "rules"  # "rules" or a key of `models`
    escalation_owner: Literal["operator", "asset_manager", "trader"] = "operator"
    site: SiteIdentity = SiteIdentity()
    models: dict[str, ModelSettings] = Field(default_factory=dict)
    min_adopt_probability: float = Field(default=0.0, ge=0, le=1)


class ReconRules(BaseModel):
    """Reconciliation against the frozen draft. Tolerances are absolute; a forecast price differing from the clearing
    price is normal and never a discrepancy."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str = "reconciliation/1"
    tol_mw: float = Field(default=1e-6, gt=0)
    tol_mwh: float = Field(default=1e-6, gt=0)
    tol_price: float = Field(default=1e-6, gt=0)
    tol_eur: float = Field(default=0.01, gt=0)
    da_result_deadline_local: str = "13:30"  # on D-1: no DA result by then -> wait
    settlement_deadline_local: str = "12:00"  # on D+1: no statement by then -> wait
    escalation_owner: Literal["operator", "asset_manager", "trader"] = "asset_manager"


class SiteSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    site_id: str
    market_id: str
    bess_profile: str
    bess_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    artifacts: Artifacts
    release: Release
    clock: Clock = Clock()
    readiness: ReadinessRules = ReadinessRules()
    solver: SolverRules = SolverRules()
    validator: ValidatorRules = ValidatorRules()
    approval: ApprovalRules = ApprovalRules()
    forms: FormRules = FormRules()
    escalations: EscalationRules = EscalationRules()
    exception: ExceptionRules = ExceptionRules()
    notices: NoticeRules = NoticeRules()
    reconciliation: ReconRules = ReconRules()

    @classmethod
    def load(cls, name: str = "site_battery.yaml", config_dir: Path = CONFIG_DIR) -> SiteSettings:
        return cls.model_validate(load_yaml(config_dir / name))

    @cached_property
    def profile(self) -> dict:
        """The bess forecaster profile (vendored copy of configs/isea.yaml)."""
        return load_yaml(CONFIG_DIR / self.bess_profile)

    @property
    def battery_file(self) -> Path:
        """The vendored battery parameters the bess profile names."""
        return CONFIG_DIR / "bess" / self.profile["battery"]

    def market_entry(self) -> dict:
        return load_yaml(CONFIG_DIR / "bess" / "markets.yaml")["markets"][self.market_id]


def load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def artifact_root(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    root = env.get(ARTIFACT_ENV)
    if not root:
        raise RuntimeError(f"set {ARTIFACT_ENV} to the directory holding the bess artifacts (data/, models/, results/)")
    path = Path(root).expanduser()
    if not path.is_dir():
        raise RuntimeError(f"{ARTIFACT_ENV} does not name a directory")
    return path


def artifact_path(rel: str, root: Path | None = None) -> Path:
    if Path(rel).is_absolute():
        raise ValueError("artifact paths in configs must be relative to the artifact root")
    return (root or artifact_root()) / rel
