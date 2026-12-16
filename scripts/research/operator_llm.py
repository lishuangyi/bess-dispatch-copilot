"""Experiment 7b: an LLM operator chooses next month's policy from the fixed family (docs/operator_audit_experiment.md).

    ~/code/BESS/.venv/bin/python scripts/research/operator_llm.py components        # ledger split per policy/day
    .venv/bin/python scripts/research/operator_llm.py decide --arm qwen              # 16 reviews, recorded replies
    .venv/bin/python scripts/research/operator_llm.py decide --arm haiku             # comparison arm
    ~/code/BESS/.venv/bin/python scripts/research/operator_llm.py score             # continuous chains + replay

The packet is built by fixed code from settled data only (days up to D0 - 3 for the month starting D0): each
policy's own shadow-chain replay (the audit's chains) and market indicators. The model answers {assessment, policy};
a floor then applies (the chosen policy earned less than bess over the last 28 settled days -> bess). An invalid or
failed reply falls back to the control's choice (carry_first). No absolute date is shown, only the month of the year.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import polars as pl

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RES = REPO / "results/brain/research"
AUD = RES / "audit"
OUT = RES / "operator"
POLICIES = ["bess", "carry_A", "carry_A2", "carry_A3", "quotes_B", "quotes_ctrl", "carry_concave", "carry_backed"]
REVIEWS = [dt.date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 1) for m in range(3, 19)]
PROMPT_VERSION = "operator/1"
HAIKU = "claude-haiku-5-5"
COLS = {
    "net": "net",
    "da_eur": "DA",
    "afrr_eur": "aFRR cap",
    "afrr_energy_eur": "aFRR energy",
    "fcr_eur": "FCR",
    "c0_eur": "recovery cost",
}

SYSTEM = """You operate a 1 MW / 2 MWh battery in Germany. It earns from FCR, aFRR capacity (upward POS and downward \
NEG, six 4-hour blocks a day, pay-as-bid), aFRR energy and day-ahead (DA) energy. Every day a fixed planner bids \
with one policy from a fixed family. Once a month you choose the policy for the next month. You see settled results \
of every policy (each runs as a shadow on the same days, so they are directly comparable) and market indicators. You \
cannot change the policies or write code. After your choice a floor applies: if the chosen policy earned less than \
bess over the last 28 settled days, bess is used instead.

Policies:
- bess: the baseline. Plans each day alone; energy left at midnight has no value, so it ends days nearly empty and \
almost never offers POS reserve at 20-24 h or 0-4 h; it sells the evening DA peak instead.
- carry_A: keeps about 1 MWh over midnight: POS 20-24 h offers are sized as if worth an extra 0.5 x the previous \
day's mean DA price + the POS 0-4 h price. Gains overnight aFRR capacity, gives up evening DA sales.
- carry_A2: the same idea with a smaller DA term (mean DA / 3.8).
- carry_A3: the same idea with the largest credit: 1.5 x (POS 0-4 h price + 0.28 x NEG 0-4 h price + 0.28 x mean DA).
- carry_concave: values energy left at midnight (POS 0-4 h price and the DA level) only up to the 1.05 MWh that back \
1 MW overnight; the solver weighs it against the day's forecast evening prices, so it carries less when evenings pay.
- carry_backed: carry_A, but offers half as much NEG reserve at 20-24 h and 0-4 h (a charged battery has less room \
to absorb energy).
- quotes_B: bess's sizing; quotes picked from a learner's acceptance estimates (slightly lower quotes).
- quotes_ctrl: learner-based quotes with per-product shifts and larger reserve offers.

Goal: the highest net EUR next month. Work out which market conditions drive each policy's recent result and \
whether they are likely to hold next month, then choose. Answer with a short assessment and the policy id."""

SCHEMA = {
    "type": "object",
    "properties": {
        "assessment": {"type": "string", "maxLength": 600},
        "policy": {"type": "string", "enum": POLICIES},
    },
    "required": ["assessment", "policy"],
    "additionalProperties": False,
}


def month_end(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1) - dt.timedelta(days=1)


def cmd_components(a) -> None:
    sys.path.insert(0, str(Path.home() / "code/BESS/src"))
    from bess.delivery.ledger import ledger, mark_of, net

    mark = mark_of(
        pl.read_parquet(Path.home() / "code/BESS/results/three_market/replay.parquet", columns=["day", "mean_price"])
    )
    parts = []
    for fill in (0.0, 0.02):
        d = AUD / f"f{fill:g}"
        L = ledger(pl.read_parquet(d / "replay/replay.parquet"), d / "replay/plans", mark)
        n = net(L, k=0.0).select("day", "plan", "net_eur")
        x = L.select("day", "plan", *[c for c in COLS if c != "net"], "e_end_mwh", "afrr_unbacked_neg_mwh")
        parts.append(x.join(n, on=["day", "plan"]).rename({"net_eur": "net"}).with_columns(pl.lit(fill).alias("fill")))
    OUT.mkdir(parents=True, exist_ok=True)
    pl.concat(parts).sort("fill", "plan", "day").write_parquet(OUT / "components.parquet")
    print("components:", pl.read_parquet(OUT / "components.parquet").shape)


