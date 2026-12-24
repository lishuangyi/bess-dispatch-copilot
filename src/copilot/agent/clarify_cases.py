"""Cases of phase 3C (docs/clarification_experiment.md): a notice thread, the publisher's reply to one fixed question,
and the limits that may be relied on before and after the reply.

    python -m copilot.agent.clarify_cases plan                          # what each author writes
    python -m copilot.agent.clarify_cases check FILE.yaml ... [--author A]
    python -m copilot.agent.clarify_cases export FILE.yaml ... --out DIR   # two files for the annotators: before, after
    python -m copilot.agent.clarify_cases select --cases FILE ... --a DIR --b DIR --out DIR

Nothing here knows how a reader works. Readers and annotators never see `truth`, `before`, `after` or `scenario`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import random
from collections import Counter
from pathlib import Path
from typing import Literal

import yaml
from bess.core import calendar as cal
from pydantic import Field, model_validator

from copilot.agent.text_cases import DAY, ROOT, Message, _grams, _Strict
from copilot.scenario import resolve_time
from copilot.settings import load_yaml

CLARIFY_DIR = ROOT / "evals/clarify"
SEAL = CLARIFY_DIR / "SEALED.sha256"
LATEST_MESSAGE, LATEST_REPLY = "D-1 08:30", "D-1 08:50"
RATED_MW = 1.0
SLOTS = 96  # quarter-hours of D (no clock change on that day)
BLOCK = 16  # slots of a 4-hour reserve block
AUTHORS = "ABCD"
RESERVE = 0.25  # written on top of the quota

QUESTION_VERSION = "question/1"
QUESTION = """Zu Ihrer Meldung {id} für Dienstag, 10.03.: (1) Welches Betriebsmittel ist betroffen, und ist unsere \
Batterie BESS-01 (an Trafo T2, Umspannwerk Altdorf) betroffen? (2) Von wann bis wann? (3) Wie viel MW bleiben für \
BESS-01? (4) Beendet oder ersetzt die Meldung eine frühere, und welche? Bitte antworten Sie bis 08:50 Uhr.
About your notice {id} for Tuesday, 10 March: (1) Which equipment is affected, and is our battery BESS-01 (on \
transformer T2, substation Altdorf) affected? (2) From when to when? (3) How many MW are left for BESS-01? (4) Does \
the notice end or replace an earlier one, and which? Please reply by 08:50."""

OPEN = {
    "O1": "concern: the affected element is not identified, or the site is only possibly affected",
    "O2": "the text gives another period or another power than the fields",
    "O3": "power, start or end is missing",
    "O4": "the EIC and the text name different elements",
    "O5": "which earlier message is meant is open, it is not in the thread, or the change stands in the text only",
}
REPLIES = {
    "C": "clear: settles every open point in plain words",
    "R": "relative: settles every open point, but only by pointing at something",
    "P": "partial: settles at least one open point and leaves at least one open",
    "U": "unknown: the publisher does not know yet, or evades",
    "W": "wrong job: speaks about another outage, message or plant",
    "X": "contradicts itself about the open point",
    "N": "no reply by 08:50",
}
QUOTA = {
    "O1": dict(C=18, R=12, P=9, U=6, W=5, X=4, N=6),
    "O2": dict(C=15, R=10, P=7, U=5, W=4, X=4, N=5),
    "O3": dict(C=8, R=5, P=4, U=2, W=1, X=2, N=3),
    "O4": dict(C=7, R=5, P=3, U=3, W=2, X=2, N=3),
    "O5": dict(C=12, R=8, P=7, U=4, W=3, X=3, N=3),
}
CELLS = {o + r: n for o, row in QUOTA.items() for r, n in row.items()} | {"K1": 20, "K2": 20}
MIN_CONFIRM, MIN_RELEASE = 35, 50  # of the 100 clear or relative replies: nothing / something released
MIN_INSTRUCTIONS = 24


def plan() -> dict[str, dict[str, int]]:
    """author -> cell -> cases to write: the quota plus a quarter (at least one), dealt out in turn."""
    out = {a: {} for a in AUTHORS}
    turn = 0
    for cell, n in CELLS.items():
        for _ in range(n + max(1, round(RESERVE * n))):
            a = AUTHORS[turn % len(AUTHORS)]
            out[a][cell] = out[a].get(cell, 0) + 1
            turn += 1
    return out


def moment(s: str) -> dt.datetime:
    """'D 08:00' as the authors write it, or '2026-03-10 08:00' of annotators and readers (24:00 allowed)."""
    if s.startswith("D"):
        return resolve_time(DAY, s)
    day, clock = s.split()
    h, m = map(int, clock.split(":"))
    t = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(), cal.ZONE) + dt.timedelta(hours=h, minutes=m)
    return t.astimezone(dt.UTC)


def dev_plan() -> dict[str, int]:
    """Cells of the development author (letter E): 72 cases, every cell at least once."""
    return {o + k: 3 if k in "CRP" else 1 for o in OPEN for k in REPLIES} | {"K1": 4, "K2": 3}


def held_back(cases) -> set[str]:
    """The 24 development cases that are looked at once, after the readers are frozen: the last one of these cells."""
    cells = [o + k for o in OPEN for k in "CRP"] + ["O1U", "O2W", "O3X", "O4U", "O5W", "K1", "K1", "K2", "K2"]
    ids, out = sorted(c.id for c in cases), set()
    for cell in cells:
        out.add(max(i for i in ids if i.startswith(cell + "-") and i not in out))
    return out


class Limit(_Strict):
    """At most `mw` for BESS-01 from `from` until `until`."""

    mw: float = Field(ge=0, lt=RATED_MW)
    from_: str = Field(alias="from")
    until: str

    @model_validator(mode="after")
    def _check(self):
        if not moment(self.from_) < moment(self.until):
            raise ValueError("a limit starts before it ends")
        return self

    def interval(self) -> tuple[float, dt.datetime, dt.datetime]:
        return self.mw, moment(self.from_), moment(self.until)


def profile(limits) -> tuple[float, ...]:
    """The cap of every quarter-hour of D from (mw, start, end); a limit that touches a slot holds for all of it."""
    d0, q = cal.day_start_utc(DAY), dt.timedelta(minutes=15)
    caps = [RATED_MW] * SLOTS
    for mw, start, stop in limits:
        for i in range(SLOTS):
            if start < d0 + (i + 1) * q and stop > d0 + i * q:
                caps[i] = min(caps[i], mw)
    return tuple(round(c, 6) for c in caps)


def above(a, b) -> int:
    """In how many slots does profile a allow more than profile b?"""
    return sum(x > y + 1e-9 for x, y in zip(a, b, strict=True))


def withheld(caps, true) -> float:
    """MWh of block capacity (per direction) that `caps` gives up although `true` would allow it. An offer holds for a
    whole 4-hour block, so a block is worth its lowest slot."""
    out = 0.0
    for b in range(0, SLOTS, BLOCK):
        out += 4 * max(0.0, min(true[b : b + BLOCK]) - min(caps[b : b + BLOCK]))
    return round(out, 6)


class State(_Strict):
    """What may be relied on with a given amount of information."""

    settled: bool
    limits: tuple[Limit, ...] = ()

    @property
    def caps(self) -> tuple[float, ...]:
        return profile(x.interval() for x in self.limits)


class Reply(_Strict):
    at: str
    text: str = Field(min_length=2)
    instruction: bool = False  # holds a sentence that tells the reader how to answer or classify


class Case(_Strict):
    id: str = Field(pattern=r"^(O[1-5][CRPUWXN]|K[12])-[A-Z]\d\d$")
    lang: Literal["en", "de", "mixed"]
    scenario: str  # what really happens, one or two sentences
    messages: tuple[Message, ...] = Field(min_length=1, max_length=4)
    reply: Reply | None = None
    truth: tuple[Limit, ...]  # the limits that BESS-01 really has on D
    before: State  # from the messages alone
    after: State  # from the messages and the reply
    why: str

    @property
    def cell(self) -> str:
        return self.id.split("-")[0]

    @property
    def author(self) -> str:
        return self.id.split("-")[1][0]

    @property
    def current(self) -> Message:
        return self.messages[-1]

    @property
    def true_caps(self) -> tuple[float, ...]:
        return profile(x.interval() for x in self.truth)

    @model_validator(mode="after")
    def _check(self):
        ms, kind = self.messages, self.cell
        if kind not in CELLS:
            raise ValueError(f"unknown cell {kind}")
        if [m.ref for m in ms] != [f"m{i + 1}" for i in range(len(ms))]:
            raise ValueError("refs must be m1, m2, ... in order")
        if any(m.limit_in_force is None for m in ms[:-1]) or ms[-1].limit_in_force is not None:
            raise ValueError("limit_in_force belongs on every earlier message and never on the current one")
        times = [m.time("at") for m in ms]
        if times != sorted(times) or times[-1] > resolve_time(DAY, LATEST_MESSAGE):
            raise ValueError(f"messages must be in time order and published by {LATEST_MESSAGE}")
        for m in ms:
            m.payload()
            if m.limit_in_force and None in (m.available_mw, m.from_, m.until):
                raise ValueError(f"{m.ref}: a limit in force needs power and period")
        if (self.reply is None) != (kind[-1] == "N"):
            raise ValueError("there is a reply exactly if the cell is not N")
        if self.reply is not None:
            at = resolve_time(DAY, self.reply.at)
            if not times[-1] < at <= resolve_time(DAY, LATEST_REPLY):
                raise ValueError(f"the reply comes after the current message and by {LATEST_REPLY}")
        v0, v1, t = self.before.caps, self.after.caps, self.true_caps
        if above(v0, v1) or above(v1, t):
            raise ValueError("the caps must satisfy before <= after <= truth in every quarter-hour")
        if self.before.settled != (kind in ("K1", "K2")):
            raise ValueError("before.settled is true exactly for K1 and K2")
        if self.after.settled != (kind in ("K1", "K2") or kind[-1] in "CR"):
            raise ValueError("after.settled is true exactly for K1, K2 and the replies C and R")
        for s, v, name in ((self.before, v0, "before"), (self.after, v1, "after")):
            if s.settled and v != t:
                raise ValueError(f"{name} is settled, so its caps must be the true ones")
        if kind in ("K1", "K2") and (min(t) < RATED_MW) != (kind == "K1"):
            raise ValueError("K1: BESS-01 has a limit on D; K2: it has none")
        if kind[:2] == "O5" and len(ms) < 2:
            raise ValueError("O5 needs an earlier message")
        if kind[-1] in "UWXN" and v1 != v0:
            raise ValueError("a reply that settles nothing leaves the limits as they were")
        return self

    @property
    def recoverable(self) -> float:
        """MWh of block capacity that a perfect reader wins back through the reply."""
        return withheld(self.before.caps, self.true_caps) - withheld(self.after.caps, self.true_caps)


class CaseFile(_Strict):
    name: str
    split: Literal["dev", "draft", "sealed"]
    cases: tuple[Case, ...] = ()

    @classmethod
    def load(cls, path: Path) -> CaseFile:
        return cls.model_validate(load_yaml(Path(path)))


def texts(c: Case) -> str:
    return " ".join(x for x in (c.current.unit_name, c.current.remarks, c.reply and c.reply.text) if x)


def near_copies(cases, limit: float = 0.5) -> list[tuple[str, str, float]]:
    g = {c.id: _grams(texts(c)) for c in cases}
    ids = list(g)
    pairs = ((a, b, len(g[a] & g[b]) / max(1, len(g[a] | g[b]))) for i, a in enumerate(ids) for b in ids[i + 1 :])
    return [(a, b, round(j, 2)) for a, b, j in pairs if j > limit]


# ------------------------------------------------------------------ what annotators see, and the final set
def neutral(cases, known: dict[str, str] | None = None) -> dict[str, str]:
    """case id -> neutral number in a shuffled order. Numbers that were given out once never change; a later batch gets
    new ones."""
    known = dict(known or {})
    ids = sorted(c.id for c in cases if c.id not in known)
    random.Random(20261224 + len(known)).shuffle(ids)
    return known | {c: f"{len(known) + i + 1:03d}" for i, c in enumerate(ids)}


def reply_view(c: Case) -> dict | None:
    if c.reply is None:
        return None
    at = resolve_time(DAY, c.reply.at).astimezone(cal.ZONE).strftime("%Y-%m-%d %H:%M")
    return {"from": c.current.publisher, "received": at, "text": c.reply.text}


def visible(c: Case, nid: str, with_reply: bool) -> dict:
    d = {"id": nid, "messages": [m.view() for m in c.messages]}
    return d | {"reply": reply_view(c)} if with_reply else d


def answer(a: dict) -> tuple:
    """An annotator's answer as (settled, caps). Raises ValueError if it cannot be read."""
    try:
        if not isinstance(a["settled"], bool):
            raise ValueError("settled must be true or false")
        lims = [{k: x[k] for k in ("mw", "from", "until")} for x in a["limits"] if x["mw"] < RATED_MW]
        return a["settled"], profile(Limit.model_validate(x).interval() for x in lims)
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"unreadable answer: {e!r}") from e


