"""Screen: can the daily aFRR energy-bid rule of fcr_share be chosen at the gate? Writes tier schedules for 2026 H1.

Decision after the DA results of D (D-1 ~13:00): realised DA prices of D, fcr_share's accepted aFRR capacity of D,
activations and replay results up to D-2. Walk-forward by month: train on the days settled two days before the month.
Selectors: the best static rule on the training days, the best rule of the last 7 / 28 settled days, and gradient
boosting on the gate features (switch when the predicted gain over sv75_0.3 exceeds 0 / 5 / 10 EUR). Inputs: the
per-rule replays of scripts/day_end_score.py --tier <rule> bess:fcr_share in results/brain/replay/tier_2025/<rule>
and tier_h1/<rule> (sv75_0.3 of 2025 from plansel_2025). Score the schedules with
day_end_score.py tiers:<name>=fcr_share:<schedule>.

    BESS_ARTIFACT_ROOT=... .venv/bin/python scripts/tier_screen.py
"""

import datetime as dt
from pathlib import Path

import numpy as np
import polars as pl
from sklearn.ensemble import GradientBoostingRegressor

from copilot.brain.situation import DE_HOLIDAYS, Inputs
from copilot.settings import SiteSettings, artifact_path
from copilot.solver import load_battery

ROOT = artifact_path(".").resolve()
OUT = Path("results/brain/replay/tier_sched")
TIERS = ["sv75_0.3", "sv50_0.3", "sv100_0.3", "sv75_0.15", "sv75_0.5", "m50"]
BASE = "sv75_0.3"
inp = Inputs(ROOT, Path("results/brain/inputs/forecasts.parquet"), load_battery(SiteSettings.load().battery_file))

nets = []
for per in ("tier_2025", "tier_h1"):
    for k in TIERS:
        f = Path(f"results/brain/replay/{per}/{k}/daily.parquet")
        if per == "tier_2025" and k == BASE:
            f = Path("results/brain/replay/plansel_2025/daily.parquet")
        x = pl.read_parquet(f).filter(pl.col("plan") == "fcr_share").select("day", "net_eur")
        nets.append(x.with_columns(pl.lit(k).alias("tier")))
N = pl.concat(nets).pivot(on="tier", index="day", values="net_eur").drop_nulls().sort("day")
NET = {r["day"]: r for r in N.iter_rows(named=True)}
plan = pl.read_parquet(ROOT / "results/three_market/plans/fcr_share_daily.parquet")
AW = {r[0]: r[1:] for r in plan.select("day", "afrr_pos_mw", "afrr_neg_mw", "fcr_blocks").iter_rows()}
act = pl.read_parquet(ROOT / "data/afrr/activated_qh_operational.parquet")
act = act.with_columns(pl.col("ts_utc").dt.convert_time_zone("Europe/Berlin").dt.date().alias("day"))
ACT = {r[0]: r[1:] for r in act.group_by("day").agg(pl.col("pos_mw").mean(), pl.col("neg_mw").mean()).iter_rows()}


def gain(d, k):
    r = NET.get(d)
    return None if r is None else r[k] - r[BASE]


def feats(d):
    p = inp.prices.get(d)
    st = inp.state.get(d)
    aw = AW.get(d)
    if p is None or st is None or aw is None or d - dt.timedelta(days=2) not in ACT:
        return None
    a2 = [ACT.get(d - dt.timedelta(days=2 + i)) for i in range(7)]
    a2 = [x for x in a2 if x is not None]
    lag = []
    for k in TIERS[1:]:
        g = [gain(d - dt.timedelta(days=2 + i), k) for i in range(7)]
        g = [x for x in g if x is not None]
        lag.append(np.mean(g) if g else 0.0)
    n = len(p)
    ev, mid = p[int(16 * n / 24) : int(21 * n / 24)].mean(), p[int(10 * n / 24) : int(16 * n / 24)].mean()
    w = inp.weather.get(("wind_speed_100m", 2, d))
    return [
        d.weekday(),
        int(d in DE_HOLIDAYS),
        d.month,
        p.mean(),
        p.std(),
        p.max() - p.min(),
        p.min(),
        p.max(),
        float((p < 0).sum()),
        ev - mid,
        *(x or 0.0 for x in aw),
        st["afrr_pos"] or 0.0,
        st["afrr_neg"] or 0.0,
        st["fcr"] or 0.0,
        np.mean([x[0] for x in a2]),
        np.mean([x[1] for x in a2]),
        *ACT[d - dt.timedelta(days=2)],
        w or 0.0,
        *lag,
    ]


days, X, G = [], [], []
for d in sorted(NET):
    x = feats(d)
    if x is None:
        continue
    days.append(d)
    X.append(x)
    G.append([gain(d, k) for k in TIERS])
days, X, G = np.array(days), np.array(X, float), np.array(G, float)
print(len(days), "days with features", days[0], days[-1])
sched = {n: [] for n in ("static", "roll7", "roll28", "ml0", "ml5", "ml10")}
for m in range(1, 7):
    a, b = dt.date(2026, m, 1), dt.date(2026, m + 1, 1)
    tr, te = days <= a - dt.timedelta(days=2), (days >= a) & (days < b)
    static = TIERS[int(np.argmax(G[tr].mean(0)))]
    models = [
        GradientBoostingRegressor(n_estimators=200, max_depth=2, learning_rate=0.05, subsample=0.8, random_state=0).fit(
            X[tr], G[tr, j]
        )
        for j in range(1, len(TIERS))
    ]
    pred = np.column_stack([np.zeros(te.sum())] + [mm.predict(X[te]) for mm in models])
    for i, d in enumerate(days[te]):
        sched["static"].append((d, static))
        for w, nm in ((7, "roll7"), (28, "roll28")):
            past = [d - dt.timedelta(days=2 + j) for j in range(w)]
            g = np.array([[gain(x, k) for k in TIERS] for x in past if x in NET])
            sched[nm].append((d, TIERS[int(np.argmax(g.mean(0)))] if len(g) else BASE))
        best = int(np.argmax(pred[i]))
        for thr, nm in ((0, "ml0"), (5, "ml5"), (10, "ml10")):
            sched[nm].append((d, TIERS[best] if pred[i, best] > thr else BASE))
    print(m, "static", static)
OUT.mkdir(parents=True, exist_ok=True)
for nm, v in sched.items():
    df = pl.DataFrame(v, schema=["day", "tier"], orient="row")
    df.write_parquet(OUT / f"{nm}.parquet")
    # approximate (state not carried) gain from the per-tier replays
    approx = np.mean([gain(d, k) for d, k in v if gain(d, k) is not None])
    print(f"{nm:7s} approx {approx:+.2f} EUR/day vs {BASE};", df["tier"].value_counts().sort("tier").to_dicts())
