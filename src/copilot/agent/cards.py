"""Protocol brain/2 (docs/rules_qwen_experiment.md): net cards, reference option, checker, schemas and texts.

Two net cards compare every evaluated, feasible option with S1:normal (EUR/day): N1 the net plan value of tomorrow,
N2 the settled history of the strategy's shadow chain. A choice is justified against a reference option; a departure
from the recommendation needs a card in its favour. brain/1 is not touched.
"""

from __future__ import annotations

import json
from typing import Literal

from pydantic import Field

from copilot.agent.brain import RISKS, Strict
from copilot.agent.qwen import BASE, _f, _inv_schema, candidates_text, shadow_text, situation_text

PROMPT_VERSION = "brain/2"
REPAIR_VERSION = "brain/2+repair/1"
CARDS = ("N1", "N2")
HANDLINGS = ("none", "accepted", "buffered_soc", "conserve_cycles")
NEEDS = {"buffered_soc": "buffered", "conserve_cycles": "conserve"}  # handling -> constraint it claims
TOL = 0.5  # EUR/day: a smaller difference favours neither option
ETA_DIS = 0.95
BESS, CARRY_A = "S1:normal", "S2:normal"


class Answer(Strict):
    choice: str
    evidence_for: tuple[Literal["N1", "N2"], ...] = Field(max_length=2)
    evidence_against: tuple[Literal["N1", "N2"], ...] = Field(max_length=2)
    risk: Literal["none", "evening_spread", "reserve_prices", "delivery_risk", "thin_evidence", "concentrated_gain"]
    handling: Literal["none", "accepted", "buffered_soc", "conserve_cycles"]
    reason: str = Field(default="", max_length=600)


# ---------------------------------------------------------------------- cards and checker
def energy_price(forecast_da_mean: float) -> float:
    """v, the EUR value of one MWh left in the battery at midnight."""
    return ETA_DIS * max(forecast_da_mean, 0.0)


def net_cards(cands: dict, shadow: dict, v: float) -> dict[str, dict[str, float | None]]:
    """Cards of every evaluated, feasible option (cands carry their vs_bess differences)."""
    hist = (shadow or {}).get("policies") or {}
    out = {}
    for k, c in cands.items():
        if not c.get("feasible", True):
            continue
        if k == BESS:
            out[k] = {"N1": 0.0, "N2": 0.0}
            continue
        d = c["vs_bess"]
        strategy, constraint = k.split(":")
        h = hist.get(strategy) if constraint == "normal" else None
        out[k] = {
            "N1": d["expected_afrr_pay_eur"] + d["planned_da_eur_forecast"] + v * d["planned_e_end_mwh"],
            "N2": None if h is None else h.get("l28_vs_bess"),
        }
    return out


def favours(cards: dict, x: str, y: str) -> tuple[str, ...]:
    """The cards that favour option x over option y, compared as shown to the model (one decimal); an unavailable
    card says nothing."""
    a, b = cards.get(x), cards.get(y)
    if a is None or b is None:
        return ()
    # the outer rounding keeps float noise from turning a shown difference of 0.5 into a neutral card
    return tuple(
        n for n in CARDS if a[n] is not None and b[n] is not None and round(round(a[n], 1) - round(b[n], 1), 6) >= TOL
    )


def reference(choice: str, recommendation: str | None) -> str:
    if recommendation is None:
        return BESS if choice != BESS else CARRY_A
    if choice != recommendation:
        return recommendation
    return CARRY_A if choice == BESS else BESS


def check(ans: Answer, cards: dict, recommendation: str | None) -> str | None:
    """None if the answer passes, else the first failure. `cards` holds exactly the evaluated, feasible options."""
    x = ans.choice
    ref = reference(x, recommendation)
    if x not in cards:
        return f"the choice {x} is not an evaluated, feasible option (the reference option is {ref})"
    need = NEEDS.get(ans.handling)
    if need and x.split(":")[1] != need:
        return f"handling {ans.handling} needs the constraint {need}, but the choice is {x} (reference option {ref})"
    up, down = favours(cards, x, ref), favours(cards, ref, x)
    for n in CARDS:
        if n in ans.evidence_for and n not in up:
            return f"evidence_for names {n}, but {n} does not favour {x} over the reference option {ref}"
    for n in CARDS:
        if n in down and n not in ans.evidence_against:
            return f"evidence_against leaves out {n}, which favours the reference option {ref} over {x}"
        if n in ans.evidence_against and n not in down:
            return f"evidence_against names {n}, but {n} does not favour the reference option {ref} over {x}"
    waived = x == recommendation if recommendation is not None else not up and not down
    if not ans.evidence_for and not waived:
        return f"evidence_for is empty: choosing {x} over the reference option {ref} needs N1 or N2 in favour of {x}"
    return None


# ---------------------------------------------------------------------- schemas
def inv_schema() -> dict:
    s = _inv_schema("capacity")  # concern and candidates as brain/1; no checks: the history is always given
    del s["properties"]["checks"]
    s["required"] = list(s["properties"])
    return s


