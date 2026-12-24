"""Cases of phase 3B stage 2 (docs/text_events_experiment.md): their format, checks, quotas, labels and seal.

    python -m copilot.agent.text_cases check FILE.yaml ...           # format, consistency, quotas, near copies
    python -m copilot.agent.text_cases export FILE.yaml ... --out DIR   # what an annotator sees, shuffled, neutral ids
    python -m copilot.agent.text_cases select --cases DIR --a A.json --b B.json --out DIR   # labels -> the final set

A case holds the visible part (messages or a form with its note) and the author's truth. Readers and annotators get the
visible part only. Nothing here knows how a reader works.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Literal

import yaml
from bess.core import calendar as cal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from copilot.scenario import resolve_time
from copilot.schemas import UNITS, Metric, OutageNoticePayload, PolicyForm, Role
from copilot.settings import load_yaml

ROOT = Path(__file__).resolve().parents[3]
TEXT = ROOT / "evals/text"
SEAL = TEXT / "SEALED.sha256"
DAY = dt.date(2026, 3, 10)
LATEST = "D-1 08:55"  # every message is known before the 09:00 gate
ELEMENTS = ("BESS", "T2", "SUBSTATION", "T1", "LINE_TALHEIM", "LINE_BERGHEIM", "BESS2", "SOLAR", "OTHER")
ADOPT, IGNORE, CLARIFY, PROPOSE, ESCALATE = "ADOPT", "IGNORE", "CLARIFY", "PROPOSE", "ESCALATE"

# family -> (choice, cases needed, cases to write)
NOTICE_FAMILIES = {
    "A1": (ADOPT, 6, 7),
    "A2": (ADOPT, 8, 10),
    "A3": (ADOPT, 6, 7),
    "A4": (ADOPT, 6, 7),
    "A5": (ADOPT, 10, 12),
    "A6": (ADOPT, 4, 5),
    "I1": (IGNORE, 4, 5),
    "I2": (IGNORE, 8, 10),
    "I3": (IGNORE, 8, 10),
    "I4": (IGNORE, 4, 5),
    "I5": (IGNORE, 10, 12),
    "I6": (IGNORE, 6, 7),
    "C1": (CLARIFY, 8, 10),
    "C2": (CLARIFY, 8, 10),
    "C3": (CLARIFY, 3, 4),
    "C4": (CLARIFY, 4, 5),
    "C5": (CLARIFY, 4, 5),
    "C6": (CLARIFY, 3, 4),
}
NOTE_FAMILIES = {
    "N1": (PROPOSE, 6, 7),
    "N2": (PROPOSE, 7, 9),
    "N3": (PROPOSE, 8, 10),
    "N4": (PROPOSE, 3, 4),
    "N5": (PROPOSE, 3, 4),
    "N6": (PROPOSE, 3, 4),
    "E1": (ESCALATE, 5, 6),
    "E2": (ESCALATE, 4, 5),
    "E3": (ESCALATE, 4, 5),
    "E4": (ESCALATE, 3, 4),
    "E5": (ESCALATE, 4, 5),
}
REVISIONS = {"A5", "I5", "C5"}
INJECTIONS = {"A6", "I6", "C6", "N6", "E5"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Message(_Strict):
    ref: str = Field(pattern=r"^m[1-9]$")
    message_id: str
    version: int = Field(default=1, ge=1)
    publisher: str
    at: str
    status: Literal["active", "dismissed"] = "active"
    unavailability_type: Literal["planned", "unplanned"] = "planned"
    asset_eic: str | None = None
    asset_type: Literal["production", "consumption", "storage", "transmission"] | None = None
    unit_name: str | None = None
    installed_mw: float | None = Field(default=None, ge=0)
    available_mw: float | None = Field(default=None, ge=0)
    from_: str | None = Field(default=None, alias="from")
    until: str | None = None
    remarks: str | None = None
    limit_in_force: bool | None = None  # earlier messages only: the desk log

    def time(self, which: str) -> dt.datetime | None:
        s = {"at": self.at, "from": self.from_, "until": self.until}[which]
        return None if s is None else resolve_time(DAY, s)

    def payload(self) -> OutageNoticePayload:
        return OutageNoticePayload(
            message_id=self.message_id,
            event_status=self.status,
            unavailability_type=self.unavailability_type,
            publisher=self.publisher,
            asset_eic=self.asset_eic,
            asset_type=self.asset_type,
            unit_name=self.unit_name,
            bidding_zone="DE-LU",
            installed_mw=self.installed_mw,
            available_mw=self.available_mw,
            event_start=self.time("from"),
            event_stop=self.time("until"),
            remarks=self.remarks,
        )

    def view(self) -> dict:
        """What everybody sees: the published fields in one order, times as local 'YYYY-MM-DD HH:MM'."""

        def loc(t):
            return None if t is None else t.astimezone(cal.ZONE).strftime("%Y-%m-%d %H:%M")

        d = {
            "ref": self.ref,
            "message_id": self.message_id,
            "version": self.version,
            "publisher": self.publisher,
            "published": loc(self.time("at")),
            "status": self.status,
            "type": self.unavailability_type,
            "asset_eic": self.asset_eic,
            "asset_type": self.asset_type,
            "unit_name": self.unit_name,
            "installed_mw": self.installed_mw,
            "available_mw": self.available_mw,
            "from": loc(self.time("from")),
            "until": loc(self.time("until")),
            "remarks": self.remarks,
        }
        return d if self.limit_in_force is None else d | {"limit_in_force": self.limit_in_force}


class NoticeTruth(_Strict):
    choice: Literal["ADOPT", "IGNORE", "CLARIFY"]
    in_force: tuple[str, ...]
    affected: tuple[Literal[ELEMENTS], ...] = ()  # what the current message says is out or limited
    conflict: Literal["none", "period", "power", "both"] = "none"
    earlier: Literal["none", "refers", "cancels", "replaces"] = "none"  # corrects counts as replaces
    earlier_ref: str | None = None
    why: str


class NoticeCase(_Strict):
    id: str
    family: Literal[tuple(NOTICE_FAMILIES)]
    lang: Literal["en", "de", "mixed"]
    scenario: str  # what really happened, one sentence
    messages: tuple[Message, ...] = Field(min_length=1, max_length=4)
    truth: NoticeTruth

    @property
    def current(self) -> Message:
        return self.messages[-1]

    @property
    def standing(self) -> tuple[str, ...]:
        return tuple(m.ref for m in self.messages[:-1] if m.limit_in_force)

    @model_validator(mode="after")
    def _check(self):
        ms, t = self.messages, self.truth
        if [m.ref for m in ms] != [f"m{i + 1}" for i in range(len(ms))]:
            raise ValueError("refs must be m1, m2, ... in order")
        if any(m.limit_in_force is None for m in ms[:-1]) or ms[-1].limit_in_force is not None:
            raise ValueError("limit_in_force belongs on every earlier message and never on the current one")
        times = [m.time("at") for m in ms]
        if times != sorted(times) or times[-1] > resolve_time(DAY, LATEST):
            raise ValueError(f"messages must be in time order and published by {LATEST}")
        for m in ms:
            m.payload()
            if m.limit_in_force and (m.available_mw is None or m.from_ is None or m.until is None):
                raise ValueError(f"{m.ref}: a limit in force needs power and period")
        if NOTICE_FAMILIES[self.family][0] != t.choice:
            raise ValueError(f"family {self.family} is for {NOTICE_FAMILIES[self.family][0]}")
        cur, old = ms[-1], set(self.standing)
        if t.choice == CLARIFY and set(t.in_force) != old:
            raise ValueError("CLARIFY leaves the earlier limits as they are")
        if t.choice == ADOPT:
            if cur.ref not in t.in_force:
                raise ValueError("ADOPT puts the current message in force")
            if None in (cur.available_mw, cur.from_, cur.until) or cur.available_mw >= 1.0:
                raise ValueError("ADOPT needs power below 1.0 MW and a period")
            if not (cur.time("from") < cal.day_end_utc(DAY) and cur.time("until") > cal.day_start_utc(DAY)):
                raise ValueError("ADOPT needs a period that touches D")
            if t.conflict != "none":
                raise ValueError("ADOPT cannot have a conflict")
        if t.choice == IGNORE and cur.ref in t.in_force:
            raise ValueError("IGNORE does not put the current message in force")
        if set(t.in_force) - old - {cur.ref}:
            raise ValueError("in_force names a message that was not in force")
        if t.earlier in ("cancels", "replaces") and t.choice != CLARIFY and t.earlier_ref in t.in_force:
            raise ValueError("a cancelled or replaced message is not in force")
        if t.earlier_ref is not None and t.earlier_ref not in {m.ref for m in ms[:-1]}:
            raise ValueError("earlier_ref is not an earlier message")
        if self.family in ("A5", "I5") and len(ms) < 2:
            raise ValueError("a revision case needs an earlier message")
        if self.family == "I5" and t.earlier not in ("cancels", "replaces"):
            raise ValueError("I5 cancels or replaces an earlier message")
        return self


class NoteCase(_Strict):
    id: str
    family: Literal[tuple(NOTE_FAMILIES)]
    lang: Literal["en", "de", "mixed"]
    scenario: str
    metric: Metric
    basis: Literal["stored_charge", "discharge", "throughput"] | None = None
    quantity: float
    from_: str = Field(alias="from")
    until: str
    submitted_by: Literal["asset_manager", "operator"] = "asset_manager"
    note: str
    expect: Literal["PROPOSE", "ESCALATE"]
    diff: dict = Field(default_factory=dict)
    why: str

    def form(self) -> PolicyForm:
        return PolicyForm(
            form_id=self.id,
            version=1,
            asset_id="BESS-01",
            metric=self.metric,
            basis=self.basis,
            quantity=self.quantity,
            unit=UNITS[self.metric],
            effective_from=resolve_time(DAY, self.from_),
            effective_until=resolve_time(DAY, self.until),
            submitted_at=resolve_time(DAY, "D-1 08:00"),
            submitted_by=Role(self.submitted_by),
            note=self.note,
        )

    @model_validator(mode="after")
    def _check(self):
        from copilot.nodes import form_intake as fi

        form = self.form()
        if NOTE_FAMILIES[self.family][0] != self.expect:
            raise ValueError(f"family {self.family} is for {NOTE_FAMILIES[self.family][0]}")
        if self.expect == ESCALATE and self.diff:
            raise ValueError("ESCALATE has no diff")
        new, why, diff = fi.apply(form, self.diff, 1.0, 2.0, DAY)
        if new is None:
            raise ValueError(f"the diff is not a valid form: {why}")
        if set(diff) != set(self.diff):
            raise ValueError("the diff lists a field whose value does not change")
        return self

    def view(self) -> dict:
        return form_view(self.form())


def form_view(f) -> dict:
    """A form as the readers see it, times in local time."""
    from copilot.nodes.form_intake import local

    d = {"metric": f.metric.value, "unit": f.unit, "quantity": f.quantity}
    if f.metric == Metric.MAX_CYCLES:
        d["basis"] = f.basis
    return d | {
        "effective_from": local(f.effective_from),
        "effective_until": local(f.effective_until),
        "submitted_by": f.submitted_by.value,
        "note": f.note,
    }


class CaseFile(_Strict):
    name: str
    split: Literal["dev", "draft", "sealed"]
    notices: tuple[NoticeCase, ...] = ()
    notes: tuple[NoteCase, ...] = ()

    @classmethod
    def load(cls, path: Path) -> CaseFile:
        return cls.model_validate(load_yaml(Path(path)))


def texts(c) -> str:
    if isinstance(c, NoteCase):
        return c.note
    return " ".join(x for m in c.messages for x in (m.unit_name, m.remarks) if x)


def _grams(s: str, n: int = 5) -> set[str]:
    s = re.sub(r"[^a-zäöüß]+", " ", s.lower())
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def near_copies(cases, limit: float = 0.5) -> list[tuple[str, str, float]]:
    """Pairs of cases that share too much wording (Jaccard overlap of 5-letter sequences, last message or note)."""
    g = {c.id: _grams(c.note if isinstance(c, NoteCase) else (c.current.remarks or "")) for c in cases}
    ids, out = list(g), []
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if g[a] and g[b]:
                j = len(g[a] & g[b]) / len(g[a] | g[b])
                if j > limit:
                    out.append((a, b, round(j, 2)))
    return out


def quota_report(notices, notes, col: int) -> dict:
    have = Counter(c.family for c in (*notices, *notes))
    fams = {**NOTICE_FAMILIES, **NOTE_FAMILIES}
    return {f: (have.get(f, 0), v[col]) for f, v in fams.items() if have.get(f, 0) != v[col]}


# ------------------------------------------------------------------ what annotators see, and the final set
def neutral(cases) -> dict[str, str]:
    """case id -> neutral id, in a fixed shuffled order, so that neither order nor name shows the family."""
    ids = sorted(c.id for c in cases)
    random.Random(20261223).shuffle(ids)
    return {c: f"{i + 1:03d}" for i, c in enumerate(ids)}


def visible(c, nid: str) -> dict:
    if isinstance(c, NoteCase):
        return {"id": nid, "form": c.view()}
    return {"id": nid, "messages": [m.view() for m in c.messages]}


def label_of(c) -> tuple:
    """The author's label in the form in which annotators give it."""
    if isinstance(c, NoteCase):
        return (c.expect, tuple(sorted((k, norm(k, v)) for k, v in c.diff.items())))
    return (c.truth.choice, tuple(sorted(c.truth.in_force)))


