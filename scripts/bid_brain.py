"""Experiment 3, step 2: run a quoting policy over a period and score its quotes fast (docs/bidding_experiment.md).

    BESS_ARTIFACT_ROOT=... .venv/bin/python scripts/bid_brain.py run --policy llm-think --model qwen_ls \
        --mode record --start 2026-03-25 --end 2026-06-30 --tag dev
    ... run --policy learner | shift0 | static-2 ...
    ... run --policy llm-think-tool ...   (experiment 4: the learner's estimates in the brief)
    ... fast results/brain/bids/runs/dev/*.parquet

`run` writes results/brain/bids/runs/<tag>/<policy>.parquet (day, dir, block, shift, quote: a quotes file for
scripts/bid_plans.py) and a .jsonl decision log. `fast` scores quotes at 1 MW in every product (pay-as-bid against
the realised marginal; no plan, no replay) from 2026-04-01 on: development feedback only; the confirmatory score is
bid_plans.py + day_end_score.py.

learner: walk-forward by month; per product a gradient-boosting classifier of the highest accepted shift (none, -4,
-2, 0, +2, +4) on the same gate-time inputs the model sees (no own feedback: bess's quote history instead), trained on
every product-day from 2024-01-08 (first weather) up to two days before the month; the quote maximises
quote x P(accepted).
"""

from __future__ import annotations

import argparse
import datetime as dt
import math
from pathlib import Path

import numpy as np
import polars as pl

from copilot.brain import bidding as bd
from copilot.settings import SiteSettings, artifact_path

OUT = Path("results/brain/bids")
SCORE_FROM = dt.date(2026, 4, 1)


def _log(x, base):
    return math.log(x / base) if x is not None and base and x > 0 and base > 0 else np.nan


