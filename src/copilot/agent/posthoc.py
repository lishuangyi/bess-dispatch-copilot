"""Post-hoc descriptive tables of a finished run (not registered, no gate): how the brain's first answer, the
consistency check, the repair call and the fallback combine into the executed capacity decision.

    .venv/bin/python -m copilot.agent.posthoc QWEN_DIR [--rules DIR] [--name qwen] [--out FILE.json]
"""

from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from copilot.agent.brain import CARRY

PERIODS = (
    ("2025H1", "2025-01-01", "2025-06-30"),
    ("2025H2", "2025-07-01", "2025-12-31"),
    ("2026Q1", "2026-01-01", "2026-03-31"),
    ("2026Q2", "2026-04-01", "2026-06-30"),
)
MIT_CONSTRAINT = {"buffered_soc": "buffered", "conserve_cycles": "conserve"}


def family(strategy: str) -> str:
    return "bess" if strategy == "S1" else "carry" if strategy in CARRY else "quotes"


def period(d: str) -> str:
    return next(p for p, a, b in PERIODS if a <= d <= b)


def _load(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def capacity_paths(tr: list[dict]) -> list[dict]:
    """One row per delivery day: first answer, rejection, repair, executed choice and how it was reached."""
    start = tr[0]["payload"]["start"]
    days: dict[str, dict] = collections.defaultdict(dict)
    for r in tr:
        d, k, p = r["day"], r["kind"], r["payload"]
        if d < start:
            continue
        row = days[d]
        if k == "tool" and p["op"] == "candidates" and r["clock"] < "09:00":
            for c in p["result"].values():
                if c.get("feasible", True):
                    row.setdefault("feasible", set()).add(f"{c['strategy']}:{c['constraint']}")
        elif k == "decide" and p["point"] == "capacity":
            row["first"], row["rejected"] = p["answer"], p["rejected"]
        elif k == "repair" and p["point"] == "capacity":
            row["repair"], row["repair_rejected"] = p["answer"], p["rejected"]
        elif k == "submit_reserve":
            row["final"], row["how"] = p["choice"], p["how"]
        elif k == "decide" and p["point"] == "day_end":
            row["end_rejected"] = p["rejected"]
        elif k == "repair" and p["point"] == "day_end":
            row["end_repair_rejected"] = p["rejected"]
    out = []
    for d in sorted(days):
        row = days[d]
        if "final" not in row:
            continue
        f, rep = row.get("first"), row.get("repair")
        first = f["choice"]["strategy"] if f else None
        final = row["final"]["strategy"]
        if f is None:
            path = "no_answer"  # injected timeout: the fallback decided
        elif row["rejected"] is None:
            path = "accepted"
        elif rep is not None and row["repair_rejected"] is None:
            path = "repaired"
        else:
            path = "repair_failed"
        kept_with_mitigation = None
        if path == "repaired" and family(first) == "carry" and final == "S1":
            con = MIT_CONSTRAINT.get(f["mitigation"])
            kept_with_mitigation = bool(con) and f"{first}:{con}" in row.get("feasible", set())
        out.append(
            {
                "day": d,
                "period": period(d),
                "path": path,
                "how": row["how"],
                "first": f"{first}:{f['choice']['constraint']}" if f else None,
                "first_family": family(first) if f else None,
                "final": f"{final}:{row['final']['constraint']}",
                "final_family": family(final),
                "rejected": row.get("rejected"),
                "risk_changed": (rep["risk"] != f["risk"]) if (f and rep) else None,
                "carry_to_bess_with_mitigated_carry_available": kept_with_mitigation,
                "end_rejected": row.get("end_rejected") is not None,
                "end_repair_failed": row.get("end_rejected") is not None and row.get("end_repair_rejected") is not None,
            }
        )
    return out


def reason_class(reason: str | None) -> str | None:
    if reason is None:
        return None
    for key, label in (
        ("buffered", "named buffered SoC, constraint not buffered"),
        ("conserve", "named cycle conservation, constraint not conserve"),
        ("fallback", "named fallback to bess, chose another strategy"),
        ("without mitigation", "named a risk, carry kept without mitigation"),
    ):
        if key in reason:
            return label
    return reason


def transition(rows: list[dict]) -> dict:
    """Initial family x path -> executed family."""
    t: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in rows:
        src = r["first_family"] or "no answer (timeout)"
        if r["path"] == "accepted":
            col = "kept, no repair"
        elif r["path"] == "repaired":
            col = "kept after repair" if r["final_family"] == src else f"changed to {r['final_family']} after repair"
        elif r["path"] == "repair_failed":
            col = "fallback after failed repair"
        else:
            col = "fallback"
        t[src][col] += 1
    return {k: dict(v) for k, v in t.items()}


def conversions(rows: list[dict]) -> dict:
    conv = [r for r in rows if r["path"] == "repaired" and r["first_family"] == "carry" and r["final_family"] == "bess"]
    return {
        "carry_to_bess_by_repair": len(conv),
        "by_reason": dict(collections.Counter(reason_class(r["rejected"]) for r in conv)),
        "mitigated_carry_was_available": sum(bool(r["carry_to_bess_with_mitigated_carry_available"]) for r in conv),
        "risk_label_changed": sum(bool(r["risk_changed"]) for r in conv),
    }


def by_period(rows: list[dict], rules: list[dict] | None, net: dict | None) -> list[dict]:
    out = []
    for p, _, _ in PERIODS:
        rs = [r for r in rows if r["period"] == p]
        if not rs:
            continue
        answered = [r for r in rs if r["first"] is not None]
        row = {
            "period": p,
            "days": len(rs),
            "first_carry_pct": 100 * sum(r["first_family"] == "carry" for r in answered) / max(len(answered), 1),
            "repair_rate_pct": 100
            * sum(r["path"] in ("repaired", "repair_failed") for r in answered)
            / max(len(answered), 1),
            "carry_to_bess_by_repair": sum(
                r["path"] == "repaired" and r["first_family"] == "carry" and r["final_family"] == "bess" for r in rs
            ),
            "final_carry_pct_brain": 100
            * sum(r["final_family"] == "carry" for r in rs if r["how"] == "brain")
            / max(sum(r["how"] == "brain" for r in rs), 1),
            "final_carry_pct_all": 100 * sum(r["final_family"] == "carry" for r in rs) / len(rs),
            "fallback_days": sum(r["how"] != "brain" for r in rs),
        }
        if rules:
            rr = [r for r in rules if r["period"] == p]
            row["rules_carry_pct"] = 100 * sum(r["final_family"] == "carry" for r in rr) / max(len(rr), 1)
        if net:
            for arm, series in net.items():
                if arm == "bess":
                    continue
                diffs = [series[d] - net["bess"][d] for d in series if period(d) == p and d in net["bess"]]
                row[f"{arm}_vs_bess_eur_day"] = sum(diffs) / len(diffs) if diffs else None
        out.append(row)
    return out


def _executed(tr: list[dict]) -> list[dict]:
    start = tr[0]["payload"]["start"]
    return [
        {"day": r["day"], "period": period(r["day"]), "final_family": family(r["payload"]["choice"]["strategy"])}
        for r in tr
        if r["kind"] == "submit_reserve" and r["day"] >= start
    ]


def _nets(paths: dict[str, Path]) -> dict | None:
    import polars as pl

    out = {}
    for arm, p in paths.items():
        if not p.exists():
            return None
        x = pl.read_parquet(p).filter(pl.col("policy") == arm)
        out[arm] = {str(d): v for d, v in zip(x["day"], x["net"], strict=True)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("qwen_dir")
    ap.add_argument("--name", default="qwen")
    ap.add_argument("--rules", default=None, help="dir with rules_trace.jsonl and net.parquet (bess, rules)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    qd = Path(a.qwen_dir)
    rows = capacity_paths(_load(qd / f"{a.name}_trace.jsonl"))
    rules, net = None, None
    if a.rules:
        rd = Path(a.rules)
        rules = _executed(_load(rd / "rules_trace.jsonl"))
        net = _nets({"bess": rd / "net.parquet", "rules": rd / "net.parquet", a.name: qd / "net.parquet"})
    res = {
        "note": "post-hoc, descriptive, not registered, no gate",
        "days": len(rows),
        "paths": dict(collections.Counter(r["path"] for r in rows)),
        "transition": transition(rows),
        "conversions": conversions(rows),
        "day_end": {
            "rejected": sum(r["end_rejected"] for r in rows),
            "repair_failed": sum(r["end_repair_failed"] for r in rows),
        },
        "by_period": by_period(rows, rules, net),
    }
    out = Path(a.out) if a.out else qd / f"{a.name}_posthoc.json"
    out.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
