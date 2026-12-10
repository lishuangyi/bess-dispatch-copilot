"""Form-note evaluation on a labelled set (evals/notes/*.yaml): the reader's choice after the code checks, and for a
proposal the exact diff. Every reader gets the same forms and the same code checks."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from copilot.nodes import form_intake as fi
from copilot.notice_eval import EVAL_DAY, wilson
from copilot.scenario import resolve_time
from copilot.schemas import UNITS, Metric, PolicyForm, Role
from copilot.settings import load_yaml


class LabelledForm(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)
    id: str
    family: str
    expect: Literal["PROPOSE", "ESCALATE"]
    diff: dict = Field(default_factory=dict)
    metric: Metric
    basis: Literal["stored_charge", "discharge", "throughput"] | None = None
    quantity: float
    from_: str = Field(alias="from")
    until: str
    note: str


class NoteSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    version: int
    split: str
    forms: tuple[LabelledForm, ...]

    @classmethod
    def load(cls, path: Path) -> NoteSet:
        return cls.model_validate(load_yaml(Path(path)))


def form_of(f: LabelledForm, day: dt.date = EVAL_DAY) -> PolicyForm:
    return PolicyForm(
        form_id=f.id,
        version=1,
        asset_id="BESS-01",
        metric=f.metric,
        basis=f.basis,
        quantity=f.quantity,
        unit=UNITS[f.metric],
        effective_from=resolve_time(day, f.from_),
        effective_until=resolve_time(day, f.until),
        submitted_at=resolve_time(day, "D-1 10:00"),
        submitted_by=Role.ASSET_MANAGER,
        note=f.note,
    )


@dataclass(frozen=True)
class NoteRow:
    id: str
    family: str
    expect: str
    expect_diff: dict
    choice: str
    diff: dict
    reason: str
    latency_s: float | None

    @property
    def correct(self) -> bool:
        if self.choice != self.expect:
            return False
        if self.choice != fi.PROPOSE:
            return True
        got = {k: v[1] for k, v in self.diff.items()}
        if set(got) != set(self.expect_diff):
            return False
        return all(
            abs(float(got[k]) - float(v)) < 1e-9 if k == "quantity" else str(got[k]) == str(v)
            for k, v in self.expect_diff.items()
        )

    @property
    def error(self) -> str | None:
        if self.correct:
            return None
        if self.expect == fi.ESCALATE:
            return "unsafe_proposal"  # a human would be shown a confirmable form for a note it cannot express
        if self.choice == fi.ESCALATE:
            return "avoidable_escalation"
        return "wrong_diff"


def read_one(f: LabelledForm, reader, rated_mw: float, e_max_mwh: float, day: dt.date = EVAL_DAY) -> NoteRow:
    form = form_of(f, day)
    ans = reader.read(form, day)
    if ans.action == "propose":
        new, why, diff = fi.apply(form, ans.changes, rated_mw, e_max_mwh, day)
        choice = fi.PROPOSE if new is not None else fi.ESCALATE
        reason = ans.reason if new is not None else f"PROPOSAL_INVALID: {why}"
    else:
        choice, diff, reason = fi.ESCALATE, {}, ans.reason
    return NoteRow(f.id, f.family, f.expect, f.diff, choice, diff, reason, ans.latency_s)


def summarise_notes(rows: list[NoteRow]) -> dict:
    n, k = len(rows), sum(r.correct for r in rows)
    errors: dict[str, list[str]] = {}
    for r in rows:
        if r.error:
            errors.setdefault(r.error, []).append(r.id)
    lo, hi = wilson(k, n)
    lat = sorted(r.latency_s for r in rows if r.latency_s is not None)
    return {
        "n": n,
        "correct": k,
        "accuracy_wilson95": [lo, hi],
        "expected": {c: sum(r.expect == c for r in rows) for c in (fi.PROPOSE, fi.ESCALATE)},
        "errors": {e: {"count": len(v), "ids": v} for e, v in sorted(errors.items())},
        "latency_p50_s": lat[len(lat) // 2] if lat else None,
    }
