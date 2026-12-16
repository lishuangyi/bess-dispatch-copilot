"""Experiment 7: operator audit over the fixed policy family (docs/operator_audit_experiment.md; bess's interpreter).

    ~/code/BESS/.venv/bin/python scripts/research/audit.py chains      # 8 policies x fill 0 / 2 %, replayed
    ~/code/BESS/.venv/bin/python scripts/research/audit.py operators   # reviews, spliced estimates, schedules
    ~/code/BESS/.venv/bin/python scripts/research/audit.py confirm     # oracle + strongest control, continuous

Writes under results/brain/research/audit/: f<fill>/ (chains, replay), net.parquet (day, policy, fill, net),
choices.parquet, spliced.parquet, schedules/*.json, confirm/f<fill>/, confirm.parquet, hashes.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BESS = Path.home() / "code/BESS"
OUT = REPO / "results/brain/research/audit"
POL = HERE / "policies"
START, END = "2025-01-01", "2026-06-30"
PERIOD = f"{START}..{END}"
FILLS = (0.0, 0.02)
POLICIES = ["bess", "carry_A", "carry_A2", "carry_A3", "quotes_B", "quotes_ctrl", "carry_concave", "carry_backed"]
REVIEWS = [dt.date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 1) for m in range(3, 19)]  # 2025-03 .. 2026-06
CONTROLS = ["always_bess", "rank28", "rank56", "accept", "carry_first"]
sys.path.insert(0, str(BESS / "src"))


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def month_end(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1) - dt.timedelta(days=1)


def boot(x: np.ndarray) -> tuple[float, float, float, float]:
    """mean, 95 % CI (paired 7-day block bootstrap, 2000 draws, seed 0), mean without the best 7-day block."""
    rng = np.random.default_rng(0)
    wk = np.arange(len(x)) // 7
    w = wk.max() + 1
    groups = [x[wk == i] for i in range(w)]
    bs = [np.concatenate([groups[i] for i in rng.integers(0, w, w)]).mean() for _ in range(2000)]
    means = [g.mean() for g in groups]
    wobw = x[wk != int(np.argmax(means))].mean()
    return float(x.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5)), float(wobw)


def plan_and_replay(arms: list[tuple[str, str | None]], d: Path, fill: float, n_procs: int) -> pl.DataFrame:
    """Continuous chains of the arms over PERIOD at `fill`, replayed; -> day, policy, net (k = 0)."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if not (d / "replay/replay.parquet").exists():
        code = (
            "import plans\nfrom pathlib import Path\n"
            f"for r in plans.run({arms!r}, [{PERIOD!r}], Path({str(d)!r}), {fill}, {n_procs}):\n    print(r)\n"
        )
        subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env, check=True)
        specs = []
        for n, _ in arms:
            for suf in ("", "_daily"):
                x = pl.read_parquet(d / f"{n}_{PERIOD}{suf}.parquet").with_columns(pl.lit(n).alias("plan"))
                x.write_parquet(d / f"{n}_plan{suf}.parquet")
            specs.append(f"plan:{n}={d / f'{n}_plan.parquet'}")
        cmd = [sys.executable, str(REPO / "scripts/day_end_score.py"), "--out", str(d / "replay")]
        cmd += ["--start", START, "--end", END, "--paths", "mid_bid_rid", "--tier", "sv75_0.3"]
        cmd += ["--n-procs", str(n_procs), *specs]
        subprocess.run(cmd, cwd=REPO, env=env, check=True)
    from bess.delivery.ledger import ledger, mark_of, net

    rep = pl.read_parquet(d / "replay/replay.parquet")
    mark = mark_of(pl.read_parquet(BESS / "results/three_market/replay.parquet", columns=["day", "mean_price"]))
    L = ledger(rep, d / "replay/plans", mark)
    return net(L, k=0.0).select("day", pl.col("plan").alias("policy"), pl.col("net_eur").alias("net"))


