"""Load snapshot sources from the artifacts the pinned bess commands wrote (under $BESS_ARTIFACT_ROOT).

The installed bess package cannot locate its own configs/ directory (it resolves REPO_ROOT from its install path),
so nothing here calls bess helpers that read configs implicitly (resolve_market by id, profile_config,
forecaster_path, forecast_day). The market spec and the forecaster profile come from the vendored copies in
configs/bess/, and every file path is passed explicitly.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import polars as pl
from bess.forecasting.forward_fold import ForwardFoldXGB
from bess.forecasting.train import gate_forecaster
from bess.input.fcr import FCRPrices
from bess.input.markets import MarketSpec
from bess.input.prices import load_market_data

from copilot.hashing import sha256_file, sha256_obj
from copilot.settings import CONFIG_DIR, SiteSettings, artifact_path, load_yaml
from copilot.snapshot import AFRR_COLUMNS, FCR_COLUMNS, PLAN_COLUMNS, Sources


def market_spec(settings: SiteSettings) -> MarketSpec:
    entry = settings.market_entry()
    known = {k: v for k, v in entry.items() if k in MarketSpec.__dataclass_fields__}
    return MarketSpec(id=settings.market_id, **known)


def settings_sha256(settings: SiteSettings) -> str:
    """Hash of the site settings and the vendored bess configs they rely on."""
    vendored = {p.name: p.read_text(encoding="utf-8") for p in sorted((CONFIG_DIR / "bess").glob("*.yaml"))}
    return sha256_obj({"site": settings.model_dump(mode="json"), "bess_configs": vendored})


def load_sources(settings: SiteSettings, root: Path | None = None) -> Sources:
    a = settings.artifacts
    spec = market_spec(settings)
    if spec.publication_local != settings.release.da_publication_local:
        raise ValueError("release.da_publication_local disagrees with the bess market registry")
    market = load_market_data(spec, cache_dir=artifact_path(a.prices_dir, root))
    model_file = artifact_path(a.forecaster, root)
    base = ForwardFoldXGB.load(model_file)
    profile = load_yaml(CONFIG_DIR / settings.bess_profile)
    qh_start = spec.qh_start_date

    def make_forecaster():
        return gate_forecaster(profile, base, qh_start)

    def training_cutoff(decision_day):
        fold = base.fold_days.get(decision_day.year)  # bess: fold of the year of last_known + 1
        return dt.date.fromisoformat(fold[1]) if fold else None

    fc_id = f"xgb_forward_fold:{sha256_file(model_file)[:16]}+{profile.get('forecast_shape', 'ffill')}"
    fcr = FCRPrices.load(artifact_path(a.fcr_results, root)).df.select(FCR_COLUMNS)
    afrr = pl.read_parquet(artifact_path(a.afrr_results, root), columns=list(AFRR_COLUMNS))
    plan_path = artifact_path(a.plan, root)
    present = [c for c in PLAN_COLUMNS if c in pl.read_parquet_schema(plan_path)]  # each market's columns are
    plan = pl.read_parquet(plan_path, columns=present)  # required only when its results are released
    statement = None
    if a.plan_daily:
        statement = pl.read_parquet(artifact_path(a.plan_daily, root), columns=["day", "fcr_eur", "afrr_eur"])
    return Sources(
        market=market,
        make_forecaster=make_forecaster,
        forecaster_id=fc_id,
        qh_start=qh_start,
        fcr=fcr,
        afrr=afrr,
        plan=plan,
        training_cutoff=training_cutoff,
        statement=statement,
    )