def features(s: bd.BidSituation) -> list[list[float]]:
    rows = []
    for i, p in enumerate(s.products):
        q0 = p.menu[0]
        r = [i // 6, i % 6, *[_log(p.menu[k], q0) for k in (-4, -2, 2, 4)], math.log(q0) if q0 > 0 else np.nan]
        r += [_log(m, q0) for m in p.marginals] + [_log(p.avg_1, q0), _log(p.min_1, q0)]
        r += [s.day.weekday(), float(s.holiday is not None), s.da_1["mean"], s.da_1["min"], s.da_1["neg_hours"]]
        r += [_log(s.solar[0], s.solar[1]), _log(s.wind[0], s.wind[1])]
        rows.append(r)
    return rows


def label(s: bd.BidSituation, cap: dict) -> list[int | None]:
    """Class of the highest accepted shift (0 = none, 1.. = SHIFTS index + 1); None without a marginal."""
    out = []
    for i, p in enumerate(s.products):
        m = cap.get((s.day, bd.DIRS[i // 6], i % 6))
        if m is None:
            out.append(None)
            continue
        acc = [j for j, k in enumerate(bd.SHIFTS) if p.menu[k] <= m + 1e-9]
        out.append(max(acc) + 1 if acc else 0)
    return out


class Learner:
    name = "learner"

    def __init__(self, inp: bd.BidInputs, cap: dict, first: dt.date = dt.date(2024, 1, 8)):
        self.inp, self.cap, self.first = inp, cap, first
        self.month, self.clf = None, None
        self.cache: dict = {}

    def _rows(self, d):
        if d not in self.cache:
            s = self.inp.situation(d)
            self.cache[d] = (features(s), label(s, self.cap))
        return self.cache[d]

    def _fit(self, month: dt.date):
        from sklearn.ensemble import HistGradientBoostingClassifier

        X, y = [], []
        d = self.first
        while d <= month - dt.timedelta(days=2):
            if self.inp.available(d):
                f, lab = self._rows(d)
                for fi, li in zip(f, lab, strict=True):
                    if li is not None:
                        X.append(fi)
                        y.append(li)
            d += dt.timedelta(days=1)
        self.clf = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_depth=4, random_state=0)
        self.clf.fit(np.asarray(X, float), np.asarray(y))
        print(f"  learner fitted for {month}: {len(y)} product-days", flush=True)

    def probs(self, s: bd.BidSituation) -> list[dict]:
        """Per product: shift -> P(accepted) = P(the highest accepted shift is this one or higher)."""
        m0 = s.day.replace(day=1)
        if self.month != m0:
            self._fit(m0)
            self.month = m0
        P = self.clf.predict_proba(np.asarray(features(s), float))
        cls = list(self.clf.classes_)
        out = []
        for i in range(len(s.products)):
            pc = {c: P[i, cls.index(c)] if c in cls else 0.0 for c in range(len(bd.SHIFTS) + 1)}
            n = len(bd.SHIFTS) + 1
            out.append({k: float(sum(pc[c] for c in range(j + 1, n))) for j, k in enumerate(bd.SHIFTS)})
        return out

    def annotate(self, s: bd.BidSituation) -> None:
        """Experiment 4: the learner as the model's tool."""
        for p, pa in zip(s.products, self.probs(s), strict=True):
            p.tool = pa

    def choose(self, s: bd.BidSituation) -> bd.Choice:
        shifts = {}
        for p, pa in zip(s.products, self.probs(s), strict=True):
            ev = {k: p.menu[k] * pa[k] for k in bd.SHIFTS}
            shifts[p.name] = max(ev, key=lambda k: (ev[k], -abs(k)))
        return bd.Choice(shifts, {})


def _cap(root: Path) -> dict:
    c = pl.read_parquet(root / "data/afrr/afrr_capacity_de.parquet")
    return {(r[0], r[1], int(r[2])): r[3] for r in c.select("day", "direction", "block", "marginal").iter_rows()}


def fast(files: list[Path]) -> None:
    root = artifact_path(".").resolve()
    cap = _cap(root)
    base = None
    for f in files:
        q = pl.read_parquet(f).filter(pl.col("day") >= SCORE_FROM)
        rev = [
            4.0 * qt * (qt <= (cap.get((d, "POS" if di == 1 else "NEG", b)) or -1) + 1e-9)
            for d, di, b, qt in q.select("day", "dir", "block", "quote").iter_rows()
        ]
        daily = q.with_columns(pl.Series("rev", rev)).group_by("day").agg(pl.col("rev").sum()).sort("day")
        line = f"{f.stem:24s} {daily.height:3d} days {daily['rev'].mean():8.1f} EUR/day per MW"
        sh = q["shift"].value_counts().sort("shift")
        line += "  shifts " + " ".join(f"{k:+d}:{n}" for k, n in sh.iter_rows())
        if base is None:
            base = daily
        else:
            j = daily.join(base, on="day", suffix="_b")
            line += f"  vs {files[0].stem}: {(j['rev'] - j['rev_b']).mean():+.1f}"
        print(line)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--policy", required=True, help="llm | llm-think | llm-think-tool | learner | shift0 | static<k>")
    r.add_argument("--model", default="qwen_ls")
    r.add_argument("--mode", default="replay", choices=["replay", "record", "live"])
    r.add_argument("--start", required=True)
    r.add_argument("--end", required=True)
    r.add_argument("--tag", required=True)
    f = sub.add_parser("fast")
    f.add_argument("files", nargs="+", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "fast":
        return fast(a.files)
    root = artifact_path(".").resolve()
    inp = bd.BidInputs(root)
    if a.policy == "shift0":
        pol = bd.Static(0)
    elif a.policy.startswith("static"):
        pol = bd.Static(int(a.policy.removeprefix("static")))
    elif a.policy == "learner":
        pol = Learner(inp, _cap(root))
    else:
        from copilot.classifiers import OllamaClient, Recording

        m = SiteSettings.load().notices.models[a.model]
        client = OllamaClient(a.model, m, Recording(OUT / "recordings" / f"bids_{a.model}.jsonl"), a.mode)
        tool = Learner(inp, _cap(root)) if a.policy.endswith("-tool") else None
        pol = bd.Model(client, think="-think" in a.policy, tool=tool)
    out = OUT / "runs" / a.tag
    out.mkdir(parents=True, exist_ok=True)
    df = bd.run(pol, inp, dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end), out / f"{pol.name}.jsonl")
    df.write_parquet(out / f"{pol.name}.parquet")
    print(f"{pol.name}: {df['day'].n_unique()} days -> {out / pol.name}.parquet")


if __name__ == "__main__":
    main()
