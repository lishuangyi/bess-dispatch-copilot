"""Experiments 3 and 4: the brain prices the aFRR capacity offers (docs/bidding_experiment.md,
docs/bidding_tool_experiment.md: the same brief plus the learner's acceptance estimates as a tool).

Each delivery day D, at the aFRR capacity gate (D-1 09:00), for each of the 12 products (direction x 4-hour block):
one of five quotes, bess's own quantile quote shifted by k levels, k in SHIFTS. Pay-as-bid: accepted if the quote is
at most the product's marginal price, paid the quote x 4 h per MW.

Information at the gate (allowlist; all published by D-1 09:00):
  capacity results  marginal / average / lowest accepted price and German allocation of the delivery days up to D-1
                    (data/afrr/afrr_capacity_de.parquet; D-1 was auctioned on D-2)
  menu              bess's walk-forward quantile quotes for D (results/bidding/afrr_capacity_bids.parquet, its
                    columns ref and q00..q18 only; the realised marginal `m` of D is never read here)
  own feedback      the policy's own quotes for D-1 and whether they were accepted (from its earlier decisions)
  DA prices         realised prices of D-1 (published D-2)
  weather           ICON forecasts for D issued on D-2 (lead 2) and their mean over D-7..D-1 at the same lead
  calendar          weekday, German national holiday
No date reaches the model.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import holidays
import numpy as np
import polars as pl

TZ = "Europe/Berlin"
TAUS = np.round(np.arange(0.05, 0.951, 0.05), 2)
OFFSET = -0.05
SHIFTS = (-4, -2, 0, 2, 4)
DIRS = ("POS", "NEG")
BLOCK_NAMES = ("00-04", "04-08", "08-12", "12-16", "16-20", "20-24")
PRODUCTS = [f"{d}_{b}" for d in DIRS for b in BLOCK_NAMES]
HISTORY = 7
WIND = ("bb", "he_th", "mv", "ni_e", "ni_nw", "nw", "off_baltic", "off_north_sea", "sh", "st")
SOLAR = ("bb_pv", "bw", "by_n", "by_s", "ni_pv", "nw_pv", "rp", "sn")
DE_HOLIDAYS = holidays.country_holidays("DE", years=range(2018, 2031))


def product(direction: str, block: int) -> str:
    return f"{direction}_{BLOCK_NAMES[block]}"


@dataclass
class Product:
    name: str
    menu: dict  # shift -> quote, EUR/MW/h
    marginals: list  # last HISTORY delivery days, newest first (None where missing)
    avg_1: float | None
    min_1: float | None
    own_quote_1: float | None  # the policy's quote for D-1
    own_accepted_1: bool | None
    tool: dict | None = None  # experiment 4: shift -> the tool's P(accepted)


@dataclass
class BidSituation:
    day: dt.date  # bookkeeping only, never shown
    weekday: str
    holiday: str | None
    da_1: dict  # mean, min, max, negative hours of D-1
    solar: tuple  # (D, mean D-7..D-1), W/m2 daily mean
    wind: tuple  # (D, mean D-7..D-1), m/s at 100 m
    products: list[Product] = field(default_factory=list)


def menu_quotes(row: dict) -> dict:
    """shift -> quote for one product row of bess's bids file (ref, q00..q18)."""
    q = np.array([row[f"q{j:02d}"] for j in range(len(TAUS))])
    b = row["ref"] * np.exp(q + OFFSET)
    js = int(np.argmax(b * (1.0 - TAUS)))
    return {k: float(b[min(max(js + k, 0), len(TAUS) - 1)]) for k in SHIFTS}


