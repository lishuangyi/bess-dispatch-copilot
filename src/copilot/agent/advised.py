"""The combined brain `rules+qwen`: the rule recommends, Qwen decides (docs/rules_qwen_experiment.md, addendum).

At the capacity point (08:30) this is protocol brain/2 in condition P2, word for word: S1:normal, S2:normal and the
settled history are always shown, with the net cards, the figure of the monthly review and the rule's recommendation; a
departure needs a card in its favour (cards.check). The day-end point is QwenBrain's, unchanged. The orchestrator
computes the recommendation, which is also the fallback, and puts it into the packet as `advice`.
"""

from __future__ import annotations

from typing import Literal

from copilot.agent import cards as cd
from copilot.agent.brain import Candidate, Investigation, Strict, consistent
from copilot.agent.qwen import PROMPT_VERSION as DAY_END_PROMPT
from copilot.agent.qwen import QwenBrain


class AdvisedDecision(Strict):
    """cards.Answer under the field names of brain.Decision: evidence = evidence_for, mitigation = handling."""

    choice: Candidate
    evidence: tuple[Literal["N1", "N2"], ...]
    evidence_against: tuple[Literal["N1", "N2"], ...]
    risk: str
    mitigation: Literal["none", "accepted", "buffered_soc", "conserve_cycles"]
    reason: str

    @classmethod
    def of(cls, a: cd.Answer) -> AdvisedDecision:
        s, c = a.choice.split(":")
        return cls(
            choice=Candidate(strategy=s, constraint=c),
            evidence=a.evidence_for,
            evidence_against=a.evidence_against,
            risk=a.risk,
            mitigation=a.handling,
            reason=a.reason,
        )

    def answer(self) -> cd.Answer:
        return cd.Answer(
            choice=self.choice.key,
            evidence_for=self.evidence,
            evidence_against=self.evidence_against,
            risk=self.risk,
            handling=self.mitigation,
            reason=self.reason,
        )


class AdvisedQwenBrain(QwenBrain):
    always = (cd.BESS, cd.CARRY_A)  # the options that are evaluated without being asked for
    prompts = (cd.PROMPT_VERSION, cd.REPAIR_VERSION, DAY_END_PROMPT)

    def __init__(self, recording, mode: Literal["record", "replay"] = "record", name: str = "rules_qwen"):
        super().__init__(recording, mode, name)

    @staticmethod
    def _table(packet: dict, results: dict) -> dict:
        v = cd.energy_price(packet["situation"]["forecast"]["mean"])
        return cd.net_cards(results["candidates"], results["shadow_history"], v)

    def _decide_capacity(self, packet: dict, results: dict, rejected: tuple[AdvisedDecision, str] | None = None):
        table = self._table(packet, results)
        if not table:
            raise ValueError("no option has a schedule under the limits known now")
        advice = packet["advice"]
        rec = advice["recommendation"]
        user = cd.decide_user(packet, results["candidates"], results["shadow_history"], advice["review_figure"], rec)
        tag, prompt = "capacity_decide", cd.PROMPT_VERSION
        if rejected:
            user = cd.repair_user(user, rejected[0].answer(), rejected[1])
            tag, prompt = "capacity_repair", cd.REPAIR_VERSION
        raw = self._ask(cd.decide_system(rec), user, cd.dec_schema(list(table)), tag, prompt)
        return AdvisedDecision.of(cd.Answer.model_validate(raw))

    # ------------------------------------------------------------------ the brain protocol
    def investigate(self, point: str, packet: dict) -> Investigation:
        if point != "capacity":
            return super().investigate(point, packet)
        user = cd.investigate_user(packet)
        a = self._ask(cd.INVESTIGATE, user, cd.inv_schema(), "capacity_investigate", cd.PROMPT_VERSION)
        cands = tuple(Candidate(strategy=c["strategy"], constraint=c["constraint"]) for c in a["candidates"])
        return Investigation(concern=a["concern"], candidates=cands)

    def decide(self, point: str, packet: dict, results: dict):
        if point != "capacity":
            return super().decide(point, packet, results)
        return self._decide_capacity(packet, results)

    def repair(self, point: str, packet: dict, results: dict, rejected, why: str):
        if point != "capacity":
            return super().repair(point, packet, results, rejected, why)
        return self._decide_capacity(packet, results, (rejected, why))

    def judge(self, point: str, dec, evaluated: set[str], packet: dict, results: dict) -> str | None:
        """None if the decision may be executed, else why not."""
        if point != "capacity":
            return consistent(point, dec, evaluated)
        return cd.check(dec.answer(), self._table(packet, results), packet["advice"]["recommendation"])

    def basis(self, point: str, dec, packet: dict, results: dict) -> dict:
        """What the trace keeps with a decision: the advice, the cards and the option it was compared with."""
        if point != "capacity":
            return {}
        rec = packet["advice"]["recommendation"]
        return packet["advice"] | {
            "cards": self._table(packet, results),
            "reference": cd.reference(dec.choice.key, rec),
        }