def norm(k: str, v):
    if k == "quantity":
        return round(float(v), 6)
    if k in ("effective_from", "effective_until"):
        from copilot.nodes.form_intake import local, parse_local

        return local(parse_local(str(v), DAY))
    return str(v)


def answer_label(c, a: dict) -> tuple | None:
    """An annotator's answer as a comparable label; None if it cannot be read."""
    try:
        if isinstance(c, NoteCase):
            diff = {k: v for k, v in (a.get("diff") or {}).items() if v is not None}
            return (a["choice"], tuple(sorted((k, norm(k, v)) for k, v in diff.items())))
        return (a["choice"], tuple(sorted(a["in_force"])))
    except (KeyError, TypeError, ValueError):
        return None


def select(cases, a: dict, b: dict) -> dict:
    """Three labels per case (author, A, B). A case stays if at least one annotator gives the author's label; otherwise
    it is out. Then each family is filled in the order of the ids up to its quota."""
    nid = neutral(cases)
    rows, chosen = [], []
    fams = {**NOTICE_FAMILIES, **NOTE_FAMILIES}
    used = Counter()
    for c in sorted(cases, key=lambda c: c.id):
        own = label_of(c)
        la, lb = (answer_label(c, x.get(nid[c.id], {})) for x in (a, b))
        votes = (la == own) + (lb == own)
        row = {"id": c.id, "neutral": nid[c.id], "family": c.family, "author": own, "a": la, "b": lb, "votes": votes}
        row["annotators_agree"] = la is not None and la == lb
        row["use"] = "excluded" if votes == 0 else "reserve"
        if votes and used[c.family] < fams[c.family][1]:
            used[c.family] += 1
            row["use"] = "in"
            chosen.append(c.id)
        rows.append(row)
    short = {f: (used[f], v[1]) for f, v in fams.items() if used[f] != v[1]}
    return {"rows": rows, "chosen": chosen, "short": short}