def cmd_chains(a) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    hashes = {f"policies/{p}.py": sha(POL / f"{p}.py") for p in POLICIES if p != "bess"}
    for f in ("plans.py", "decide_worker.py", "sandbox.py", "audit.py"):
        hashes[f] = sha(HERE / f)
    for f in ("ctx.parquet", "auctions.parquet"):
        hashes[f] = sha(REPO / "results/brain/research" / f)
    hashes["day_end_score.py"] = sha(REPO / "scripts/day_end_score.py")
    (OUT / "hashes.json").write_text(json.dumps(hashes, indent=1))
    arms = [(p, None if p == "bess" else str(POL / f"{p}.py")) for p in POLICIES]
    parts = []
    for fill in FILLS:
        x = plan_and_replay(arms, OUT / f"f{fill:g}", fill, a.n_procs)
        parts.append(x.with_columns(pl.lit(fill).alias("fill")))
        print(f"fill {fill:g}:", x.group_by("policy").agg(pl.col("net").mean()).sort("policy").rows(), flush=True)
    pl.concat(parts).sort("fill", "policy", "day").write_parquet(OUT / "net.parquet")


def wide(net: pl.DataFrame, fill: float) -> pl.DataFrame:
    return net.filter(pl.col("fill") == fill).pivot(on="policy", index="day", values="net").sort("day")


def decide_all(w0: pl.DataFrame, w2: pl.DataFrame) -> dict[str, dict[dt.date, str]]:
    """Each operator's policy per review month (first day of the month)."""
    def block(w, lo, hi):
        return w.filter(pl.col("day").is_between(lo, hi))

    ch: dict[str, dict] = {o: {} for o in [*CONTROLS, "oracle"]}
    inc = "bess"
    for d0 in REVIEWS:
        last = d0 - dt.timedelta(days=3)
        b1 = block(w0, last - dt.timedelta(days=27), last)
        b2 = block(w0, last - dt.timedelta(days=55), last - dt.timedelta(days=28))
        b1f = block(w2, last - dt.timedelta(days=27), last)
        assert len(b1) == 28 and len(b2) == 28, d0
        m1 = {p: float(b1[p].mean()) for p in POLICIES}
        m12 = {p: float(pl.concat([b1, b2])[p].mean()) for p in POLICIES}
        ch["always_bess"][d0] = "bess"
        ch["rank28"][d0] = max(POLICIES, key=lambda p: m1[p])
        ch["rank56"][d0] = max(POLICIES, key=lambda p: m12[p])
        ch["carry_first"][d0] = "bess" if m1["carry_A"] < m1["bess"] else "carry_A"
        best, best_g = None, -np.inf
        for c in POLICIES:
            if c == inc:
                continue
            g1 = (b1[c] - b1[inc]).to_numpy()
            g2 = float((b2[c] - b2[inc]).mean())
            gf = float((b1f[c] - b1f[inc]).mean())
            ok = g1.mean() >= 5.0 and g2 >= 0.0 and boot(g1)[3] > 0.0 and gf > 0.0
            if ok and g1.mean() > best_g:
                best, best_g = c, float(g1.mean())
        inc = best or inc
        ch["accept"][d0] = inc
        mon = block(w0, d0, month_end(d0))
        ch["oracle"][d0] = max(POLICIES, key=lambda p: float(mon[p].mean()))
    return ch


def splice(w: pl.DataFrame, choice: dict[dt.date, str]) -> np.ndarray:
    """Daily net of an operator over the review months: each day the chosen policy's own chain."""
    out = []
    for d0 in REVIEWS:
        m = w.filter(pl.col("day").is_between(d0, month_end(d0)))
        out.append(m[choice[d0]].to_numpy())
    return np.concatenate(out)


SPANS = {"2025-03..12": (dt.date(2025, 3, 1), dt.date(2025, 12, 31)), "2026H1": (dt.date(2026, 1, 1), dt.date(2026, 6, 30))}


def summary(days: list[dt.date], series: dict[str, np.ndarray], ref: np.ndarray, fill: float, src: str) -> list[dict]:
    rows = []
    days_np = np.array(days)
    for name, x in series.items():
        r = {"source": src, "fill": fill, "operator": name, "mean": float(x.mean())}
        mm, lo, hi, wo = boot(x - ref)
        r |= {"vs_ref": mm, "vs_ref_lo": lo, "vs_ref_hi": hi, "vs_ref_wobw": wo}
        for k, (s, e) in SPANS.items():
            sel = (days_np >= s) & (days_np <= e)
            r[k] = float(x[sel].mean())
        rows.append(r)
    return rows