def dec_schema(evaluated: list[str]) -> dict:
    cards = {"type": "array", "items": {"type": "string", "enum": list(CARDS)}, "maxItems": len(CARDS)}
    props = {
        "choice": {"type": "string", "enum": evaluated},
        "evidence_for": cards,
        "evidence_against": cards,
        "risk": {"type": "string", "enum": list(RISKS)},
        "handling": {"type": "string", "enum": list(HANDLINGS)},
        "reason": {"type": "string", "maxLength": 400},
    }
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# ---------------------------------------------------------------------- texts (registered word for word)
INVESTIGATE = (
    BASE
    + "\n\n"
    + "Now it is D-1 08:30. You decide tomorrow's aFRR strategy and operating constraint in two steps. This is step 1: "
    "name your main concern and which further options you want evaluated. S1:normal, S2:normal and the settled "
    "history are always provided in step 2, so do not ask for them. Ask for at most 2 further options, or none if they "
    "would not change your decision. Reply in JSON."
)

_STEP2 = "Now it is D-1 08:30, step 2: decide. Choose one evaluated option."
_CARDS = (
    "Two net cards compare the options, in EUR per day, as the difference to S1:normal (S1:normal is 0). N1 is the net "
    "plan value for tomorrow: expected aFRR pay plus planned DA revenue plus the value of the energy left at midnight. "
    "N2 is the settled result of the strategy over the last 28 settled days. A card favours the option with the higher "
    "value; a difference below 0.5 favours neither; n/a means there is no card. The single amounts behind N1 are "
    "context and no reason on their own: an option that sells less in the evening keeps energy that is worth money the "
    "next day."
)
_ALONE = (
    "Compare your choice with a reference option: S1:normal if you choose another option, S2:normal if you choose "
    "S1:normal. You need at least one card that favours your choice, unless no card favours either side."
)
_ADVISED = (
    "A rules tool gives a recommendation. It is reviewed once a month and kept for the month: S2:normal if the review "
    "figure is zero or higher, S1:normal if it is negative or if there is no review yet. You have the final say. "
    "Compare your choice with a reference option: the recommended option if you depart from it; if you follow it, the "
    "other one of S1:normal and S2:normal. To depart you need at least one card that favours your choice. To follow "
    "you need none."
)
_ANSWER = (
    "Answer with: choice. evidence_for: the cards that favour your choice over the reference option. evidence_against: "
    "all cards that favour the reference option over your choice (empty if there is none). risk: the main risk of your "
    "choice. handling: accepted (you knowingly keep the risk; allowed with every option), buffered_soc (only if your "
    "choice has the constraint buffered), conserve_cycles (only if it has the constraint conserve), or none. reason: "
    "at most 60 words. Reply in JSON."
)
_REPAIR = (
    "Your previous answer {previous} was rejected: {why}. Correct it. You may keep your choice if the cards support "
    "it, or change it. evidence_for and evidence_against must match the card values against the reference option."
)


def decide_system(recommendation: str | None) -> str:
    return "\n\n".join((BASE, _STEP2, _CARDS, _ALONE if recommendation is None else _ADVISED, _ANSWER))


def investigate_user(packet: dict) -> str:
    return situation_text({"situation": packet["situation"], "capacity": packet.get("capacity")})


def options_text(cands: dict, v: float) -> str:
    """brain/1's text of each option, plus the EUR value of the energy left at midnight."""
    out = [candidates_text({})]
    for k, c in cands.items():
        lines = candidates_text({k: c}).split("\n")[1:]
        if c.get("feasible", True):
            value, diff = v * c["planned_e_end_mwh"], v * c["vs_bess"]["planned_e_end_mwh"]
            lines[-1] += f", value of that energy {_f(value)} EUR ({_f(diff)})"
        out += lines
    return "\n".join(out)


def _signed(x: float | None) -> str:
    return "n/a" if x is None else f"{round(x, 1) + 0.0:+.1f}"


def cards_text(cards: dict) -> str:
    out = ["Net cards (EUR/day, difference to S1:normal):"]
    for k, c in cards.items():
        if k == BESS:
            out.append(f"- {k}: N1 0.0, N2 0.0")
        else:
            out.append(f"- {k}: N1 {_signed(c['N1'])}, N2 {_signed(c['N2'])}")
    return "\n".join(out)


def review_text(figure: float | None) -> str:
    if figure is None:
        return "Review figure of this month: no review yet (history too short)"
    return f"Review figure of this month (S2 vs S1 over the 28 days settled at the review): {_signed(figure)} EUR/day"


def decide_user(packet: dict, cands: dict, shadow: dict, review: float | None, recommendation: str | None) -> str:
    """The decide text. Only the last line depends on the recommendation; the previous day's option never appears."""
    v = energy_price(packet["situation"]["forecast"]["mean"])
    text = "\n\n".join(
        (
            investigate_user(packet),
            options_text(cands, v),
            cards_text(net_cards(cands, shadow, v)),
            "Context, not cards\n" + shadow_text(shadow),
            review_text(review),
        )
    )
    return text if recommendation is None else f"{text}\nRecommendation of the rules tool: {recommendation}"


def repair_user(user: str, rejected: Answer, why: str) -> str:
    """`user` is the decide text of the same condition with the options now evaluated."""
    previous = json.dumps(rejected.model_dump(include={"choice", "evidence_for", "evidence_against", "handling"}))
    return user + "\n\n" + _REPAIR.format(previous=previous, why=why)
