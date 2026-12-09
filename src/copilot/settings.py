"""Site settings and artifact paths.

Configs live in the repository (configs/). Artifacts (market data, forecaster, bess plans) live outside it, under the
directory named by the environment variable BESS_ARTIFACT_ROOT; every artifact path in the config is relative to it.
"""

from __future__ import annotations

import os
from functools import cached_property
from pathlib import Path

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

    @classmethod
    def load(cls, name: str = "site_battery.yaml", config_dir: Path = CONFIG_DIR) -> SiteSettings:
        return cls.model_validate(load_yaml(config_dir / name))

    @cached_property
    def profile(self) -> dict:
        """The bess forecaster profile (vendored copy of configs/isea.yaml)."""
        return load_yaml(CONFIG_DIR / self.bess_profile)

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
