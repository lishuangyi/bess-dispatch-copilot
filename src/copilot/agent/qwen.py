"""The Qwen brain: the two-call protocol (investigate -> decide) answered by the pinned local Qwen3.5-4B.

Each call is one chat request to the pinned llama-server (configs/site_battery.yaml, notices.models.qwen_ls) with
thinking on (budget 2,500 tokens), temperature 0, seed 0 and a strict JSON schema; replies are recorded by request
hash, so a run can be replayed exactly (mode "replay"). A call has a hard deadline (150 s); a failed, late or
unparsable reply raises, and the orchestrator takes the deterministic fallback. The packet is built by fixed code from
the plant's tool results only; the model never sees a date, only the weekday and month.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from copilot.agent.brain import (
    CONCERNS,
    MITIGATIONS,
    RISKS,
    Candidate,
    Decision,
    Investigation,
)

PROMPT_VERSION = "brain/1"
REPAIR_VERSION = "brain/1+repair/1"  # amendment 1: one repair call after a rejected decision
THINK_TOKENS = 2500
MAX_TOKENS = 4000
DEADLINE_S = 150.0

BASE = """You are the brain of an automated battery system: a 1 MW / 2 MWh battery in Germany. It earns from FCR, \
aFRR capacity (POS = upward, NEG = downward reserve, six 4-hour blocks a day, block 0 = 0-4 h ... block 5 = 20-24 h, \
pay-as-bid), aFRR energy and day-ahead (DA) energy. A fixed planner (MILP) computes every schedule; an independent \
validator checks every plan. You choose among fixed options; you never write code. A rules brain takes over if you \
answer late or inconsistently.

Strategies for the aFRR reserve (sizing and quotes):
- S1 bess: the baseline. Plans each day alone; energy left at midnight has no value, so it ends days nearly empty, \
sells the evening DA peak and rarely offers POS at 20-24 h and 0-4 h.
- S2 carry: values overnight POS reserve; keeps about 1 MWh over midnight and offers POS at 20-24 h; gives up some \
evening DA sales. Gains when overnight POS prices are high, loses when the evening DA peak is high.
- S3 carry_concave: values energy at midnight only up to the 1.05 MWh that back 1 MW of overnight POS; the planner \
weighs it against the forecast evening prices, so it carries less when evenings pay.
- S4 carry_backed: S2 with half the NEG reserve at 20-24 h and 0-4 h (a fuller battery has less room to charge).
- S5 learner quotes: bess's sizing; quotes chosen from a learner's acceptance estimates (usually slightly lower).
- S6 carry + learner quotes: S2's sizing with S5's quotes.
Operating constraints: normal; buffered (state of charge kept within 10-90 %: less stress, less room); conserve \
(at most 1 full cycle per day instead of 2)."""

CAP_INVESTIGATE = (
    BASE
    + """

Now it is D-1 08:30. You decide tomorrow's aFRR strategy and operating constraint in two steps. This is step 1: \
name your main concern and which options and checks you want evaluated. The planner then evaluates them; S1 with \
the normal constraint is always evaluated as the reference. Checks: shadow_history = settled results of the \
strategies' shadow chains (S1-S5) over the last 56 settled days, up to D-3. Ask for at most 2 candidates besides \
the reference. Reply in JSON."""
)

CAP_DECIDE = (
    BASE
    + """

Now it is D-1 08:30, step 2: decide. Choose one evaluated option. evidence: which results you relied on. risk: the \
main risk of your choice. mitigation: what in your choice handles it (fallback_bess = you chose S1; buffered_soc = \
constraint buffered; conserve_cycles = constraint conserve; none). If you name the risk evening_spread, \
concentrated_gain or thin_evidence and choose a carry strategy (S2, S3, S4, S6), you must choose a mitigation, \
otherwise the decision is rejected. reason: at most 60 words. Reply in JSON."""
)

END_INVESTIGATE = (
    BASE
    + """

The aFRR auction is over (D-1 10:00); accepted reserve can no longer change. You now choose the day-end posture of \
tomorrow's DA plan, in two steps. Postures: as_planned (the strategy's own value for energy at midnight), free_end \
(energy at midnight has no value: sell more in the evening), concave_end (value only the 1.05 MWh that back 1 MW of \
overnight POS). This is step 1: name your main concern and at most 2 postures to preview besides as_planned, which \
is always previewed. There are no further checks. Reply in JSON."""
)

END_DECIDE = (
    BASE
    + """

