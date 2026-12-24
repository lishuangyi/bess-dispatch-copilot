"""The brain's decision protocol: two calls per decision point, both answered in fixed schemas.

Call 1, investigate: what is the concern, which candidates (at most two besides the bess reference) and which checks
(at most two from the menu) to run. The orchestrator runs them with the plant tools; the bess reference and the
mandatory indicators of every candidate are always included.
Call 2, decide: the choice (only an evaluated candidate), the ids of the tool results it rests on, the main risk and
the mitigation, and a short reason. A deterministic predicate rejects a choice its own stated risk contradicts.

Decision points (docs/brain_system.md): "capacity" at D-1 08:30 (strategy and operating constraint of the aFRR
offers), "day_end" at 10:02 (the day-end posture of the DA plan, after the award).

Brains here are deterministic: FixedBrain (one strategy throughout) and RulesBrain (carry_first, reviewed monthly).
The LLM brains implement the same two methods: qwen.py (Qwen decides) and advised.py (the rule recommends, Qwen
decides).
"""

from __future__ import annotations

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

STRATEGIES = ("S1", "S2", "S3", "S4", "S5", "S6")
CARRY = ("S2", "S3", "S4", "S6")
CONSTRAINTS = ("normal", "buffered", "conserve")
POSTURES = ("as_planned", "free_end", "concave_end")
CHECKS = {"capacity": ("shadow_history",), "day_end": ()}  # day-end candidates are always previewed
CONCERNS = ("none", "overnight_carry", "evening_spread", "reserve_prices", "delivery_risk", "thin_evidence")
RISKS = ("none", "evening_spread", "reserve_prices", "delivery_risk", "thin_evidence", "concentrated_gain")
MITIGATIONS = ("none", "fallback_bess", "buffered_soc", "conserve_cycles", "free_end", "concave_end")
REFERENCE = {"capacity": {"strategy": "S1", "constraint": "normal"}, "day_end": {"posture": "as_planned"}}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Candidate(Strict):
    strategy: Literal["S1", "S2", "S3", "S4", "S5", "S6"] | None = None
    constraint: Literal["normal", "buffered", "conserve"] | None = None
    posture: Literal["as_planned", "free_end", "concave_end"] | None = None

    @property
    def key(self) -> str:
        return f"{self.strategy}:{self.constraint}" if self.strategy else f"posture:{self.posture}"


class Investigation(Strict):
    concern: Literal["none", "overnight_carry", "evening_spread", "reserve_prices", "delivery_risk", "thin_evidence"]
    candidates: tuple[Candidate, ...] = Field(max_length=2)
    checks: tuple[str, ...] = Field(default=(), max_length=2)


class Decision(Strict):
    choice: Candidate
    evidence: tuple[str, ...] = Field(default=(), max_length=6)
    risk: Literal["none", "evening_spread", "reserve_prices", "delivery_risk", "thin_evidence", "concentrated_gain"]
    mitigation: Literal["none", "fallback_bess", "buffered_soc", "conserve_cycles", "free_end", "concave_end"]
    reason: str = Field(default="", max_length=600)


class Brain(Protocol):
    name: str

    def investigate(self, point: str, packet: dict) -> Investigation: ...

    def decide(self, point: str, packet: dict, results: dict) -> Decision: ...


def well_formed(point: str, inv: Investigation) -> str | None:
    """None if the investigation fits the decision point's menu, else the reason it does not."""
    for c in inv.candidates:
        if point == "capacity" and (c.strategy is None or c.constraint is None or c.posture is not None):
            return "a capacity candidate needs a strategy and a constraint"
        if point == "day_end" and (c.posture is None or c.strategy is not None):
            return "a day-end candidate needs a posture only"
    bad = [c for c in inv.checks if c not in CHECKS[point]]
    return f"unknown checks {bad}" if bad else None