def market() -> pl.DataFrame:
    """Daily indicators: DA mean and max - mean (from the next day's context: D-1 prices), aFRR marginals."""
    c = pl.read_parquet(RES / "ctx.parquet", columns=["day", "dir", "block", "da_mean", "da_max"])
    da = (
        c.filter((pl.col("dir") == "POS") & (pl.col("block") == 0))
        .select((pl.col("day") - pl.duration(days=1)).alias("day"), "da_mean", "da_max")
        .with_columns((pl.col("da_max") - pl.col("da_mean")).alias("da_peak"))
    )
    au = pl.read_parquet(RES / "auctions.parquet")
    wide = au.with_columns((pl.col("dir") + pl.col("block").cast(str)).alias("p")).pivot(
        on="p", index="day", values="marginal"
    )
    wide = wide.with_columns(((pl.col("POS1") + pl.col("POS2") + pl.col("POS3") + pl.col("POS4")) / 4).alias("POS1_4"))
    return da.join(wide.select("day", "POS5", "POS0", "POS1_4", "NEG5", "NEG0"), on="day", how="inner").sort("day")


MKT = {
    "da_mean": "DA mean price, EUR/MWh",
    "da_peak": "DA daily max - mean, EUR/MWh",
    "POS5": "aFRR POS 20-24 h clearing price, EUR/MW/h",
    "POS0": "aFRR POS 0-4 h clearing price, EUR/MW/h",
    "POS1_4": "aFRR POS 4-20 h clearing price (mean), EUR/MW/h",
    "NEG5": "aFRR NEG 20-24 h clearing price, EUR/MW/h",
    "NEG0": "aFRR NEG 0-4 h clearing price, EUR/MW/h",
}


