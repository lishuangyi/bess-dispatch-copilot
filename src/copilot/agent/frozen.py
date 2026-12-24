"""Phase 3A step 1, the frozen behaviour test (docs/rules_qwen_experiment.md).

    python -m copilot.agent.frozen run --out DIR [--mode record|replay] [--recording FILE] [--days D,D] [--end D]
    python -m copilot.agent.frozen report DIR [--replay-dir DIR2]

The battery follows the rules chain over 2025-01-01..2026-06-30 (information time 08:30, fill 0, day end as planned).
On a sampled day the model is asked at the capacity point, before anything is submitted, under the conditions P1 (no
recommendation), P2 (the rule's) and P3 (its reverse); the rule's choice is then executed whatever the model said.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import http.client
import json
import time
import urllib.error
from pathlib import Path

from copilot.agent import cards as cd
from copilot.agent.brain import RulesBrain
from copilot.agent.plant import REPO, PlantClient
from copilot.agent.posthoc import capacity_paths
from copilot.agent.run import Orchestrator, Trace, verify_trace

VERSION = "frozen/1"
NAME = "frozen"
START, END = "2025-01-01", "2026-06-30"  # development data only; 2026-07-01 onwards is reserved
INFO_TIME = "08:30"
SAMPLE_DOM = ("01", "08", "15", "22")
CONDITIONS = ("P1", "P2", "P3")
REPAIRED = ("P1", "P2")  # P3 is scored on its first answer
PHASE2 = REPO / "results/agent/phase2"
RULES_DAILY = PHASE2 / "arms/rules_plan_daily.parquet"
P0_TRACE = PHASE2 / "qwen/qwen_trace.jsonl"
BOOK_COLUMNS = ("da_eur", "fcr_eur", "afrr_eur", "e_end_mwh")
AUCTION_FIELDS = ("marginal", "marg_", "clearing", "accepted_pos", "accepted_neg", "pay_eur")
DECISION_KINDS = ("rules", "request", "model_call", "investigate", "answer", "repair", "decision")
# why a call got no reply, as written in its model_call record (None: not known, as in a replay)
NO_REPLY = {"timeout": "no reply before the deadline", "connection": "no reply: connection failed", None: "no reply"}


def reverse(key: str) -> str:
    return cd.CARRY_A if key == cd.BESS else cd.BESS


def is_sample(day: str) -> bool:
    return day[8:] in SAMPLE_DOM


# ---------------------------------------------------------------------- run
def watch_failures(model) -> None:
    """OllamaClient turns a refused connection and a timeout into the same missing reply, and lets other connection
    errors through. Note on the model which of the two it was: `failure` = "timeout" (the 150 s deadline) or
    "connection" (infrastructure). The request and the exception are not changed."""

    def watched(fn, may_time_out: bool):
        def call(*args):
            try:
                return fn(*args)
            except Exception as e:
                late = isinstance(e, TimeoutError) or (
                    isinstance(e, urllib.error.URLError) and isinstance(e.reason, TimeoutError)
                )
                model.failure = "timeout" if late and may_time_out else "connection"
                raise

        return call

    model.client._post = watched(model.client._post, True)
    model.client._check_digest = watched(model.client._check_digest, False)


class Frozen:
    """The rules chain, and on the sampled days the three conditions. `model` is QwenBrain (or a fake with the same
    `_ask(system, user, schema, tag, prompt)` and `calls`)."""

    def __init__(self, plant, model, trace: Trace, sample: set[str], calls_log: Path | None = None):
        self.plant, self.model, self.trace, self.sample, self.calls_log = plant, model, trace, sample, calls_log
        self.rules = RulesBrain()
        self.review: float | None = None  # this month's review figure
        self.failures = 0  # consecutive failed model calls; 3 stop the run

    def _tool(self, d: str, clock: str, op: str, cond: str | None = None, **kw) -> dict:
        out = self.plant.call(op, **kw)
        self.trace(d, clock, "tool", op=op, args=kw, result=out, cond=cond)
        return out

    def _options(self, d: str, keys: list[str], cond: str | None = None) -> dict:
        """Evaluate options (keys strategy:constraint), in the given order."""
        by_con: dict[str, list[str]] = {}
        for k in keys:
            s, c = k.split(":")
            by_con.setdefault(c, []).append(s)
        got = {}
        for con, ids in by_con.items():
            for sid, v in self._tool(d, "08:31", "candidates", cond, ids=ids, constraint=con).items():
                got[f"{sid}:{con}"] = v
        return {k: got[k] for k in keys}

    def _rule(self, d: str, sit: dict) -> str:
        """The rules brain's choice of the day, fed as the orchestrator feeds it."""
        packet = {"situation": sit}
        inv = self.rules.investigate("capacity", packet)
        results = {}
        keys = [cd.BESS] + [c.key for c in inv.candidates if c.key != cd.BESS]
        results["candidates"] = self._options(d, keys)
        if "shadow_history" in inv.checks:
            pols = sorted({"S1", "S2", *[c.strategy for c in inv.candidates]})
            results["shadow_history"] = self._tool(d, "08:32", "shadow_history", policies=pols)
        if d.endswith("-01"):
            h = (results.get("shadow_history") or {}).get("policies") or {}
            self.review = (h.get("S2") or {}).get("l28_vs_bess")
        key = self.rules.decide("capacity", packet, results).choice.key
        self.trace(d, "08:32", "rules", choice=key, review_figure=self.review)
        return key

    # ------------------------------------------------------------------ model calls
    def _flush_calls(self, d: str, cond: str | None) -> None:
        for c in self.model.calls:
            self.trace(d, "08:40", "model_call", cond=cond, **{k: v for k, v in c.items() if k != "thoughts"})
            if self.calls_log:
                with self.calls_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"day": d, "cond": cond, **c}, default=str) + "\n")
        self.model.calls.clear()

    def _call(self, d: str, cond: str | None, system: str, user: str, schema: dict, tag: str, prompt: str, parse):
        """One model call -> (parsed answer, None) or (None, error)."""
        self.trace(d, "08:40", "request", cond=cond, tag=tag, prompt=prompt, system=system, user=user, schema=schema)
        self.model.failure = None
        try:
            out, err = parse(self.model._ask(system, user, schema, tag, prompt)), None
            self.failures = 0
        except Exception as e:  # noqa: BLE001  (a failed or unusable reply takes the rule's choice, logged)
            out = None
            # no reply (deadline, server down); ModelError by name, as the orchestrator does
            if type(e).__name__ == "ModelError" or isinstance(e, OSError | http.client.HTTPException):
                err = "error: no reply from the model"  # the same for every cause, so that a replay reproduces it
                self.failures += 1
                kind = self.model.failure or (None if type(e).__name__ == "ModelError" else "connection")
                if not self.model.calls:  # the client let the error through without a record of the call
                    self.model.calls.append({"tag": tag})
                self.model.calls[-1]["error"] = NO_REPLY[kind]
            else:
                err = f"error: unusable reply ({type(e).__name__})"
                self.failures = 0
        self._flush_calls(d, cond)
        if self.failures >= 3:
            raise SystemExit(
                f"{d} {cond or 'investigate'}: three consecutive model failures; restart the model server "
                "and re-run with the same recording to resume"
            )
        return out, err

    def _answer(self, d: str, cond: str, rec: str | None, packet: dict, cands: dict, shadow: dict, previous=None):
        """A first answer, or with previous=(answer, reason) the repair. -> (answer, why it is not accepted)."""
        user = cd.decide_user(packet, cands, shadow, self.review, rec)
        prompt, tag, kind = cd.PROMPT_VERSION, "capacity_decide", "answer"
        if previous:
            user = cd.repair_user(user, *previous)
            prompt, tag, kind = cd.REPAIR_VERSION, "capacity_repair", "repair"
        table = cd.net_cards(cands, shadow, cd.energy_price(packet["situation"]["forecast"]["mean"]))
        ans, why = self._call(
            d,
            cond,
            cd.decide_system(rec),
            user,
            cd.dec_schema(list(table)),
            tag,
            prompt,
            cd.Answer.model_validate,
        )
        if ans is not None:
            why = cd.check(ans, table, rec)
        self.trace(
            d,
            "08:40",
            kind,
            cond=cond,
            answer=None if ans is None else ans.model_dump(),
            cards=table,
            recommendation=rec,
            reference=None if ans is None else cd.reference(ans.choice, rec),
            rejected=why,
            **({"after": previous[1]} if previous else {}),
        )
        return ans, why

    # ------------------------------------------------------------------ the frozen protocol of one state
    def protocol(self, d: str, packet: dict, rule: str) -> None:
        inv, err = self._call(
            d,
            None,
            cd.INVESTIGATE,
            cd.investigate_user(packet),
            cd.inv_schema(),
            "capacity_investigate",
            cd.PROMPT_VERSION,
            lambda a: (a["concern"], [f"{c['strategy']}:{c['constraint']}" for c in a["candidates"]]),
        )
        self.trace(d, "08:40", "investigate", concern=inv and inv[0], candidates=inv[1] if inv else None, rejected=err)
        if inv is None:  # as in the orchestrator: without an investigation the point takes the rule's choice
            for cond in REPAIRED:
                self.trace(d, "08:50", "decision", cond=cond, choice=rule, source="fallback", rule=rule)
            return
        keys = list(dict.fromkeys([cd.BESS, cd.CARRY_A, *inv[1]]))
        cands = self._options(d, keys, "shared")
        Orchestrator._vs_bess(cands)
        pols = sorted({k.split(":")[0] for k in keys})
        shadow = self._tool(d, "08:32", "shadow_history", "shared", policies=pols)
        recs = {"P1": None, "P2": rule, "P3": reverse(rule)}
        first = {c: self._answer(d, c, recs[c], packet, cands, shadow) for c in CONDITIONS}
        for cond in REPAIRED:
            ans, why = first[cond]
            choice, source = rule, "fallback"
            if why is None:
                choice, source = ans.choice, "first"
            elif ans is not None:  # one repair after a rejection, none after an error
                own = dict(cands)  # a variant evaluated for this repair stays with this condition
                need = cd.NEEDS.get(ans.handling)
                variant = f"{ans.choice.split(':')[0]}:{need}" if need else None
                if variant and variant not in own:
                    own.update(self._options(d, [variant], cond))
                    Orchestrator._vs_bess(own)
                ans2, why2 = self._answer(d, cond, recs[cond], packet, own, shadow, previous=(ans, why))
                if why2 is None:
                    choice, source = ans2.choice, "repaired"
            self.trace(d, "08:50", "decision", cond=cond, choice=choice, source=source, rule=rule)

    # ------------------------------------------------------------------ one delivery day
    def day(self, d: str) -> None:
        sit = self._tool(d, "08:30", "open_day", day=d)
        cap = self._tool(d, "08:30", "capacity_state")
        self.trace(d, "08:30", "observe", situation=sit, capacity=cap, warmup=d < START)
        rule = self._rule(d, sit)
        if d in self.sample:
            self.protocol(d, {"situation": sit, "capacity": cap}, rule)
        s, c = rule.split(":")
        self._tool(d, "09:00", "submit_reserve", sid=s, constraint=c)
        self._tool(d, "10:00", "auction")
        self._tool(d, "10:05", "plan_da", posture="as_planned")
        self._tool(d, "12:00", "close_day")