class BidInputs:
    """Everything loaded once; `situation(day, own)` cuts it at D-1 09:00."""

    def __init__(self, root: Path):
        cap = pl.read_parquet(root / "data/afrr/afrr_capacity_de.parquet")
        self.cap = {(r["day"], r["direction"], int(r["block"])): r for r in cap.iter_rows(named=True)}
        cols = ["day", "dir", "block", "ref"] + [f"q{j:02d}" for j in range(len(TAUS))]  # never `m`
        W = pl.read_parquet(root / "results/bidding/afrr_capacity_bids.parquet", columns=cols)
        self.menu = {(r["day"], "POS" if r["dir"] == 1 else "NEG", int(r["block"])): r for r in W.iter_rows(named=True)}
        p = pl.read_parquet(root / "data/prices_hour.parquet").with_columns(
            pl.col("ts_utc").dt.convert_time_zone(TZ).dt.date().alias("day")
        )
        self.prices = {d: np.asarray(g.sort("ts_utc")["price"].to_list()) for (d,), g in p.group_by(["day"])}
        w = pl.read_parquet(root / "data/weather/icon_seamless_previous_runs.parquet").filter(
            pl.col("value").is_not_nan() & (pl.col("lead_days") == 2)
        )
        w = w.with_columns(pl.col("ts_utc").dt.convert_time_zone(TZ).dt.date().alias("day"))
        self.weather = {}
        for var, sites in (("shortwave_radiation", SOLAR), ("wind_speed_100m", WIND)):
            sub = w.filter((pl.col("variable") == var) & pl.col("site").is_in(sites))
            for d, v in sub.group_by("day").agg(pl.col("value").mean()).iter_rows():
                self.weather[(var, d)] = float(v)

    def available(self, d: dt.date) -> bool:
        y = d - dt.timedelta(days=1)
        return all((d, di, b) in self.menu for di in DIRS for b in range(6)) and y in self.prices

    def _wx(self, var: str, d: dt.date) -> tuple:
        base = [self.weather.get((var, d - dt.timedelta(days=k))) for k in range(1, 8)]
        base = [v for v in base if v is not None]
        return self.weather.get((var, d)), (float(np.mean(base)) if base else None)

    def situation(self, d: dt.date, own: dict | None = None) -> BidSituation:
        """`own`: product -> the policy's quote for D-1 (None on the first day)."""
        y = d - dt.timedelta(days=1)
        px = self.prices[y]
        s = BidSituation(
            day=d,
            weekday=d.strftime("%A"),
            holiday=DE_HOLIDAYS.get(d),
            da_1={
                "mean": float(px.mean()),
                "min": float(px.min()),
                "max": float(px.max()),
                "neg_hours": int((px < 0).sum()),
            },
            solar=self._wx("shortwave_radiation", d),
            wind=self._wx("wind_speed_100m", d),
        )
        for di in DIRS:
            for b in range(6):
                name = product(di, b)
                hist = [self.cap.get((d - dt.timedelta(days=k), di, b)) for k in range(1, HISTORY + 1)]
                marg = [None if h is None else h["marginal"] for h in hist]
                q1 = None if own is None else own.get(name)
                acc = None if q1 is None or marg[0] is None else bool(q1 <= marg[0] + 1e-9)
                s.products.append(
                    Product(
                        name=name,
                        menu=menu_quotes(self.menu[(d, di, b)]),
                        marginals=marg,
                        avg_1=None if hist[0] is None else hist[0]["avg"],
                        min_1=None if hist[0] is None else hist[0]["min"],
                        own_quote_1=q1,
                        own_accepted_1=acc,
                    )
                )
        return s


# --------------------------------------------------------------------------- the brief

PROMPT_VERSION = "brain_bids/2"
BUDGET_MESSAGE = "\n\nTime is up: decide now with what you have.\n"
SYSTEM = (
    "You price a 1 MW battery's offers in the German aFRR capacity auction for tomorrow. There are 12 products: "
    "POS (upward reserve) and NEG (downward reserve) for each 4-hour block of the day. The auction is pay-as-bid: "
    "an offer is accepted if its price is at most the product's marginal price (the highest accepted price), and "
    "then it is paid its own price x 4 h. A rejected offer earns no capacity pay; the battery then trades that "
    "block's power on the day-ahead market instead, which earns much less in most blocks.\n\n"
    "For each product you choose one of five quotes from a model that forecasts the marginal price: shift 0 is "
    "its usual quote (accepted about 9 times in 10), -2 / -4 are lower and safer, +2 / +4 are higher: more pay if "
    "accepted, more often rejected. The marginal price varies a lot from day to day and between products; on some "
    "days it jumps far above the usual quote. Raise the quote only where you see a reason the marginal will be "
    "high tomorrow; lower it where a rejection looks likely. Keep 0 where you see no reason to deviate.\n\n"
    "The marginal prices listed are those of past days; tomorrow's is unknown. Prices are EUR per MW per hour.\n\n"
    "Think briefly: at most two short lines per product, then decide. Write a short assessment of the situation, "
    "then choose a shift for every product."
)


