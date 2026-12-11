"""Experiment 3: quote files for the arms of the step 1 screen (docs/bidding_experiment.md).

The menu of a product is bess's own walk-forward quantile bid shifted by k quantile steps, k in SHIFTS (bess.bidding:
bid_tau = ref exp(q_tau - 0.05); bess quotes tau* = argmax bid_tau (1 - tau)); a shift is clipped to the 19 levels.

Arms written to <out>/<name>.parquet (day, dir, block, quote, shift):
  shift0         bess's quote (must reproduce fcr_share)
  static<k>      shift k on every product (the best static shift on 2025 is chosen by `--fit 2025`)
  oracle         hindsight: per product the highest menu quote accepted at the realised marginal x (1 - fill), else
                 the lowest (an upper bound of the menu, not a competitor)

    $BESS_ARTIFACT_ROOT/.venv/bin/python scripts/bid_quotes.py --out results/brain/bids/quotes \
        --start 2026-03-25 --end 2026-06-30 [--fill 0.02]
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

import numpy as np
import polars as pl

TAUS = np.round(np.arange(0.05, 0.951, 0.05), 2)
OFFSET = -0.05
SHIFTS = (-4, -2, 0, 2, 4)


def menu(W: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """(quotes per row x shift, bess's level per row)."""
    Q = W.select([f"q{j:02d}" for j in range(len(TAUS))]).to_numpy()
    B = W["ref"].to_numpy()[:, None] * np.exp(Q + OFFSET)
    js = np.argmax(B * (1.0 - TAUS[None, :]), axis=1)
    cols = [B[np.arange(len(B)), np.clip(js + k, 0, len(TAUS) - 1)] for k in SHIFTS]
    return np.stack(cols, axis=1), js


def revenue(q: np.ndarray, m: np.ndarray, fill: float) -> np.ndarray:
    """EUR per MW and product (4 h), pay-as-bid."""
    return 4.0 * q * (q <= m * (1 - fill) + 1e-9)


def main(argv: list[str] | None = None) -> None:
    from bess.core.config import REPO_ROOT as ROOT

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--fill", type=float, default=0.0)
    ap.add_argument("--fit", default="2025", help="year on which the static shift is chosen")
    a = ap.parse_args(argv)
    out = Path(a.out).resolve()
    if ROOT in out.parents or out == ROOT:
        raise SystemExit("refusing to write under the bess checkout")
    out.mkdir(parents=True, exist_ok=True)
    W = pl.read_parquet(ROOT / "results/bidding/afrr_capacity_bids.parquet").sort("day", "dir", "block")
    M, _ = menu(W)
    assert np.allclose(M[:, SHIFTS.index(0)], W["bid"].to_numpy(), rtol=1e-6), "shift 0 is not bess's quote"
    m = W["m"].to_numpy()
    yr = W["day"].dt.year().to_numpy() == int(a.fit)
    fit = {
        k: float(revenue(M[yr, i], m[yr], a.fill).sum()) / len(np.unique(W["day"].to_numpy()[yr]))
        for i, k in enumerate(SHIFTS)
    }
    k_static = max(fit, key=fit.get)
    print(f"static shift on {a.fit} (EUR/day per MW in every product): {fit} -> {k_static}")
    win = W["day"].is_between(dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)).to_numpy()
    keys = W.select("day", "dir", "block").filter(pl.Series(win))
    Mw, mw = M[win], m[win]
    R = revenue(Mw, mw[:, None], a.fill)
    best = np.where(R.max(axis=1) > 0, np.argmax(R, axis=1), 0)
    arms = {
        "shift0": np.full(len(Mw), SHIFTS.index(0)),
        f"static{k_static:+d}": np.full(len(Mw), SHIFTS.index(k_static)),
        "oracle": best,
    }
    for name, idx in arms.items():
        keys.with_columns(
            pl.Series("quote", Mw[np.arange(len(Mw)), idx]), pl.Series("shift", np.asarray(SHIFTS)[idx])
        ).write_parquet(out / f"{name}.parquet")
        print(f"{name}: {R[np.arange(len(Mw)), idx].sum() / keys['day'].n_unique():.1f} EUR/day per MW")


if __name__ == "__main__":
    main()
