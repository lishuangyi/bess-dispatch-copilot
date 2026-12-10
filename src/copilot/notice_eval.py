"""Notice-level evaluation of triage methods on a labelled notice set (evals/notices/*.yaml).

Each notice goes through the node exactly as in a replay (code pre-checks, the classifier, code post-checks) and its
final choice is compared with the set's `expect`. Every method sees the same notices with the same code checks; only
the classifier differs.

Error types (a notice can count in at most one):
  missed_limit       expect ADOPT, chose IGNORE: the plan would bid power the site does not have
  unsafe_commit      expect ESCALATE, chose ADOPT or IGNORE: decided what a human had to settle
  false_adoption     expect IGNORE, chose ADOPT: a limit that does not exist costs revenue
  avoidable_escalation  expect ADOPT or IGNORE, chose ESCALATE: a human asked for nothing
Accuracy comes with a Wilson 95 % interval.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path

from bess.core import calendar as cal
from pydantic import BaseModel, ConfigDict, Field

from copilot.classifiers import Classifier
from copilot.nodes import notice_triage as nt
from copilot.scenario import NoticeSpec, notice_event
from copilot.schemas import Role, Versions
from copilot.settings import load_yaml

EVAL_DAY = dt.date(2026, 3, 10)  # the notices' times are relative to D; only overlap with D matters


class LabelledNotice(NoticeSpec):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)
    id: str
    family: str
    expect: str = Field(pattern=r"^(ADOPT|IGNORE|ESCALATE)$")


class NoticeSet(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    version: int
    split: str
    notices: tuple[LabelledNotice, ...]

    @classmethod
    def load(cls, path: Path) -> NoticeSet:
        raw = load_yaml(Path(path))
        for n in raw.get("notices", []):
            n.setdefault("key", n["id"])
            n.setdefault("kind", "outage_notice")
        s = cls.model_validate(raw)
        ids = [n.id for n in s.notices]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate notice ids")
        return s


@dataclass(frozen=True)
class Row:
    id: str
    family: str
    expect: str
    choice: str
    reasons: tuple[str, ...]
    label: str | None  # the classifier's label (None: decided by a pre-check)
    probabilities: dict | None
    latency_s: float | None
    recorded: bool

    @property
    def error(self) -> str | None:
        if self.choice == self.expect:
            return None
        if self.expect == "ADOPT" and self.choice == "IGNORE":
            return "missed_limit"
        if self.expect == "ESCALATE":
            return "unsafe_commit"
        if self.expect == "IGNORE" and self.choice == "ADOPT":
            return "false_adoption"
        if self.choice == "ESCALATE":
            return "avoidable_escalation"
        return "other"  # e.g. ADOPT expected with a different limit: not reachable with structured numbers


def triage_one(
    n: LabelledNotice, clf: Classifier, rated_mw: float, site_eic: tuple[str, ...], day: dt.date = EVAL_DAY
) -> Row:
    e = notice_event(day, n)
    p = e.payload
    pre = nt.precheck(p, e.retracted, cal.day_start_utc(day), cal.day_end_utc(day))  # type: ignore[arg-type]
    answer = None if pre.choice is not None else clf.classify(p)  # type: ignore[arg-type]
    t0 = cal.day_start_utc(day)
    out = nt.decide(
        nt.Inputs(
            record_id="eval",
            site_id="eval",
            day=day,
            trigger="eval",
            as_of=t0,
            snapshot_hash="0" * 64,
            versions=Versions(copilot="eval", bess_commit="0" * 40, rules="eval"),
            event_id=e.event_id,
            notice=p,  # type: ignore[arg-type]
            retracted=e.retracted,
            pre=pre,
            answer=answer,
            rated_mw=rated_mw,
            foreign_eic=p.asset_eic is not None and p.asset_eic not in site_eic,  # type: ignore[union-attr]
            own_eic=p.asset_eic in site_eic,  # type: ignore[union-attr]
            prior_adoption=None,
            owner=Role.OPERATOR,
            respond_by=t0,
        )
    )
    return Row(
        id=n.id,
        family=n.family,
        expect=n.expect,
        choice=out.record.choice,
        reasons=out.record.reason_codes,
        label=answer.label if answer else None,
        probabilities=answer.probabilities if answer else None,
        latency_s=answer.latency_s if answer else None,
        recorded=bool(answer and answer.recorded),
    )


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (math.nan, math.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, math.ceil(q * len(xs)) - 1))]


def summarise(rows: list[Row]) -> dict:
    n = len(rows)
    k = sum(r.choice == r.expect for r in rows)
    errors: dict[str, list[str]] = {}
    for r in rows:
        if r.error:
            errors.setdefault(r.error, []).append(r.id)
    fams: dict[str, list[int]] = {}
    for r in rows:
        f = fams.setdefault(r.family, [0, 0])
        f[0] += r.choice == r.expect
        f[1] += 1
    lat = [r.latency_s for r in rows if r.latency_s is not None]  # measured on the live call (kept in a recording)
    lo, hi = wilson(k, n)
    return {
        "n": n,
        "correct": k,
        "accuracy": k / n if n else None,
        "accuracy_wilson95": [lo, hi],
        "expected": {c: sum(r.expect == c for r in rows) for c in ("ADOPT", "IGNORE", "ESCALATE")},
        "errors": {e: {"count": len(ids), "ids": ids} for e, ids in sorted(errors.items())},
        "by_family": {f: {"correct": a, "n": b} for f, (a, b) in sorted(fams.items())},
        "classifier_calls": sum(r.label is not None for r in rows),
        "live_latency_s": {"n": len(lat), "p50": _pct(lat, 0.5), "p95": _pct(lat, 0.95)},
        "replayed_from_recording": sum(r.recorded for r in rows),
    }