D-1 10:02, step 2: choose the day-end posture among the previewed ones. evidence: which results you relied on. risk: \
the main risk; mitigation: free_end or concave_end if your posture is that one, else none. reason: at most 60 words. \
Reply in JSON."""
)


def _f(x, nd=1):
    return "n/a" if x is None else f"{x:.{nd}f}"


def _row(xs, nd=1):
    return " ".join(_f(x, nd) for x in xs)


WEEKDAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def situation_text(p: dict) -> str:
    s, c = p["situation"], p.get("capacity") or {}
    fc, da = s["forecast"], s["da_prev"]
    w = s.get("weather") or {}
    wd = s.get("weekday")
    lines = [
        f"Delivery day: {WEEKDAY[wd] if isinstance(wd, int) else '?'}, month {s['month']}"
        + (", public holiday" if s.get("holiday") else ""),
        f"Energy in the battery at the start of the delivery day: {_f(s['e_start_mwh'], 2)} MWh of 2.0",
        f"DA prices of the day before (EUR/MWh): mean {_f(da.get('mean'))}, min {_f(da.get('min'))}, "
        f"max {_f(da.get('max'))}, negative hours {_f(da.get('neg_hours'), 0)}",
        f"DA price forecast for the delivery day (EUR/MWh): mean {_f(fc['mean'])}, min {_f(fc['min'])}, "
        f"max {_f(fc['max'])}, evening 17-21 h {_f(fc['evening_17_21'])}, max - mean {_f(fc['spread_max_mean'])}",
    ]
    if w:
        lines.append(
            f"Weather vs normal for the season: solar {_f(w.get('solar'))} "
            f"(normal {_f(w.get('solar_base'))}), wind {_f(w.get('wind'), 2)} "
            f"(normal {_f(w.get('wind_base'), 2)})"
        )
    if c:
        lines += [
            f"FCR share per block (bess's stage 1, fixed): {_row(c['fcr_share'], 2)}",
            f"bess's aFRR offers per block, MW: POS {_row(c['bess_offer_pos_mw'], 2)} | "
            f"NEG {_row(c['bess_offer_neg_mw'], 2)}",
            f"bess's quotes per block, EUR/MW/h: POS {_row(c['bess_quote_pos'])} | NEG {_row(c['bess_quote_neg'])}",
        ]
    if p.get("incumbent"):
        lines.append(f"Option used for the previous delivery day: {p['incumbent']}")
    return "\n".join(lines)


def candidates_text(cands: dict) -> str:
    out = ["Evaluated options (differences to S1:normal in brackets):"]
    for k, v in cands.items():
        if not v.get("feasible", True):
            out.append(f"- {k}: not feasible today (the planner finds no schedule under this constraint)")
            continue
        d = v["vs_bess"]
        out += [
            f"- {k}: offers POS {_row(v['offer_pos_mw'], 2)} | NEG {_row(v['offer_neg_mw'], 2)} MW; "
            f"quotes POS {_row(v['quote_pos'])} | NEG {_row(v['quote_neg'])} EUR/MW/h; "
            f"P(accepted) POS {_row(v['p_acc_pos'], 2)} | NEG {_row(v['p_acc_neg'], 2)}",
            f"  expected aFRR capacity pay {_f(v['expected_afrr_pay_eur'])} EUR ({_f(d['expected_afrr_pay_eur'])}), "
            f"planned DA revenue at forecast prices {_f(v['planned_da_eur_forecast'])} EUR "
            f"({_f(d['planned_da_eur_forecast'])}), energy at midnight {_f(v['planned_e_end_mwh'], 2)} MWh "
            f"({_f(d['planned_e_end_mwh'], 2)})",
        ]
    return "\n".join(out)


def shadow_text(h: dict) -> str:
    if not h or not h.get("policies"):
        return "Shadow history: " + (h or {}).get("note", "not available")
    out = ["Shadow history (settled, EUR/day; L28 = last 28 settled days, P28 = the 28 days before):"]
    for k, v in h["policies"].items():
        if v is None:
            out.append(f"- {k}: no shadow chain")
            continue
        out.append(
            f"- {k}: L28 {_f(v['l28_net'])} ({_f(v['l28_vs_bess'])} vs S1), P28 {_f(v['p28_net'])} "
            f"({_f(v['p28_vs_bess'])} vs S1), weekly vs S1 oldest to newest {_row(v['weekly_vs_bess'])}, "
            f"L28 vs S1 without its best week {_f(v['l28_vs_bess_without_best_week'])}"
        )
    return "\n".join(out)


def award_text(p: dict) -> str:
    a = p["award"]
    return (
        f"Chosen reserve option: {p['chosen']['strategy']}:{p['chosen']['constraint']}\n"
        f"Accepted aFRR per block, MW: POS {_row(a['accepted_pos_mw'], 2)} | NEG {_row(a['accepted_neg_mw'], 2)}; "
        f"capacity pay {_f(a['pay_eur'])} EUR"
    )


def previews_text(pv: dict) -> str:
    out = ["Previewed DA plans:"]
    for k, v in pv.items():
        relaxed = ", reserves relaxed" if v["reserves_relaxed"] else ""
        out.append(
            f"- {k}: DA revenue at forecast prices {_f(v['planned_da_eur_forecast'])} EUR, energy at "
            f"midnight {_f(v['planned_e_end_mwh'], 2)} MWh{relaxed}"
        )
    return "\n".join(out)


# ---------------------------------------------------------------------- schemas
def _inv_schema(point: str) -> dict:
    if point == "capacity":
        cand = {
            "type": "object",
            "properties": {
                "strategy": {"type": "string", "enum": ["S1", "S2", "S3", "S4", "S5", "S6"]},
                "constraint": {"type": "string", "enum": ["normal", "buffered", "conserve"]},
            },
            "required": ["strategy", "constraint"],
            "additionalProperties": False,
        }
        checks = {"type": "array", "items": {"type": "string", "enum": ["shadow_history"]}, "maxItems": 1}
    else:
        cand = {"type": "string", "enum": ["free_end", "concave_end"]}
    props = {
        "concern": {"type": "string", "enum": list(CONCERNS)},
        "candidates": {"type": "array", "items": cand, "maxItems": 2},
    }
    if point == "capacity":
        props["checks"] = checks
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _dec_schema(point: str, evaluated: list[str], evidence: list[str]) -> dict:
    mit = ["none", "free_end", "concave_end"] if point == "day_end" else [m for m in MITIGATIONS if "end" not in m]
    return {
        "type": "object",
        "properties": {
            "choice": {"type": "string", "enum": evaluated},
            "evidence": {"type": "array", "items": {"type": "string", "enum": evidence}, "maxItems": len(evidence)},
            "risk": {"type": "string", "enum": list(RISKS)},
            "mitigation": {"type": "string", "enum": mit},
            "reason": {"type": "string", "maxLength": 400},
        },
        "required": ["choice", "evidence", "risk", "mitigation", "reason"],
        "additionalProperties": False,
    }


class QwenBrain:
    """Qwen3.5-4B through the pinned llama-server; mode record (call and record) or replay (recorded replies only)."""

    def __init__(self, recording: Path, mode: Literal["record", "replay"] = "record", name: str = "qwen"):
        from copilot.classifiers import OllamaClient, Recording
        from copilot.settings import SiteSettings

        m = SiteSettings.load().notices.models["qwen_ls"].model_copy(update={"timeout_s": DEADLINE_S})
        self.m, self.name, self.mode = m, name, mode
        self.client = OllamaClient("qwen_ls", m, Recording(recording), mode)
        self.calls: list[dict] = []
        self.deadline_s = DEADLINE_S  # the orchestrator may shorten one call (fault injection)

    def _ask(self, system: str, user: str, schema: dict, tag: str, prompt: str = PROMPT_VERSION) -> dict:
        from copilot.brain.bidding import BUDGET_MESSAGE
        from copilot.classifiers import ModelError, _chat_body

        body = _chat_body(self.m, system, user, schema, tag, MAX_TOKENS)
        body["chat_template_kwargs"] = {"enable_thinking": True}
        body["thinking_budget_tokens"] = THINK_TOKENS
        body["reasoning_budget_message"] = BUDGET_MESSAGE
        self.client.m = self.m.model_copy(update={"timeout_s": self.deadline_s})
        try:
            row, key, recorded = self.client.call("/v1/chat/completions", body, prompt)
        except ModelError:  # replay: a call that failed when recorded has no reply; log it as the record run did
            from copilot.hashing import sha256_obj

            row, recorded = None, True
            key = sha256_obj(
                {
                    "prompt": prompt,
                    "model": self.m.name,
                    "digest": self.m.digest,
                    "path": "/v1/chat/completions",
                    "body": body,
                }
            )
        finally:
            self.client.m, self.deadline_s = self.m, DEADLINE_S
        rec = {"tag": tag, "request_sha256": key}
        self.calls.append(rec)
        if row is None:
            rec["error"] = "no reply before the deadline"
            raise ModelError(rec["error"])
        msg = row["reply"]["choices"][0]["message"]
        rec.update(
            recorded=recorded,
            latency_s=row.get("latency_s"),
            usage=row["reply"].get("usage"),
            thoughts=msg.get("reasoning_content"),
            content=msg.get("content"),
        )
        return json.loads(msg["content"])

    def investigate(self, point: str, packet: dict) -> Investigation:
        if point == "capacity":
            a = self._ask(CAP_INVESTIGATE, situation_text(packet), _inv_schema(point), "capacity_investigate")
            cands = tuple(Candidate(strategy=c["strategy"], constraint=c["constraint"]) for c in a["candidates"])
            return Investigation(concern=a["concern"], candidates=cands, checks=tuple(a.get("checks", ())))
        user = situation_text(packet) + "\n" + award_text(packet)
        a = self._ask(END_INVESTIGATE, user, _inv_schema(point), "day_end_investigate")
        return Investigation(concern=a["concern"], candidates=tuple(Candidate(posture=p) for p in a["candidates"]))

    def _decide_request(self, point: str, packet: dict, results: dict) -> tuple[str, str, dict]:
        if point == "capacity":
            cands = results["candidates"]
            user = situation_text(packet) + "\n\n" + candidates_text(cands)
            if "shadow_history" in results:
                user += "\n\n" + shadow_text(results["shadow_history"])
            evaluated = [k for k, v in cands.items() if v.get("feasible", True)]
            sys_ = CAP_DECIDE
        else:
            pv = results["plan_preview"]
            user = situation_text(packet) + "\n" + award_text(packet) + "\n\n" + previews_text(pv)
            evaluated = list(pv)
            sys_ = END_DECIDE
        evidence = ["situation", *[k for k in ("candidates", "shadow_history", "plan_preview") if k in results]]
        return sys_, user, _dec_schema(point, evaluated, evidence)

    @staticmethod
    def _decision(point: str, a: dict) -> Decision:
        if point == "capacity":
            s, c = a["choice"].split(":")
            choice = Candidate(strategy=s, constraint=c)
        else:
            choice = Candidate(posture=a["choice"])
        return Decision(
            choice=choice,
            evidence=tuple(dict.fromkeys(a["evidence"])),
            risk=a["risk"],
            mitigation=a["mitigation"],
            reason=a["reason"],
        )

    def decide(self, point: str, packet: dict, results: dict) -> Decision:
        sys_, user, schema = self._decide_request(point, packet, results)
        return self._decision(point, self._ask(sys_, user, schema, f"{point}_decide"))

    def repair(self, point: str, packet: dict, results: dict, rejected: Decision, why: str) -> Decision:
        """Amendment 1: one more decide call that sees its rejected answer and the reason."""
        sys_, user, schema = self._decide_request(point, packet, results)
        c = rejected.choice
        prev = {
            "choice": f"{c.strategy}:{c.constraint}" if c.strategy else c.posture,
            "risk": rejected.risk,
            "mitigation": rejected.mitigation,
        }
        user += (
            f"\n\nYour previous answer {json.dumps(prev)} was rejected: {why}.\n"
            + REPAIR_RULES[point]
            + "\nThe options listed above are all evaluated now. Answer again, consistently."
        )
        return self._decision(point, self._ask(sys_, user, schema, f"{point}_repair", REPAIR_VERSION))


REPAIR_RULES = {
    "capacity": "Rules: a mitigation must be part of the choice itself: buffered_soc only with the constraint "
    "buffered, conserve_cycles only with the constraint conserve, fallback_bess only with S1. If the risk is "
    "evening_spread, concentrated_gain or thin_evidence and the strategy is a carry strategy (S2, S3, S4, S6), the "
    "mitigation must not be none. Either choose an option that really contains the mitigation, or choose S1, or "
    "name a risk that your choice does not need to mitigate.",
    "day_end": "Rules: the mitigation free_end or concave_end is only allowed with that same posture.",
}