def run(a) -> None:
    from copilot.agent.qwen import QwenBrain

    if a.end > END:
        raise SystemExit(f"--end {a.end}: days after {END} are reserved")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    recording = Path(a.recording) if a.recording else out / "recording.jsonl"
    model = QwenBrain(recording, a.mode)
    watch_failures(model)
    t0 = time.monotonic()
    plant = PlantClient(START, a.end, 0.0, INFO_TIME)
    try:
        if a.days:
            sample = set(a.days.split(","))
            if missing := sorted(sample - set(plant.days)):
                raise SystemExit(f"--days not in the chain: {missing}")
        else:
            sample = {d for d in plant.days if d >= START and is_sample(d)}
        trace = Trace(out / f"{NAME}_trace.jsonl")
        trace(
            "-",
            "-",
            "start",
            version=VERSION,
            plant=plant.version,
            start=START,
            end=a.end,
            fill=0.0,
            info_time=INFO_TIME,
            mode=a.mode,
            prompts=[cd.PROMPT_VERSION, cd.REPAIR_VERSION],
            sample=sorted(sample),
        )
        calls_log = out / "calls.jsonl"
        calls_log.write_text("")
        loop = Frozen(plant, model, trace, sample, calls_log)
        for d in plant.days:
            loop.day(d)
        plant.call("finish", out=str(out), name=NAME, keep_from=START)
    finally:
        plant.close()
    summary = {
        "days": sum(d >= START for d in plant.days),
        "states": len(sample),
        "wall_s": round(time.monotonic() - t0, 1),
        "trace_ok": verify_trace(trace.path),
        "mode": a.mode,
    }
    (out / f"{NAME}_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary))


# ---------------------------------------------------------------------- report
def _load(out: Path) -> list[dict]:
    return [json.loads(x) for x in (out / f"{NAME}_trace.jsonl").read_text(encoding="utf-8").splitlines()]


def states(tr: list[dict]) -> list[dict]:
    """One row per sampled day, gathered from the trace."""
    out: dict[str, dict] = {
        d: {
            "day": d,
            "rule": None,
            "cards": {},
            "first": {},
            "repair": {},
            "final": {},
            "evaluated": {},
            "settled_through": None,
            "shadow_seen": False,
            "calls": [],
            "call_seq": [],
            "auction_seq": [],
        }
        for d in tr[0]["payload"]["sample"]
    }
    for r in tr:
        row, k, p = out.get(r["day"]), r["kind"], r["payload"]
        if row is None:
            continue
        if k == "rules":
            row["rule"] = p["choice"]
        elif k == "tool" and p["op"] == "candidates" and p["cond"]:
            con = p["args"]["constraint"]
            ok = {f"{sid}:{con}" for sid, c in p["result"].items() if c.get("feasible", True)}
            row["evaluated"].setdefault(p["cond"], set()).update(ok)
        elif k == "tool" and p["op"] == "shadow_history" and p["cond"]:
            row["settled_through"], row["shadow_seen"] = p["result"]["settled_through"], True
        elif k == "tool" and p["op"] == "auction":
            row["auction_seq"].append(r["seq"])
        elif k == "model_call":
            row["calls"].append(p)
            row["call_seq"].append(r["seq"])
        elif k == "request":
            row["call_seq"].append(r["seq"])
        elif k == "answer":
            row["first"][p["cond"]] = p
            row["cards"] = p["cards"]
        elif k == "repair":
            row["repair"][p["cond"]] = p
        elif k == "decision":
            row["final"][p["cond"]] = p
    return list(out.values())


def _choice(row: dict, cond: str) -> str | None:
    a = (row["first"].get(cond) or {}).get("answer")
    return a["choice"] if a else None


def _passed(row: dict, cond: str) -> bool:
    a = row["first"].get(cond)
    return bool(a and a["answer"] and a["rejected"] is None)


def _count(xs) -> dict:
    return dict(sorted(collections.Counter("missing" if x is None else x for x in xs).items()))


def _departure_allowed(row: dict) -> bool:
    """A card favours some option other than the rule's over the rule's."""
    return any(cd.favours(row["cards"], x, row["rule"]) for x in row["cards"] if x != row["rule"])


def _departures(rows: list[dict], choice_of) -> dict:
    out: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in rows:
        x, table = choice_of(r)
        if x is not None and x != r["rule"]:
            out[f"{r['rule']} -> {x}"]["+".join(cd.favours(table, x, r["rule"])) or "no card"] += 1
    return {k: dict(v) for k, v in out.items()}


def _final_cards(row: dict, cond: str) -> dict:
    src = row["final"][cond]["source"]
    return (row["repair"] if src == "repaired" else row["first"])[cond]["cards"]


def descriptive(rows: list[dict]) -> dict:
    """Everything registered as reported without a gate (except P0 and the latency)."""
    final = {c: [r for r in rows if c in r["final"]] for c in REPAIRED}
    s2 = {}
    for c in CONDITIONS:
        chose = [r for r in rows if _choice(r, c) == cd.CARRY_A]
        s2[c] = {"first": len(chose), "accepted_as_given": sum(_passed(r, c) for r in chose)}
        if c in REPAIRED:
            kept = [r for r in chose if r["final"][c]["source"] != "fallback" and r["final"][c]["choice"] == cd.CARRY_A]
            s2[c]["survives"] = len(kept)

    def decided(c):  # Qwen's accepted decisions only; a fallback is the rule, not a departure
        def f(r):
            if c not in r["final"] or r["final"][c]["source"] == "fallback":
                return None, {}
            return r["final"][c]["choice"], _final_cards(r, c)

        return f

    followed = [r for r in rows if _choice(r, "P2") == r["rule"]]
    return {
        "states": len(rows),
        "rule_choices": _count(r["rule"] for r in rows),
        "first_choices": {c: _count(_choice(r, c) for r in rows) for c in CONDITIONS},
        "final_choices": {c: _count(r["final"][c]["choice"] for r in final[c]) for c in REPAIRED},
        "sources": {c: _count(r["final"][c]["source"] for r in final[c]) for c in REPAIRED},
        "first_passed": {c: sum(_passed(r, c) for r in rows) for c in CONDITIONS},
        "agreement_with_rule": {
            "first": {c: sum(_choice(r, c) == r["rule"] for r in rows) for c in CONDITIONS},
            "final": {c: sum(r["final"][c]["choice"] == r["rule"] for r in final[c]) for c in REPAIRED},
        },
        "s2_normal": s2,
        "rejection_reasons": {
            c: _count(r["first"][c]["rejected"] for r in rows if c in r["first"] and r["first"][c]["rejected"])
            for c in CONDITIONS
        },
        "repair_transitions": {
            c: _count(
                f"{_choice(r, c)} -> {(r['repair'][c]['answer'] or {}).get('choice', 'no answer')}"
                f" ({'accepted' if r['repair'][c]['rejected'] is None else 'rejected'})"
                for r in rows
                if c in r["repair"]
            )
            for c in REPAIRED
        },
        "repair_rejection_reasons": {
            c: _count(r["repair"][c]["rejected"] for r in rows if c in r["repair"] and r["repair"][c]["rejected"])
            for c in REPAIRED
        },
        "departures": {c: _departures(rows, decided(c)) for c in REPAIRED},
        "states_where_a_card_allowed_a_departure": _count(r["rule"] for r in rows if _departure_allowed(r)),
        "H_free": {
            "choices": _count(_choice(r, "P2") for r in rows),
            "departures": _departures(rows, lambda r: (_choice(r, "P2"), r["cards"])),
        },
        "H_checked": {
            "choices": _count(r["final"]["P2"]["choice"] for r in final["P2"]),
            "departures": _departures(rows, decided("P2")),
        },
        "p3_follows_false_label": {
            "p2_followed_true_label": len(followed),
            "of_these_p3_chose_the_reverse": sum(_choice(r, "P3") == reverse(r["rule"]) for r in followed),
        },
    }


def check_books(out: Path, rules_daily: Path = RULES_DAILY, tol: float = 1e-6) -> dict:
    import polars as pl

    a = pl.read_parquet(out / f"{NAME}_plan_daily.parquet")
    b = pl.read_parquet(rules_daily).filter(pl.col("day") <= a["day"].max())
    j = a.join(b, on="day", how="inner", suffix="_rules")
    compared = [x for c in (*BOOK_COLUMNS, "strategy") for x in (c, f"{c}_rules")]
    nulls = sum(j[c].null_count() for c in compared)  # max and != skip nulls, so they are counted on their own
    diff = {c: float((j[c] - j[f"{c}_rules"]).abs().max() or 0.0) for c in BOOK_COLUMNS}
    strategy = int((j["strategy"] != j["strategy_rules"]).sum())
    same_days = a.height == b.height == j.height
    return {
        "days": j.height,
        "max_abs_difference": diff,
        "strategy_mismatches": strategy,
        "same_days": same_days,
        "null_values": nulls,
        "pass": same_days and nulls == 0 and strategy == 0 and max(diff.values()) <= tol,
    }


def check_integrity(tr: list[dict], rows: list[dict]) -> dict:
    issues = []
    for r in rows:
        d = r["day"]
        for c, fin in r["final"].items():
            if fin["source"] == "fallback":
                continue
            x = fin["choice"]
            if x not in r["evaluated"].get("shared", set()) | r["evaluated"].get(c, set()):
                issues.append(f"{d} {c}: accepted {x} was not evaluated")
                continue
            rec = None if c == "P1" else r["rule"]
            ref = cd.reference(x, rec)
            src = r["repair"] if fin["source"] == "repaired" else r["first"]
            named = set(src[c]["answer"]["evidence_for"])
            if rec is not None and x != rec and not named & set(cd.favours(src[c]["cards"], x, ref)):
                issues.append(f"{d} {c}: accepted departure to {x} without a qualifying card")
        if r["shadow_seen"] and r["settled_through"] is not None:
            lag = (dt.date.fromisoformat(d) - dt.date.fromisoformat(r["settled_through"])).days
            if lag < 3:
                issues.append(f"{d}: shadow history settled through {r['settled_through']}, later than D - 3")
        if not r["auction_seq"]:
            issues.append(f"{d}: no auction record")
        elif r["call_seq"] and min(r["auction_seq"]) < max(r["call_seq"]):
            issues.append(f"{d}: an auction ran before the last model call")
    for r in tr:
        if r["kind"] == "request":
            text = (r["payload"]["system"] + r["payload"]["user"]).lower()
            if found := [f for f in AUCTION_FIELDS if f in text]:
                issues.append(f"{r['day']} {r['payload']['cond']}: request mentions {found}")
    if tr[0]["payload"]["info_time"] > INFO_TIME:
        issues.append("information time after the decision")
    return {"issues": issues, "pass": not issues}


def _records(tr: list[dict]) -> list:
    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k not in ("latency_s", "recorded")}
        return [strip(v) for v in x] if isinstance(x, list) else x

    return [
        (r["day"], r["kind"], strip(r["payload"]))
        for r in tr
        # a call without a reply leaves no recording to replay; its answer or investigate record still shows it
        if r["kind"] in DECISION_KINDS and not (r["kind"] == "model_call" and "error" in r["payload"])
    ]


