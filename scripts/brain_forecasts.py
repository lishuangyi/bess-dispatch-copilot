"""Hourly price forecasts of D (horizon 1) and D+1 (horizon 2) as known at the day-end decision for D (D-1 08:00).

Run with bess's interpreter (see scripts/day_end_score.py):

    PYTHONDONTWRITEBYTECODE=1 $BESS_ARTIFACT_ROOT/.venv/bin/python scripts/brain_forecasts.py \
        --start 2025-01-01 --end 2026-11-22 --out results/brain/inputs/forecasts.parquet

The information set is bess's own cut (MarketData.known_at at D-1 08:00 local: only delivery days published by
then, i.e. up to D-1) and the forward-fold XGB of bess's profile isea.yaml, hourly (the base model, without the
15-minute shape). Rows: decision day D, target day, horizon, hour index (local), forecast EUR/MWh.
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import polars as pl


def main(argv: list[str] | None = None) -> None:
    from bess.core import calendar as cal
    from bess.core.config import REPO_ROOT, forecaster_path, profile_config
    from bess.forecasting.forward_fold import ForwardFoldXGB
    from bess.input.markets import resolve_market
    from bess.input.prices import load_market_data

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--decision-local", default="08:00", help="decision time on D-1 (bess three-market first gate)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if REPO_ROOT in out.parents:
        raise SystemExit("refusing to write under the bess checkout")
    v2, base = profile_config("isea.yaml")
    spec = resolve_market(base)
    data = load_market_data(spec)
    fc = ForwardFoldXGB.load(forecaster_path(v2))
    rows, skipped = [], []
    d, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    while d <= end:
        t = cal.gate_closure_utc(d, a.decision_local)
        info = data.known_at(t, spec.publication_local)
        assert cal.local_date(info.hour.last_ts) < d, "a price of D is in the information set"
        for h, target in ((1, d), (2, d + dt.timedelta(days=1))):
            try:
                y = fc.predict(target, info, "hour", horizon=h)
            except (RuntimeError, ValueError) as e:
                skipped.append((str(d), h, str(e)))
                continue
            rows += [(d, target, h, k, float(v)) for k, v in enumerate(y)]
        d += dt.timedelta(days=1)
    df = pl.DataFrame(rows, schema=["day", "target", "horizon", "hour", "forecast_eur_mwh"], orient="row")
    out.parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(out)
    print(
        f"{df.select('day').n_unique()} decision days, {df.height} rows -> {out}; skipped {len(skipped)}: {skipped[:3]}"
    )


if __name__ == "__main__":
    main()