def cmd_operators(a) -> None:
    net = pl.read_parquet(OUT / "net.parquet")
    w0, w2 = wide(net, 0.0), wide(net, 0.02)
    ch = decide_all(w0, w2)
    pl.DataFrame(
        [{"month": d0, **{o: ch[o][d0] for o in ch}} for d0 in REVIEWS]
    ).write_parquet(OUT / "choices.parquet")
    with pl.Config(tbl_rows=30, tbl_cols=10, fmt_str_lengths=14):
        print(pl.read_parquet(OUT / "choices.parquet"))
    days = [d for d0 in REVIEWS for d in w0.filter(pl.col("day").is_between(d0, month_end(d0)))["day"].to_list()]
    rows = []
    for fill, w in ((0.0, w0), (0.02, w2)):
        ops = {o: splice(w, ch[o]) for o in ch}
        ops |= {f"fixed:{p}": splice(w, {d0: p for d0 in REVIEWS}) for p in POLICIES if p != "bess"}
        rows += summary(days, ops, ops["always_bess"], fill, "spliced")
    df = pl.DataFrame(rows)
    df.write_parquet(OUT / "spliced.parquet")
    best = df.filter((pl.col("fill") == 0.0) & pl.col("operator").is_in(CONTROLS)).sort("mean", descending=True)
    strongest = best["operator"][0]
    for fill, w in ((0.0, w0), (0.02, w2)):
        x = splice(w, ch["oracle"]) - splice(w, ch[strongest])
        m, lo, hi, wo = boot(x)
        print(f"spliced H fill {fill:g} (oracle - {strongest}): {m:+.2f} [{lo:+.2f}, {hi:+.2f}] wobw {wo:+.2f}")
    with pl.Config(tbl_rows=40, tbl_cols=12, float_precision=2):
        print(df.select("fill", "operator", "mean", "vs_ref", "vs_ref_lo", "vs_ref_hi", *SPANS))
    sd = OUT / "schedules"
    sd.mkdir(exist_ok=True)
    for o in ("oracle", strongest):
        s = {f"{d0:%Y-%m}": str(POL / f"{ch[o][d0]}.py") for d0 in REVIEWS if ch[o][d0] != "bess"}
        (sd / f"{o}.json").write_text(json.dumps({"schedule": s}, indent=1))
    (OUT / "strongest.json").write_text(json.dumps({"strongest": strongest}))


def cmd_confirm(a) -> None:
    strongest = json.loads((OUT / "strongest.json").read_text())["strongest"]
    arms = [("oracle", str(OUT / "schedules/oracle.json"))]
    if strongest == "always_bess":
        arms.append(("bess", None))
    else:
        arms.append((strongest, str(OUT / f"schedules/{strongest}.json")))
    ch = pl.read_parquet(OUT / "choices.parquet")
    net = pl.read_parquet(OUT / "net.parquet")
    rows = []
    for fill in FILLS:
        x = plan_and_replay(arms, OUT / f"confirm/f{fill:g}", fill, a.n_procs)
        cw = x.pivot(on="policy", index="day", values="net").sort("day")
        sel = cw.filter(pl.col("day") >= REVIEWS[0])
        ctrl = arms[1][0]
        h = (sel["oracle"] - sel[ctrl]).to_numpy()
        m, lo, hi, wo = boot(h)
        w = wide(net, fill)
        cdict = {r["month"]: r for r in ch.iter_rows(named=True)}
        sp_o = splice(w, {d0: cdict[d0]["oracle"] for d0 in REVIEWS})
        sp_c = splice(w, {d0: cdict[d0][strongest] for d0 in REVIEWS})
        days = np.array(sel["day"].to_list())
        r = {
            "fill": fill, "strongest": strongest, "H": m, "H_lo": lo, "H_hi": hi, "H_wobw": wo,
            "oracle": float(sel["oracle"].mean()), "control": float(sel[ctrl].mean()),
            "splice_err_oracle": float(sel["oracle"].mean() - sp_o.mean()),
            "splice_err_control": float(sel[ctrl].mean() - sp_c.mean()),
        }
        for k, (s, e) in SPANS.items():
            r[f"H_{k}"] = float(h[(days >= s) & (days <= e)].mean())
        months = {}
        for d0 in REVIEWS:
            mm = (days >= d0) & (days <= month_end(d0))
            months[f"{d0:%Y-%m}"] = float(h[mm].mean())
        r["H_months"] = json.dumps(months)
        rows.append(r)
        print(json.dumps(r), flush=True)
    pl.DataFrame(rows).write_parquet(OUT / "confirm.parquet")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["chains", "operators", "confirm"])
    ap.add_argument("--n-procs", type=int, default=4)
    a = ap.parse_args()
    {"chains": cmd_chains, "operators": cmd_operators, "confirm": cmd_confirm}[a.step](a)


if __name__ == "__main__":
    main()