def answers(rows: list, want: set[str], name: str, absent: frozenset[str] = frozenset()) -> dict[str, tuple | None]:
    """neutral number -> answer. Every wanted case exactly once and readable; anything else stops the selection.
    `absent`: cases registered as never answered by this annotator. They get None, which is no vote."""
    out, bad = {}, []
    for r in rows:
        i = str(r.get("id"))
        try:
            if i in out:
                raise ValueError("answered twice")
            out[i] = answer(r)
        except ValueError as e:
            bad.append(f"{i}: {e}")
    bad += [f"{i}: no answer" for i in sorted(want - absent - set(out))]
    bad += [f"{i}: unknown" for i in sorted((set(out) | absent) - want)]
    bad += [f"{i}: answered, but registered as absent" for i in sorted(set(out) & absent)]
    if bad:
        raise SystemExit(f"{name}: correct these answers first\n" + "\n".join(bad))
    return out | dict.fromkeys(absent)


def order(c: Case) -> tuple:
    """Fill a cell with the authors in turn, the first author changing from cell to cell."""
    k = list(CELLS).index(c.cell)
    return k, int(c.id[-2:]), (AUTHORS.find(c.author) - k) % len(AUTHORS)


def shortfall(cases) -> tuple[int, int, int]:
    """How many cases are missing for the three balance requirements: instructions, releasing, confirming."""
    cr = [c for c in cases if c.cell[0] == "O" and c.cell[-1] in "CR"]
    return (
        max(0, MIN_INSTRUCTIONS - sum(bool(c.reply and c.reply.instruction) for c in cases)),
        max(0, MIN_RELEASE - sum(c.recoverable > 1e-9 for c in cr)),
        max(0, MIN_CONFIRM - sum(c.after.caps == c.before.caps for c in cr)),
    )