def consistent(point: str, dec: Decision, evaluated: set[str]) -> str | None:
    """None if the decision may be executed, else why not (deterministic predicates)."""
    if dec.choice.key not in evaluated:
        return f"choice {dec.choice.key} was not evaluated"
    if point == "capacity":
        s, c = dec.choice.strategy, dec.choice.constraint
        stated = dec.risk in ("evening_spread", "concentrated_gain", "thin_evidence")
        if stated and s in CARRY and dec.mitigation == "none":
            return f"states risk {dec.risk} but keeps a carry strategy without mitigation"
        if dec.mitigation == "fallback_bess" and s != "S1":
            return "mitigation fallback_bess but the choice is not bess"
        if dec.mitigation == "buffered_soc" and c != "buffered":
            return "mitigation buffered_soc but the constraint is not buffered"
        if dec.mitigation == "conserve_cycles" and c != "conserve":
            return "mitigation conserve_cycles but the constraint is not conserve"
    else:
        if dec.mitigation in ("free_end", "concave_end") and dec.choice.posture != dec.mitigation:
            return f"mitigation {dec.mitigation} but the posture is {dec.choice.posture}"
    return None


class FixedBrain:
    """One strategy every day, day end as planned (reproduces the research chains)."""

    def __init__(self, strategy: str, constraint: str = "normal"):
        self.c = Candidate(strategy=strategy, constraint=constraint)
        self.name = f"fixed_{strategy}" + ("" if constraint == "normal" else f"_{constraint}")

    def investigate(self, point: str, packet: dict) -> Investigation:
        if point == "capacity":
            return Investigation(concern="none", candidates=(self.c,) if self.c.strategy != "S1" else ())
        return Investigation(concern="none", candidates=())

    def decide(self, point: str, packet: dict, results: dict) -> Decision:
        if point == "capacity":
            return Decision(choice=self.c, risk="none", mitigation="none", reason="fixed strategy")
        return Decision(choice=Candidate(posture="as_planned"), risk="none", mitigation="none", reason="fixed")


class RulesBrain:
    """carry_first (experiment 7's strongest deterministic operator): at the first delivery day of each month, use
    carry_A (S2) unless its last 28 settled shadow days are below bess's, then bess (S1); keep it the whole month.
    No history yet (fewer than 56 settled days): keep the incumbent (bess at the start)."""

    name = "rules"

    def __init__(self):
        self.incumbent = Candidate(strategy="S1", constraint="normal")
        self.reviewed = False  # whether a monthly review has taken place, and its figure (None: history too short)
        self.review_figure: float | None = None

    @staticmethod
    def _review(packet: dict) -> bool:
        return packet["situation"]["day"].endswith("-01")

    def investigate(self, point: str, packet: dict) -> Investigation:
        if point == "day_end":
            return Investigation(concern="none", candidates=())
        if self._review(packet):
            return Investigation(
                concern="none", candidates=(Candidate(strategy="S2", constraint="normal"),), checks=("shadow_history",)
            )
        cand = () if self.incumbent.strategy == "S1" else (self.incumbent,)
        return Investigation(concern="none", candidates=cand)

    def decide(self, point: str, packet: dict, results: dict) -> Decision:
        if point == "day_end":
            return Decision(
                choice=Candidate(posture="as_planned"), risk="none", mitigation="none", reason="day end as planned"
            )
        if self._review(packet):
            h = (results.get("shadow_history") or {}).get("policies") or {}
            s2 = h.get("S2")
            self.reviewed, self.review_figure = True, (s2 or {}).get("l28_vs_bess")
            if s2 is not None and s2.get("l28_vs_bess") is not None:
                if s2["l28_vs_bess"] < 0:
                    self.incumbent = Candidate(strategy="S1", constraint="normal")
                    return Decision(
                        choice=self.incumbent,
                        evidence=("shadow_history",),
                        risk="evening_spread",
                        mitigation="fallback_bess",
                        reason=f"carry_A last 28 settled days {s2['l28_vs_bess']:+.1f} EUR/day vs bess",
                    )
                self.incumbent = Candidate(strategy="S2", constraint="normal")
                return Decision(
                    choice=self.incumbent,
                    evidence=("shadow_history",),
                    risk="none",
                    mitigation="none",
                    reason=f"carry_A last 28 settled days {s2['l28_vs_bess']:+.1f} EUR/day vs bess",
                )
        return Decision(choice=self.incumbent, risk="none", mitigation="none", reason="incumbent kept")