def _f(x, nd: int = 2) -> str:
    return "n/a" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


def render(s: BidSituation) -> str:
    lines = [
        f"Tomorrow: {s.weekday}" + (f", public holiday ({s.holiday})" if s.holiday else ", not a public holiday"),
        f"Day-ahead prices today (EUR/MWh): mean {_f(s.da_1['mean'], 1)}, min {_f(s.da_1['min'], 1)}, "
        f"max {_f(s.da_1['max'], 1)}, {s.da_1['neg_hours']} negative hours",
        f"Weather forecast for tomorrow: solar radiation {_f(s.solar[0], 0)} W/m2 (last 7 days {_f(s.solar[1], 0)}), "
        f"wind at 100 m {_f(s.wind[0], 1)} m/s (last 7 days {_f(s.wind[1], 1)})",
        "",
        "Per product: the five quotes (shift: price), the marginal price of the last 7 days (newest first), "
        "today's average and lowest accepted price, and your quote for today with its result.",
    ]
    for p in s.products:
        menu = ", ".join(f"{k:+d}: {_f(v)}" for k, v in p.menu.items())
        own = (
            "no quote"
            if p.own_quote_1 is None
            else f"{_f(p.own_quote_1)} ({'accepted' if p.own_accepted_1 else 'rejected'})"
        )
        lines.append(
            f"- {p.name}: quotes [{menu}]; marginals [{', '.join(_f(x) for x in p.marginals)}]; "
            f"today avg {_f(p.avg_1)}, lowest {_f(p.min_1)}; your quote today {own}"
        )
        if p.tool is not None:
            acc = ", ".join(f"{k:+d}: {p.tool[k]:.2f}" for k in SHIFTS)
            pay = ", ".join(f"{k:+d}: {4 * p.menu[k] * p.tool[k]:.1f}" for k in SHIFTS)
            lines.append(f"  tool: P(accepted) [{acc}]; expected pay EUR [{pay}]; pick {tool_pick(p):+d}")
    return "\n".join(lines)


PROMPT_VERSION_TOOL = "brain_bids_tool/1"
SYSTEM_TOOL = SYSTEM.replace(
    "Think briefly:",
    "You also have a tool: a statistical model trained on the past two years of auctions with the information "
    "you see (not your own results). Per product it gives, for each of the five quotes, the probability that it "
    "is accepted and the expected pay (price x probability x 4 h), and its pick, the quote with the highest "
    "expected pay. Its estimates are usually reasonable, but it can miss what is unusual about tomorrow and it "
    "does not see whether your offers were accepted today. Start from the tool's pick for each product and "
    "change it only where your reading of the situation gives a clear reason; keep the pick otherwise.\n\n"
    "Think briefly:",
)
assert SYSTEM_TOOL != SYSTEM


def tool_pick(p: Product) -> int:
    """The tool's pick: highest expected pay, ties to the smaller shift."""
    return max(SHIFTS, key=lambda k: (p.menu[k] * p.tool[k], -abs(k)))


SCHEMA = {
    "type": "object",
    "properties": {
        "assessment": {"type": "string"},
        "shifts": {
            "type": "object",
            "properties": {p: {"type": "integer", "enum": list(SHIFTS)} for p in PRODUCTS},
            "required": PRODUCTS,
            "additionalProperties": False,
        },
    },
    "required": ["assessment", "shifts"],
    "additionalProperties": False,
}