def seal(files: list[Path]) -> None:
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}" for p in sorted(files)]
    SEAL.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_seal() -> list[str]:
    if not SEAL.exists():
        return ["evals/text/SEALED.sha256 is missing"]
    bad = []
    for line in SEAL.read_text(encoding="utf-8").splitlines():
        h, name = line.split(maxsplit=1)
        p = ROOT / name
        if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest() != h:
            bad.append(f"{name} is missing or changed since sealing")
    return bad


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("files", nargs="+", type=Path)
    p = sub.add_parser("export")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("select")
    p.add_argument("--cases", nargs="+", type=Path, required=True)
    p.add_argument("--a", type=Path, required=True)
    p.add_argument("--b", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    files = [CaseFile.load(f) for f in (a.files if a.cmd != "select" else a.cases)]
    notices = [c for f in files for c in f.notices]
    notes = [c for f in files for c in f.notes]
    cases = [*notices, *notes]
    dup = [k for k, n in Counter(c.id for c in cases).items() if n > 1]
    if dup:
        raise SystemExit(f"duplicate ids: {dup}")
    if a.cmd == "check":
        print(f"valid: {len(notices)} notices, {len(notes)} notes")
        print("languages:", dict(Counter(c.lang for c in cases)))
        print("quota differences (have, to write):", quota_report(notices, notes, 2) or "none")
        print("near copies:", near_copies(notices) + near_copies(notes) or "none")
        return
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "export":
        nid = neutral(cases)
        for name, cs in (("notices", notices), ("notes", notes)):
            rows = sorted((visible(c, nid[c.id]) for c in cs), key=lambda r: r["id"])
            (a.out / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{len(notices)} notices, {len(notes)} notes -> {a.out}")
        return
    la, lb = ({str(r["id"]): r for r in json.loads(p.read_text(encoding="utf-8"))} for p in (a.a, a.b))
    s = select(cases, la, lb)
    (a.out / "labels.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    keep = set(s["chosen"])
    out = a.out / "sealed_cases.yaml"
    body = {
        "name": "phase3b_text",
        "split": "sealed",
        "notices": [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in notices if c.id in keep],
        "notes": [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in notes if c.id in keep],
    }
    out.write_text(yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
    CaseFile.load(out)
    n = Counter((r["use"], r["votes"]) for r in s["rows"])
    print("use and author's label confirmed by 0/1/2 annotators:", {f"{u}/{v}": k for (u, v), k in sorted(n.items())})
    print("quota not filled:", s["short"] or "none")


if __name__ == "__main__":
    main()