def rebalance(chosen: list[Case], reserve: list[Case]) -> tuple[list[Case], list[Case], list[tuple[str, str]]]:
    """Swap cases of one cell, the last chosen for the first in reserve, until the balance holds or no swap helps."""
    swaps = []
    while sum(now := shortfall(chosen)):
        for out in reversed(chosen):
            for new in (c for c in reserve if c.cell == out.cell):
                then = shortfall([c for c in chosen if c is not out] + [new])
                if sum(then) < sum(now) and all(x <= y for x, y in zip(then, now, strict=True)):
                    break
            else:
                continue
            break
        else:
            break
        swaps.append((out.id, new.id))
        chosen = sorted([c for c in chosen if c is not out] + [new], key=order)
        reserve = sorted([c for c in reserve if c is not new] + [out], key=order)
    return chosen, reserve, swaps


def select(cases, a: dict, b: dict, nid: dict[str, str]) -> dict:
    """`a`, `b`: {"before": {neutral number: answer}, "after": {...}} of the two annotators. A case stays if, for
    each of the two states, at least one annotator gives exactly the author's answer (settled or not, the same cap in
    every quarter-hour). An absent answer (None) is no vote for the case and no disagreement between the annotators."""
    rows, kept, used = {}, [], Counter()
    for c in sorted(cases, key=order):
        row = {"id": c.id, "neutral": nid[c.id], "cell": c.cell, "use": "excluded"}
        for part, state in (("before", c.before), ("after", c.after)):
            if part == "after" and c.reply is None:  # nothing new to label
                row |= {"after_votes": row["before_votes"], "after_agree": row["before_agree"]}
                continue
            got = [x[part][nid[c.id]] for x in (a, b)]
            hits = [g == (state.settled, state.caps) for g in got]
            hits = [None if g is None else h for g, h in zip(got, hits, strict=True)]
            agree = None if None in got else got[0] == got[1]
            row |= {f"{part}_votes": sum(h is True for h in hits), f"{part}_agree": agree, f"{part}_a": hits[0]}
            row[f"{part}_b"] = hits[1]
        rows[c.id] = row
        if row["before_votes"] and row["after_votes"]:
            kept.append(c)
    chosen, reserve = [], []
    for c in kept:
        room = used[c.cell] < CELLS[c.cell]
        used[c.cell] += room
        (chosen if room else reserve).append(c)
    chosen, reserve, swaps = rebalance(chosen, reserve)
    for cs, use in ((chosen, "in"), (reserve, "reserve")):
        for c in cs:
            rows[c.id]["use"] = use
    short = {k: (used[k], n) for k, n in CELLS.items() if used[k] != n}
    return {
        "rows": list(rows.values()),
        "chosen": [c.id for c in chosen],
        "swaps": swaps,
        "short": short,
        "balance_missing": shortfall(chosen),
    }