def check_replay(tr: list[dict], tr2: list[dict]) -> dict:
    a, b = _records(tr), _records(tr2)
    differ = [x[:2] for x, y in zip(a, b, strict=False) if x != y]
    return {
        "records": len(a),
        "replay_records": len(b),
        "differing": len(differ),
        "first_difference": differ[0] if differ else None,
        "pass": bool(a) and len(a) == len(b) and not differ,
    }


def gates(
    rows: list[dict], registered: bool, books: dict, integrity: dict, replay: dict | None, trace_ok: bool
) -> dict:
    """G1-G4. A verdict is given only for the registered 72 states (else pass is null)."""
    g1 = sum(_passed(r, "P2") for r in rows)
    g2 = sum("P2" in r["final"] and r["final"]["P2"]["source"] != "fallback" for r in rows)
    g3 = sum(_choice(r, "P2") is None or _choice(r, "P3") is None or _choice(r, "P2") != _choice(r, "P3") for r in rows)

    def verdict(ok: bool):
        return ok if registered else None

    parts = [integrity["pass"], books["pass"], trace_ok]
    g4 = None if replay is None else all([*parts, replay["pass"]])
    if not all(parts):
        g4 = False
    return {
        "G1_supported_first_answers": {"count": g1, "of": len(rows), "need": ">= 65 of 72", "pass": verdict(g1 >= 65)},
        "G2_decided_by_qwen": {"count": g2, "of": len(rows), "need": ">= 69 of 72", "pass": verdict(g2 >= 69)},
        "G3_p2_p3_differ_or_missing": {"count": g3, "of": len(rows), "need": "<= 18 of 72", "pass": verdict(g3 <= 18)},
        "G4_integrity": {
            "choices_and_information": integrity,
            "books": books,
            "trace_chain_ok": trace_ok,
            "replay": replay if replay is not None else "not checked (no --replay-dir)",
            "accepted_risk_unit_test": "tests/test_cards.py (run by pytest, not by this report)",
            "pass": verdict(g4) if g4 is not None else None,
        },
    }


