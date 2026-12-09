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


class SiteSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    site_id: str
    market_id: str
    bess_profile: str
    bess_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    artifacts: Artifacts
    release: Release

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