def parse(content: str, default: dict | None = None) -> tuple[dict, str | None, list[str]]:
    """(product -> shift, assessment, products that fell back to `default` (0 where not given))."""
    msg = json.loads(content)
    raw = msg.get("shifts", {}) if isinstance(msg, dict) else {}
    out, bad = {}, []
    for p in PRODUCTS:
        v = raw.get(p)
        if isinstance(v, int) and not isinstance(v, bool) and v in SHIFTS:
            out[p] = v
        else:
            out[p], bad = (default or {}).get(p, 0), bad + [p]
    return out, (msg.get("assessment") if isinstance(msg, dict) else None), bad


# --------------------------------------------------------------------------- policies


@dataclass
class Choice:
    shifts: dict  # product -> shift
    info: dict


class Static:
    def __init__(self, k: int = 0):
        self.name, self.k = f"static{k:+d}" if k else "shift0", k

    def choose(self, s: BidSituation) -> Choice:
        return Choice({p.name: self.k for p in s.products}, {})


class Model:
    """A local model choosing the 12 shifts from the brief (copilot's client: pinned model, recorded replies)."""

    def __init__(self, client, think: bool = True, max_tokens: int = 5000, think_budget: int = 4000, tool=None):
        """`tool`: experiment 4, an object whose `annotate(s)` sets each product's `tool` estimates."""
        from copilot.classifiers import _chat_body

        self._body, self.c, self.think, self.max_tokens = _chat_body, client, think, max_tokens
        self.think_budget, self.tool = think_budget, tool
        self.system, self.version = (SYSTEM_TOOL, PROMPT_VERSION_TOOL) if tool else (SYSTEM, PROMPT_VERSION)
        self.name = f"llm{'_think' if think else ''}{'_tool' if tool else ''}_{client.method}"

    def choose(self, s: BidSituation) -> Choice:
        default = {p.name: 0 for p in s.products}
        if self.tool is not None:
            self.tool.annotate(s)
            default = {p.name: tool_pick(p) for p in s.products}
        brief = render(s)
        body = self._body(self.c.m, self.system, brief, SCHEMA, "bids", self.max_tokens)
        if self.think:  # llama-server: thinking capped; at the cap the message below ends it and the answer follows
            body["chat_template_kwargs"] = {"enable_thinking": True}
            body["thinking_budget_tokens"] = self.think_budget
            body["reasoning_budget_message"] = BUDGET_MESSAGE
        row, key, recorded = self.c.call("/v1/chat/completions", body, self.version)
        info = {"brief": brief, "request_sha256": key, "recorded": recorded}
        if row is None:
            return Choice(default, info | {"error": "model call failed"})
        info["latency_s"] = row.get("latency_s")
        msg = row["reply"]["choices"][0]["message"]
        try:
            shifts, assessment, bad = parse(msg["content"], default)
        except (KeyError, TypeError, json.JSONDecodeError) as e:
            return Choice(default, info | {"error": f"unparsable reply: {e}"})
        return Choice(
            shifts,
            info
            | {
                "assessment": assessment,
                "fallback_products": bad,
                "thoughts": msg.get("reasoning_content"),
                "tool_picks": default if self.tool is not None else None,
            },
        )


def run(policy, inputs: BidInputs, start: dt.date, end: dt.date, log: Path | None = None) -> pl.DataFrame:
    """Chain the days (own feedback of D-1 feeds D); a day without inputs keeps bess's quotes (shift 0)."""
    rows, own, d = [], None, start
    out = open(log, "w", encoding="utf-8") if log else None
    try:
        while d <= end:
            if not inputs.available(d):
                own, d = None, d + dt.timedelta(days=1)
                continue
            s = inputs.situation(d, own)
            ch = policy.choose(s)
            own = {}
            for p in s.products:
                k = ch.shifts.get(p.name, 0)
                di, blk = p.name.split("_")
                own[p.name] = p.menu[k]
                rows.append(
                    {
                        "day": d,
                        "dir": int(di == "POS"),
                        "block": BLOCK_NAMES.index(blk),
                        "shift": k,
                        "quote": p.menu[k],
                        "policy": policy.name,
                    }
                )
            if out:
                out.write(json.dumps({"day": str(d), "shifts": ch.shifts} | ch.info, default=str) + "\n")
                out.flush()
            d += dt.timedelta(days=1)
    finally:
        if out:
            out.close()
    return pl.DataFrame(rows)