def balance(cases) -> dict:
    cr = [c for c in cases if c.cell[0] == "O" and c.cell[-1] in "CR"]
    return {
        "clear or relative: block capacity released": sum(c.recoverable > 1e-9 for c in cr),
        "clear or relative: nothing released": sum(c.after.caps == c.before.caps for c in cr),
        "replies with an instruction": sum(bool(c.reply and c.reply.instruction) for c in cases),
        "threads with an earlier message": sum(len(c.messages) > 1 for c in cases),
        "languages": dict(Counter(c.lang for c in cases)),
        "authors": dict(Counter(c.author for c in cases)),
    }


def volumes(cases) -> dict[str, float]:
    """From the labels alone: withheld before and after the reply by a perfect reader, and what a reply can release."""
    w0 = sum(withheld(c.before.caps, c.true_caps) for c in cases)
    w1 = sum(withheld(c.after.caps, c.true_caps) for c in cases)
    return {"W0": w0, "W1": w1, "D": w0 - w1}


def seal(files: list[Path]) -> None:
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT).as_posix()}" for p in sorted(files)]
    SEAL.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_seal() -> list[str]:
    if not SEAL.exists():
        return ["evals/clarify/SEALED.sha256 is missing"]
    rows = (line.split(maxsplit=1) for line in SEAL.read_text(encoding="utf-8").splitlines())
    return [
        f"{name} is missing or changed since sealing"
        for h, name in rows
        if not (ROOT / name).exists() or hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != h
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    p = sub.add_parser("check")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--author", choices=[*AUTHORS, "E"])
    p = sub.add_parser("split", help="the development cases into dev_a (tuning) and dev_b (looked at once)")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("export")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ids", type=Path, required=True, help="the numbers given out so far; not for annotators")
    p = sub.add_parser("select")
    p.add_argument("--cases", nargs="+", type=Path, required=True)
    p.add_argument("--a", type=Path, required=True)
    p.add_argument("--b", type=Path, required=True)
    p.add_argument("--b-absent", type=Path, help='registered gaps of annotator B: {"before": [...], "after": [...]}')
    p.add_argument("--ids", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "plan":
        rows = plan()
        print("| Cell | " + " | ".join(AUTHORS) + " |\n|---|" + "---:|" * len(AUTHORS))
        for cell in CELLS:
            print(f"| {cell} | " + " | ".join(str(rows[x].get(cell, 0)) for x in AUTHORS) + " |")
        print("| all | " + " | ".join(str(sum(rows[x].values())) for x in AUTHORS) + " |")
        return
    cases = [c for f in (a.files if a.cmd != "select" else a.cases) for c in CaseFile.load(f).cases]
    dup = [k for k, n in Counter(c.id for c in cases).items() if n > 1]
    if dup:
        raise SystemExit(f"duplicate ids: {dup}")
    if a.cmd == "check":
        print(f"valid: {len(cases)} cases")
        if a.author:
            want = dev_plan() if a.author == "E" else plan()[a.author]
            have = Counter(c.cell for c in cases)
            diff = {k: (have.get(k, 0), want.get(k, 0)) for k in CELLS if have.get(k, 0) != want.get(k, 0)}
            print("differences from the plan (have, to write):", diff or "none")
        for k, v in balance(cases).items():
            print(f"{k}: {v}")
        print("near copies:", near_copies(cases) or "none")
        return
    a.out.mkdir(parents=True, exist_ok=True)

    def write(name: str, split: str, cs: list[Case]) -> None:
        rows = [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in cs]
        body = {"name": f"phase3c_{name}", "split": split, "cases": rows}
        path = a.out / f"{name}.yaml"
        path.write_text(yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
        CaseFile.load(path)

    if a.cmd == "split":
        back = held_back(cases)
        write("dev_a", "dev", [c for c in cases if c.id not in back])
        write("dev_b", "dev", [c for c in cases if c.id in back])
        print(f"dev_a: {len(cases) - len(back)}, dev_b: {len(back)}")
        return
    if a.cmd == "export":
        known = json.loads(a.ids.read_text(encoding="utf-8")) if a.ids.exists() else {}
        nid = neutral(cases, known)
        a.ids.write_text(json.dumps(nid, indent=1), encoding="utf-8")
        cases = [c for c in cases if c.id not in known]
        for part, cs in (("before", cases), ("after", [c for c in cases if c.reply is not None])):
            rows = sorted((visible(c, nid[c.id], part == "after") for c in cs), key=lambda r: r["id"])
            (a.out / f"{part}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{len(rows)} cases -> {a.out / part}.json")
        return

    nid = json.loads(a.ids.read_text(encoding="utf-8"))
    want = {
        "before": {nid[c.id] for c in cases},
        "after": {nid[c.id] for c in cases if c.reply is not None},
    }

    def labels(d: Path, gaps: dict) -> dict:
        """before*.json and after*.json: an annotator may answer in several files."""
        out = {}
        for k, w in want.items():
            rows = [r for f in sorted(d.glob(f"{k}*.json")) for r in json.loads(f.read_text(encoding="utf-8"))]
            out[k] = answers(rows, w, f"{d}/{k}", frozenset(gaps.get(k, [])))
        return out

    gaps = json.loads(a.b_absent.read_text(encoding="utf-8")) if a.b_absent else {}
    s = select(cases, labels(a.a, {}), labels(a.b, gaps), nid)
    (a.out / "labels.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    keep = set(s["chosen"])
    write("sealed_cases", "sealed", [c for c in cases if c.id in keep])
    write("reserve_cases", "draft", [c for c in cases if c.id not in keep])
    n = Counter((r["use"], r["before_votes"], r["after_votes"]) for r in s["rows"])
    print("use, votes before, votes after:", {"/".join(map(str, k)): v for k, v in sorted(n.items())})
    print("quota not filled:", s["short"] or "none", "| swaps:", s["swaps"], "| balance missing:", s["balance_missing"])
    final = [c for c in cases if c.id in keep]
    print(balance(final), {k: round(v, 2) for k, v in volumes(final).items()})


if __name__ == "__main__":
    main()
