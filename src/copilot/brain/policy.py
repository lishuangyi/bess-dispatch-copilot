"""Day-end policies and the decision loop.

  fixed       always the same level (bess's end_L100 rule at 1.00 MWh)
  lookahead   the level with the highest total in the option table (a rule on the same forecasts the model sees)
  adaptive    the level that earned most per day on recent settled days (a rule on the experience table)
  anchor      the 28-day best level, moved to a near-equal neighbour only on a clear forecast edge (the control)
  llm-full    a local model reads the full situation brief and chooses
  llm-table   the same model reads only the start level and the tool tables (ablation: no situation)
  *-think     the same, with the model's thinking on (llama-server --reasoning auto)

The loop chains the days: the start level of D is the level chosen for D-1 (1.00 MWh on the first day). Like bess's
FQI layer, a day without its inputs, or a choice whose grid plan does not exist (infeasible start/end pair), falls
back to 1.00 MWh; every fallback is logged.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from copilot.brain.brief import PROMPT_VERSION, SCHEMA, SYSTEM, render
from copilot.brain.situation import Inputs, Situation
from copilot.brain.valuation import LEVELS
from copilot.classifiers import OllamaClient, _chat_body
from copilot.hashing import canonical_json, sha256_obj

FALLBACK = 1.00


@dataclass
class Decision:
    level: float
    info: dict


class Fixed:
    def __init__(self, level: float = FALLBACK):
        self.name, self.level = f"fixed_{level:.2f}", level

    def choose(self, s: Situation) -> Decision:
        return Decision(self.level, {})


class Lookahead:
    name = "lookahead"

    def choose(self, s: Situation) -> Decision:
        best = max(s.options, key=lambda o: (o["total_eur"], -abs(o["level"] - FALLBACK)))
        return Decision(best["level"], {})


class Adaptive:
    """The level that earned most per day on the recent settled days (experience table; "d7" or "d28")."""

    def __init__(self, window: str = "d28"):
        self.name, self.window = f"adaptive_{window}", window

    def choose(self, s: Situation) -> Decision:
        ok = {lv: e[self.window] for lv, e in s.experience.items() if e[self.window] is not None}
        if not ok:
            return Decision(FALLBACK, {})
        return Decision(max(ok, key=lambda lv: (ok[lv], -abs(lv - FALLBACK))), {})


class AnchorCarry:
    """Deterministic regime-plus-carry control (the bar the model must beat).

    Anchor: the level with the best 28-day experience. Menu: the anchor and its adjacent levels whose 28-day
    experience is within `band` EUR/day of the anchor's. Switch from the anchor to a menu level only if the option
    table's two-day total is at least `edge` EUR higher; then take the highest such total.
    """

    name = "anchor_carry"

    def __init__(self, band: float = 10.0, edge: float = 10.0):
        self.band, self.edge = band, edge

    def choose(self, s: Situation) -> Decision:
        anchor = Adaptive("d28").choose(s).level
        exp = {lv: e["d28"] for lv, e in s.experience.items()}
        k = LEVELS.index(anchor)
        menu = [anchor] + [
            LEVELS[i]
            for i in (k - 1, k + 1)
            if 0 <= i < len(LEVELS)
            and exp.get(LEVELS[i]) is not None
            and exp[anchor] is not None
            and exp[anchor] - exp[LEVELS[i]] <= self.band
        ]
        tot = {o["level"]: o["total_eur"] for o in s.options}
        better = [lv for lv in menu if lv != anchor and tot[lv] >= tot[anchor] + self.edge]
        return Decision(max(better, key=lambda lv: tot[lv]) if better else anchor, {"anchor": anchor, "menu": menu})


class Model:
    """A local model (copilot's client: pinned model, recorded replies) choosing from a brief."""

    def __init__(self, client: OllamaClient, kind: str, think: bool = False):
        self.c, self.kind, self.think = client, kind, think
        self.max_tokens = 3000 if think else 400
        self.name = f"llm_{kind}{'_think' if think else ''}_{client.method}"

    def choose(self, s: Situation) -> Decision:
        brief = render(s, self.kind)
        body = _chat_body(self.c.m, SYSTEM, brief, SCHEMA, "dayend", self.max_tokens)
        if self.think:  # llama-server with --reasoning auto: the thoughts come back as reasoning_content
            body["chat_template_kwargs"] = {"enable_thinking": True}
        row, key, recorded = self.c.call("/v1/chat/completions", body, PROMPT_VERSION)
        info = {"brief": brief, "request_sha256": key, "recorded": recorded}
        if row is None:
            return Decision(FALLBACK, info | {"error": "model call failed"})
        info["latency_s"] = row.get("latency_s")
        try:
            msg = json.loads(row["reply"]["choices"][0]["message"]["content"])
            level = float(msg["end_level_mwh"])
            if round(level, 2) not in LEVELS:
                raise ValueError(level)
        except (KeyError, IndexError, ValueError, TypeError, json.JSONDecodeError) as e:
            return Decision(FALLBACK, info | {"error": f"unparsable reply: {e}"})
        thoughts = row["reply"]["choices"][0]["message"].get("reasoning_content")
        return Decision(
            round(level, 2),
            info | {"situation": msg.get("situation"), "reasoning": msg.get("reasoning"), "thoughts": thoughts},
        )


def grid_days(root: Path) -> dict[tuple[float, float], set]:
    g = root / "results/three_market/rl/grid"
    return {
        (LEVELS[i], LEVELS[j]): set(pl.read_parquet(g / f"g{i}_{j}_daily.parquet", columns=["day"])["day"].to_list())
        for i in range(len(LEVELS))
        for j in range(len(LEVELS))
    }


def run(policy, inputs: Inputs, start: dt.date, end: dt.date, grids: dict, log: Path | None) -> pl.DataFrame:
    rows, level, d = [], FALLBACK, start
    out = open(log, "w", encoding="utf-8") if log else None
    try:
        while d <= end:
            t0 = time.perf_counter()
            fallback = None
            if not inputs.available(d):
                choice, info, fallback = FALLBACK, {}, "inputs"
            else:
                s = inputs.situation(d, level)
                dec = policy.choose(s)
                choice, info = dec.level, dec.info
                if "error" in info:
                    fallback = "model"
                elif d in grids[(level, FALLBACK)] and d not in grids[(level, choice)]:
                    choice, fallback = FALLBACK, "infeasible"
                info |= {"options": s.options}
            row = {
                "day": d,
                "policy": policy.name,
                "start_level": level,
                "end_level_mwh": choice,
                "fallback": fallback,
                "wall_s": round(time.perf_counter() - t0, 3),
            }
            if out:
                out.write(canonical_json(row | info | {"brief_sha256": sha256_obj(info.get("brief"))}) + "\n")
            rows.append(row)
            level, d = choice, d + dt.timedelta(days=1)
    finally:
        if out:
            out.close()
    return pl.DataFrame(rows)