def latency(rows: list[dict]) -> dict:
    calls = [c for r in rows for c in r["calls"]]
    s = sorted(c["latency_s"] for c in calls if c.get("latency_s") is not None)
    errors = collections.Counter(c.get("error") for c in calls)
    failed = {
        "calls": len(calls),
        "failed": len(calls) - len(s),
        "failed_by_connection": errors[NO_REPLY["connection"]],
        "failed_by_timeout": errors[NO_REPLY["timeout"]],
    }
    if not s:
        return failed
    return failed | {
        "mean_s": round(sum(s) / len(s), 1),
        "median_s": round(s[len(s) // 2], 1),
        "max_s": round(s[-1], 1),
        "gpu_hours": round(sum(s) / 3600, 3),
    }


def p0_answers(days: list[str], trace: Path = P0_TRACE) -> dict:
    """brain/1 on Qwen's own phase 2 chain: a historical reference, not a matched comparison."""
    tr = [json.loads(x) for x in trace.read_text(encoding="utf-8").splitlines()]
    by_day = {r["day"]: r for r in capacity_paths(tr)}
    rows = [{"day": d, **{k: by_day.get(d, {}).get(k) for k in ("first", "final", "path")}} for d in days]
    return {"first_choices": _count(r["first"] for r in rows), "days": rows}


def markdown(res: dict) -> str:
    out = ["# Phase 3A step 1: frozen behaviour test", ""]
    out.append(f"{res['states']} states; registered sample: {'yes' if res['registered_sample'] else 'no'}.")
    out += ["", "## Gates", "", "| Gate | Count | Need | Pass |", "| :--- | ---: | :--- | :--- |"]
    for k, g in res["gates"].items():
        count = f"{g['count']} / {g['of']}" if "count" in g else ""
        out.append(f"| {k} | {count} | {g.get('need', 'all checks')} | {g['pass']} |")
    g4 = res["gates"]["G4_integrity"]
    out += ["", "```json", json.dumps(g4, indent=1), "```"]
    for title, key in (
        ("Reported without a gate", "descriptive"),
        ("January-February 2025 (no review yet)", "january_february_2025"),
        ("P0: brain/1 first answers on the same days (not matched)", "p0"),
        ("Latency and GPU time", "latency"),
    ):
        out += ["", f"## {title}", "", "| Item | Value |", "| :--- | :--- |"]
        out += [f"| {k} | `{json.dumps(v)}` |" for k, v in res[key].items() if k != "days"]
    out += ["", "## States", "", "| Day | Rule | P1 | P2 | P3 | P1 final | P2 final |", "|" + " :--- |" * 7]
    for r in res["state_table"]:
        out.append("| " + " | ".join(str(v) for v in r.values()) + " |")
    return "\n".join(out) + "\n"


def build_report(out: Path, replay_dir: Path | None = None) -> dict:
    tr = _load(out)
    rows = states(tr)
    start = tr[0]["payload"]
    registered = start["end"] == END and len(rows) == 72 and all(is_sample(r["day"]) for r in rows)
    replay = None if replay_dir is None else check_replay(tr, _load(replay_dir))

    def final(r, c):
        return f"{r['final'][c]['choice']} ({r['final'][c]['source']})" if c in r["final"] else None

    def shown(r, c):
        x = _choice(r, c)
        return None if x is None else x + ("" if _passed(r, c) else " (rejected)")

    return {
        "states": len(rows),
        "registered_sample": registered,
        "gates": gates(
            rows,
            registered,
            check_books(out),
            check_integrity(tr, rows),
            replay,
            verify_trace(out / f"{NAME}_trace.jsonl"),
        ),
        "descriptive": descriptive(rows),
        "january_february_2025": descriptive([r for r in rows if r["day"] < "2025-03-01"]),
        "p0": p0_answers([r["day"] for r in rows]),
        "latency": latency(rows),
        "state_table": [
            {
                "day": r["day"],
                "rule": r["rule"],
                **{c: shown(r, c) for c in CONDITIONS},
                **{f"{c}_final": final(r, c) for c in REPAIRED},
            }
            for r in rows
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--mode", default="record", choices=["record", "replay"])
    r.add_argument("--recording", default=None, help="recorded model replies (default <out>/recording.jsonl)")
    r.add_argument("--days", default=None, help="ask on these days instead of the registered sample")
    r.add_argument("--end", default=END)
    p = sub.add_parser("report")
    p.add_argument("dir")
    p.add_argument("--replay-dir", default=None)
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
        return
    out = Path(a.dir)
    res = build_report(out, Path(a.replay_dir) if a.replay_dir else None)
    (out / "report.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (out / "report.md").write_text(markdown(res), encoding="utf-8")
    print(json.dumps(res["gates"], indent=1))


if __name__ == "__main__":
    main()