def packet(d0: dt.date, comp: pl.DataFrame, mk: pl.DataFrame, current: str, months_on: int) -> tuple[str, dict]:
    last = d0 - dt.timedelta(days=3)
    b1 = (last - dt.timedelta(days=27), last)
    b2 = (last - dt.timedelta(days=55), last - dt.timedelta(days=28))
    y1 = (b1[0] - dt.timedelta(days=364), b1[1] - dt.timedelta(days=364))

    def win(df, w):
        return df.filter(pl.col("day").is_between(*w))

    c0, c2 = comp.filter(pl.col("fill") == 0.0), comp.filter(pl.col("fill") == 0.02)
    m1 = win(c0, b1).group_by("plan").agg([pl.col(c).mean() for c in [*COLS, "e_end_mwh", "afrr_unbacked_neg_mwh"]])
    m1 = {r["plan"]: r for r in m1.iter_rows(named=True)}
    m2 = {r["plan"]: r["net"] for r in win(c0, b2).group_by("plan").agg(pl.col("net").mean()).iter_rows(named=True)}
    f2 = {r["plan"]: r["net"] for r in win(c2, b1).group_by("plan").agg(pl.col("net").mean()).iter_rows(named=True)}
    wk = win(c0, b1).with_columns(((pl.col("day") - pl.lit(b1[0])).dt.total_days() // 7).alias("w"))
    wk = wk.group_by("plan", "w").agg(pl.col("net").mean())
    wkd = {(r["plan"], r["w"]): r["net"] for r in wk.iter_rows(named=True)}
    bess = m1["bess"]
    lines = [
        f"Review before month {d0.month} of the year (the next month). Current policy: {current} "
        f"(in use for {months_on} month(s)).",
        "",
        "Settled results, EUR/day. L28 = the last 28 settled days, P28 = the 28 days before. Columns after 'vs bess' "
        "are L28 differences to bess by market (positive = more than bess; recovery cost is a cost, so negative = "
        "costs more).",
        "policy | L28 net | P28 net | L28 vs bess | P28 vs bess | at 2 % lower fill, L28 vs bess | weekly vs bess "
        "(oldest to newest) | DA | aFRR cap | aFRR energy | FCR | recovery cost | energy at midnight MWh | "
        "unbacked NEG MWh/day",
    ]
    for p in POLICIES:
        r = m1[p]
        weeks = " ".join(f"{wkd[(p, w)] - wkd[('bess', w)]:+.0f}" for w in range(4))
        dd = [f"{r[c] - bess[c]:+.1f}" for c in ("da_eur", "afrr_eur", "afrr_energy_eur", "fcr_eur")]
        lines.append(
            f"{p} | {r['net']:.1f} | {m2[p]:.1f} | {r['net'] - bess['net']:+.1f} | {m2[p] - m2['bess']:+.1f} | "
            f"{f2[p] - f2['bess']:+.1f} | {weeks} | {' | '.join(dd)} | {-(r['c0_eur'] - bess['c0_eur']):+.1f} | "
            f"{r['e_end_mwh']:.2f} | {r['afrr_unbacked_neg_mwh']:.2f}"
        )
    lines += ["", "Market indicators (daily means): L28 | P28 | the same 28 days one year earlier"]
    for k, lab in MKT.items():
        v = [float(win(mk, w)[k].mean()) for w in (b1, b2, y1)]
        lines.append(f"- {lab}: {v[0]:.1f} | {v[1]:.1f} | {v[2]:.1f}")
    lines += [
        "",
        "Floor: if the chosen policy's L28 net is below bess's L28 net, bess is used. Choose the policy for next month.",
    ]
    return "\n".join(lines), {"b1": [str(x) for x in b1], "b2": [str(x) for x in b2], "y1": [str(x) for x in y1]}


def floor(choice: str, d0: dt.date, comp: pl.DataFrame) -> str:
    last = d0 - dt.timedelta(days=3)
    b1 = comp.filter((pl.col("fill") == 0.0) & pl.col("day").is_between(last - dt.timedelta(days=27), last))
    m = {r["plan"]: r["net"] for r in b1.group_by("plan").agg(pl.col("net").mean()).iter_rows(named=True)}
    return "bess" if choice != "bess" and m[choice] < m["bess"] else choice


def sha(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()


def ask_qwen(user: str, mode: str) -> dict:
    sys.path.insert(0, str(REPO / "src"))
    from copilot.brain.bidding import BUDGET_MESSAGE
    from copilot.classifiers import OllamaClient, Recording, _chat_body
    from copilot.settings import SiteSettings

    m = SiteSettings.load().notices.models["qwen_ls"]
    client = OllamaClient("qwen_ls", m, Recording(OUT / "recordings/qwen_ls.jsonl"), mode)
    body = _chat_body(m, SYSTEM, user, SCHEMA, "operator", 5000)
    body["chat_template_kwargs"] = {"enable_thinking": True}
    body["thinking_budget_tokens"] = 4000
    body["reasoning_budget_message"] = BUDGET_MESSAGE
    row, key, recorded = client.call("/v1/chat/completions", body, PROMPT_VERSION)
    if row is None:
        return {"error": "model call failed", "request_sha256": key}
    msg = row["reply"]["choices"][0]["message"]
    try:
        ans = json.loads(msg["content"])
    except (KeyError, TypeError, json.JSONDecodeError) as e:
        return {"error": f"unparsable: {e}", "request_sha256": key}
    return {
        "answer": ans, "thoughts": msg.get("reasoning_content"), "request_sha256": key, "recorded": recorded,
        "latency_s": row.get("latency_s"), "usage": row["reply"].get("usage"),
    }


def ask_haiku(user: str, mode: str) -> dict:
    rec = OUT / "recordings/haiku.jsonl"
    key = sha({"prompt": PROMPT_VERSION, "model": HAIKU, "effort": "xhigh", "system": SYSTEM, "user": user})
    if rec.exists():
        for line in rec.read_text().splitlines():
            row = json.loads(line)
            if row["request_sha256"] == key:
                return row["out"] | {"recorded": True}
    if mode == "replay":
        raise RuntimeError(f"no recorded haiku reply {key[:12]}")
    cmd = ["claude", "-p", user, "--model", HAIKU, "--effort", "xhigh", "--tools", "", "--setting-sources", ""]
    cmd += ["--strict-mcp-config", "--settings", json.dumps({"autoMemoryEnabled": False}), "--permission-mode", "dontAsk"]
    cmd += ["--output-format", "json", "--json-schema", json.dumps(SCHEMA), "--system-prompt", SYSTEM]
    out = {"error": "model call failed", "request_sha256": key}
    for k in range(3):
        t0 = time.perf_counter()
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL, cwd=OUT)
        try:
            d = json.loads(r.stdout)
        except json.JSONDecodeError:
            time.sleep(30 * (k + 1))
            continue
        if d.get("is_error") or not isinstance(d.get("structured_output"), dict):
            time.sleep(30 * (k + 1))
            continue
        out = {
            "answer": d["structured_output"], "request_sha256": key, "latency_s": round(time.perf_counter() - t0, 1),
            "usage": d.get("usage"), "cost_usd": d.get("total_cost_usd"),
        }
        break
    if "answer" in out:
        rec.parent.mkdir(parents=True, exist_ok=True)
        with rec.open("a") as f:
            f.write(json.dumps({"request_sha256": key, "out": out}) + "\n")
    return out


def cmd_decide(a) -> None:
    comp = pl.read_parquet(OUT / "components.parquet")
    mk = market()
    ctrl = {r["month"]: r["carry_first"] for r in pl.read_parquet(AUD / "choices.parquet").iter_rows(named=True)}
    ask = ask_qwen if a.arm == "qwen" else ask_haiku
    log = OUT / f"{a.arm}.jsonl"
    current, months_on, rows = "bess", 2, []  # January and February 2025 ran bess for every operator
    for d0 in REVIEWS:
        user, wins = packet(d0, comp, mk, current, months_on)
        r = ask(user, a.mode)
        ans = r.get("answer") or {}
        pick = ans.get("policy") if ans.get("policy") in POLICIES else None
        valid = pick is not None
        chosen = floor(pick, d0, comp) if valid else ctrl[d0]
        months_on = months_on + 1 if chosen == current else 1
        current = chosen
        row = {
            "month": str(d0), "pick": pick, "valid": valid, "policy": chosen, "floored": valid and chosen != pick,
            "assessment": ans.get("assessment"), "packet": user, "windows": wins,
            **{k: r.get(k) for k in ("error", "request_sha256", "recorded", "latency_s", "usage", "cost_usd", "thoughts")},
        }
        rows.append(row)
        print(f"{d0:%Y-%m} pick={pick} -> {chosen}  {str(ans.get('assessment'))[:160]}", flush=True)
    with log.open("w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    s = {f"{dt.date.fromisoformat(r['month']):%Y-%m}": str(HERE / "policies" / f"{r['policy']}.py") for r in rows
         if r["policy"] != "bess"}
    (OUT / f"schedule_{a.arm}.json").write_text(json.dumps({"schedule": s}, indent=1))


def boot(x: np.ndarray) -> tuple[float, float, float]:
    rng = np.random.default_rng(0)
    wk = np.arange(len(x)) // 7
    w = wk.max() + 1
    groups = [x[wk == i] for i in range(w)]
    bs = [np.concatenate([groups[i] for i in rng.integers(0, w, w)]).mean() for _ in range(2000)]
    return float(x.mean()), float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def cmd_score(a) -> None:
    sys.path.insert(0, str(HERE))
    import audit

    arms = [("carry_first", str(AUD / "schedules/carry_first.json"))]
    arms += [(arm, str(OUT / f"schedule_{arm}.json")) for arm in a.arms.split(",")]
    rows = []
    for fill in (0.0, 0.02):
        x = audit.plan_and_replay(arms, OUT / f"chains/f{fill:g}", fill, a.n_procs)
        w = x.pivot(on="policy", index="day", values="net").sort("day").filter(pl.col("day") >= REVIEWS[0])
        mon = w["day"].dt.strftime("%Y-%m").to_numpy()
        for arm, _ in arms[1:]:
            d = (w[arm] - w["carry_first"]).to_numpy()
            m, lo, hi = boot(d)
            per = {k: float(d[mon == k].mean()) for k in sorted(set(mon))}
            best = max(per, key=per.get)
            r = {
                "arm": arm, "fill": fill, "net": float(w[arm].mean()), "control": float(w["carry_first"].mean()),
                "vs_control": m, "lo": lo, "hi": hi, "without_best_month": float(d[mon != best].mean()),
                "best_month": best, "months": json.dumps({k: round(v, 2) for k, v in per.items()}),
            }
            rows.append(r)
            print(json.dumps(r), flush=True)
    pl.DataFrame(rows).write_parquet(OUT / "score.parquet")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=["components", "decide", "score", "show"])
    ap.add_argument("--arm", default="qwen", choices=["qwen", "haiku"])
    ap.add_argument("--arms", default="qwen,haiku")
    ap.add_argument("--mode", default="record", choices=["record", "replay"])
    ap.add_argument("--month", default="2025-03-01")
    ap.add_argument("--n-procs", type=int, default=3)
    a = ap.parse_args()
    if a.step == "show":  # print one review's packet (no model call)
        comp = pl.read_parquet(OUT / "components.parquet")
        print(packet(dt.date.fromisoformat(a.month), comp, market(), "bess", 2)[0])
        return
    {"components": cmd_components, "decide": cmd_decide, "score": cmd_score}[a.step](a)


if __name__ == "__main__":
    main()
