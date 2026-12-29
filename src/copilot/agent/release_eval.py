"""Run and score stage 2 of phase 3D: the floor and the proposals (docs/confirm_release_experiment.md).

    python -m copilot.agent.release_eval record --cases FILE ... --out DIR [--every 8]
    python -m copilot.agent.release_eval report --cases FILE ... --out DIR [--labels labels.json] [--lang en]
    python -m copilot.agent.release_eval prompt

`record` asks Qwen and stores its answers by request hash. `report` needs no model. Floor and proposals come from the
ledger of stage 1: a thread is entered message by message, with its form fields and both readings.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from copilot.agent import clarify_cases as cc
from copilot.agent import clarify_rules as rules
from copilot.agent import release_cases as rc
from copilot.agent.clarify_cases import Case, above, withheld
from copilot.agent.clarify_eval import stratum
from copilot.agent.clarify_loop import POINTS, Doubt, Result, State, after, before, form_version
from copilot.agent.holds import Ledger, Message, Reading, Reply, tightest
from copilot.agent.limit_events import local
from copilot.agent.release_read import AGREE, AGREE_ONE, QwenRelease, agree_rules, unaccounted
from copilot.agent.text_cases import DAY
from copilot.scenario import resolve_time

READERS = ("qwen", "regex")
READ = dt.timedelta(seconds=21)  # as in stage 1; the measured seconds are reported
CARD = local(DAY, "08:52", -1)  # every reply that counts has been read
TICK = dt.timedelta(microseconds=1)
SAMPLES, SEED = 20_000, 20261224
RECOVER, MARGIN, FLOOR_MAX, HEADROOM, CONTROLS_MAX = 0.70, 0.10, 1.5, 0.25, 4
PROMPTS = """# The prompts of phase 3D (`agree/3`)

Written by `python -m copilot.agent.release_eval prompt`. All other prompts are those of phase 3C, unchanged:
[clarification prompts](clarification_prompts.md). A reply contradicts itself only if both questions say so; the
second one is asked only if the first one says so.

## First question (`agree/2`)

```text
{two}
```

## Second question (`agree/1`)

```text
{one}
```"""
OVERLOOKED = (0.0, 0.05, 0.10, 0.20, 0.50)


# ------------------------------------------------------------------ reading
@dataclass(frozen=True)
class Read:
    """One reader on one case. first is None if it did not finish."""

    first: Result | None
    state: State | None
    second: Result | None  # None: no reply, or it could not be read
    agrees: bool | None  # None: no reply, or no usable answer


def read(c: Case, reader: str, qwen: QwenRelease | None) -> Read:
    text = c.reply.text if c.reply else ""
    if reader == "regex":
        facts, vals = rules.first(c.messages)
        doubt = rules.second_look(c.messages, facts)
        said = rules.read_reply(c.messages, text) if c.reply else None
        agrees = agree_rules(c.messages, text) if c.reply else None
    else:
        facts, vals = qwen.messages(c.messages)
        doubt = None if facts is None else qwen.second_look(c.messages, facts) or Doubt(frozenset(POINTS))
        said = qwen.reply(c.messages, text) if c.reply else None
        agrees = qwen.agree(text) if c.reply else None
    if facts is None:
        return Read(None, None, None, agrees)
    first, st = before(c.messages, facts, vals, doubt)
    second = after(c.messages, first, st, said, vals, text) if said is not None else None
    return Read(first, st, second, agrees)


# ------------------------------------------------------------------ from readings to the ledger
def _form(m) -> tuple | None:
    v = form_version(m)
    return None if None in (v.mw, v.start, v.stop) else (v.mw, v.start, v.stop)


def standing(c: Case) -> list:
    return [m for m in c.messages[:-1] if m.limit_in_force]


def split(c: Case, r: Result) -> tuple[tuple, dict[str, tuple]]:
    """The limits of a result: those of the current message, and what is left of each earlier limit in force."""
    old = {m.ref: _form(m) for m in standing(c)}
    left = {ref: (f,) if f in r.limits else () for ref, f in old.items()}
    return tuple(x for x in r.limits if x not in old.values()), left


def ours(c: Case, x: Read) -> bool:
    return not (x.first.settled and (x.state.concern == "no" or c.current.status == "dismissed"))


class Desk:
    """The ledger of one case, with `proposer` as the reader whose limits become a proposal."""

    def __init__(self, c: Case, got: dict[str, Read], proposer: str, rule2: bool = True):
        self.c, self.led, self.got = c, Ledger(DAY), got
        self.refs: dict[str, str] = {}  # m1 -> name in the ledger
        for m in standing(c):
            self.refs[m.ref] = self._enter(m, *(Reading(limits=(_form(m),)),) * 2)
        other = next(r for r in READERS if r != proposer)
        self.values = []
        cur = c.current
        if None not in (got["qwen"].first, got["regex"].first):
            held = [x for r in READERS for x in got[r].first.limits] + [_form(m) for m in standing(c)]
            self.values = unaccounted(cur, held)
            pair = [self._reading(got[r]) for r in (proposer, other)]
            self.refs["cur"] = self._enter(cur, *pair, unaccounted=rule2 and bool(self.values), wait=READ)
        else:
            self.refs["cur"] = self._enter(cur, Reading(), Reading(), wait=None)
        if c.reply:
            self.led.add(self._reply(got[proposer], [got[r].second for r in READERS]))

    def _enter(self, m, first: Reading, second: Reading, unaccounted: bool = False, wait=dt.timedelta(0)) -> str:
        v, at = form_version(m), m.time("at")
        done = None if wait is None else at + wait
        text = f"{m.ref} {m.unit_name}: {m.remarks}"
        x = Message(
            m.message_id, m.version, at, v.mw, v.start, v.stop, text, unaccounted, first, done, second, done and at
        )
        self.led.add(x)
        return x.ref

    def _reading(self, x: Read) -> Reading:
        own, left = split(self.c, x.first)
        st, ends = x.state, ()
        if x.first.settled and st.amends and st.kind == "cancels":
            ends = tuple(self.refs[r] for r in st.targets if r in self.refs)
        gone = tuple((self.refs[r], lims) for r, lims in left.items())
        return Reading(ours(self.c, x), own, ends, gone, st.amends and st.kind in ("cancels", "replaces"))

    def _reply(self, x: Read, seconds: list[Result | None]) -> Reply:
        at = resolve_time(DAY, self.c.reply.at)
        status, limits = "usable", ()
        if x.second is None or x.agrees is None:
            status = "unreadable"
        elif not x.agrees:
            status = "contradicts"
        else:
            own, left = split(self.c, x.second)
            limits = ((self.refs["cur"], own), *((self.refs[r], lims) for r, lims in left.items()))
        # an earlier limit that stays has its own hold; here it would be held a second time, unseen
        tighter = tuple(lim for r in seconds if r is not None for lim in split(self.c, r)[0])
        return Reply(self.refs["cur"], at, at + READ, status, limits, tighter, self.c.reply.text)

    def floor(self, t: dt.datetime) -> tuple[float, ...]:
        return self.led.floor(t)

    def proposal(self) -> tuple[float, ...] | None:
        """The limits if the card were confirmed, or None."""
        got = self.led.proposals(CARD)
        if len(got) > 1:
            raise AssertionError(f"{self.c.id}: more than one card for one thread")
        return got[0].after if got else None


# ------------------------------------------------------------------ one case
def gain(floor, new) -> float:
    """MWh of block capacity that `new` gives back compared with `floor`."""
    return withheld(floor, new)


def told(c: Case) -> tuple[float, ...]:
    return c.after.caps if c.reply else c.before.caps


def ended_right(c: Case, got: dict[str, Read]) -> bool:
    """Both readers recorded, from the messages alone, exactly the earlier limits that have ended."""
    old = {_form(m) for m in standing(c)}
    kept = {x.interval() for x in c.before.limits}
    gone = {f for f in old if f not in kept}
    if not c.before.settled or not gone:
        return False
    for r in READERS:
        f = got[r].first
        if f is None or not f.settled or {x for x in old if x not in f.limits} != gone:
            return False
    return True


def one(c: Case, got: dict[str, Read]) -> dict:
    desks = {r: Desk(c, got, r) for r in READERS}
    d = desks["qwen"]
    f = d.floor(CARD)
    if desks["regex"].floor(CARD) != f:
        raise AssertionError(f"{c.id}: the floor depends on the proposer")
    t0 = resolve_time(DAY, c.reply.at) - TICK if c.reply else CARD
    f0, v1, true = d.floor(t0), told(c), c.true_caps
    s = d.led.state(CARD)
    others = [h for ref, h in s.holds.items() if ref == d.refs["cur"]]
    clean = bool(standing(c)) and not s.unread and all(h.profile == d.led.free for h in others)
    row = {
        "unsafe_before": above(f0, c.before.caps),
        "unsafe": above(f, v1),
        "floor": f,
        "wf": withheld(f, true),
        "w0": withheld(c.before.caps, true),
        "w1": withheld(v1, true),
        "held": min(f) < cc.RATED_MW,
        "unread": bool(s.unread),
        "rule2": [f"{v.kind}: {v.words.strip()}" for v in d.values] if ours_any(c, got) else [],
        "rule3": c.current.available_mw is None and c.current.from_ is None and c.current.until is None,
        "ended_right": ended_right(c, got),
        "recognised_end": rc.ended(c) and c.before.settled and ended_right(c, got) and clean,
    }
    plain = Desk(c, got, "qwen", rule2=False)
    for r, desk in desks.items():
        p = desk.proposal()
        x = got[r]
        out = {"agrees": x.agrees, "read": x.second is not None, "proposed": p is not None}
        out |= {"wrong": 0, "mwh": 0.0, "net": 0.0, "parts": [0.0, 0.0, 0.0]}
        if p is not None:
            wrong = sum(a > b + 1e-9 and a > t + 1e-9 for a, b, t in zip(p, f, v1, strict=True))
            mwh = gain(f, p)
            out |= {"wrong": wrong, "mwh": mwh, "net": -mwh if wrong else mwh, "caps": p}
            if not wrong:
                out["parts"] = _parts(c, got, plain, f, p)
        row[r] = out
    a, b = (row[r].get("caps") for r in READERS)
    row["warning"] = a is not None and a != b
    return row


def ours_any(c: Case, got: dict[str, Read]) -> bool:
    return any(got[r].first is None or ours(c, got[r]) for r in READERS)


def _parts(c: Case, got: dict[str, Read], plain: Desk, f, p) -> list[float]:
    """The MWh of a right proposal in three parts: ends that waited for a confirmation, extra tightness of the coarse
    rules, and what only the reply made known. The floor is loosened by one of them after the other."""
    gone = set()
    if ended_right(c, got):
        gone = {plain.refs[m.ref] for m in standing(c) if _form(m) not in {x.interval() for x in c.before.limits}}
    full, bare = Desk(c, got, "qwen").led.state(CARD), plain.led.state(CARD)
    cur = plain.refs["cur"]
    free = plain.led.free
    fa = tightest(free, *(h.profile for r, h in full.holds.items() if r not in gone))
    read_only = tightest(plain.led.caps(tuple(x for r in READERS for x in split(c, got[r].first)[0])), free)
    rest = [h.profile for r, h in bare.holds.items() if r not in gone and r != cur]
    fb = tightest(free, read_only, *rest)
    fa, fb = tightest(fa, p), tightest(fb, p)
    fa = tuple(max(x, y) for x, y in zip(fa, f, strict=True))
    fb = tuple(max(x, y) for x, y in zip(fb, fa, strict=True))
    return [gain(f, fa), gain(fa, fb), gain(fb, p)]


# ------------------------------------------------------------------ all cases
def bootstrap(cases: list[Case], res: dict, key) -> dict:
    """The sum of key(row) with its 5th and 95th percentile; whole cases are drawn within nine strata."""
    groups = defaultdict(list)
    for c in sorted(cases, key=lambda c: c.id):
        groups[stratum(c)].append(key(res[c.id]))
    rng = random.Random(SEED)
    sums = sorted(sum(sum(rng.choices(g, k=len(g))) for _, g in sorted(groups.items())) for _ in range(SAMPLES))
    total = sum(x for g in groups.values() for x in g)
    return {"value": total, "lower95": sums[int(0.05 * SAMPLES)], "upper95": sums[int(0.95 * SAMPLES)]}


def summary(cases: list[Case], res: dict, r: str) -> dict:
    rows = [res[c.id] for c in cases]
    d_f = sum(x["wf"] - x["w1"] for x in rows)
    ps = [x for x in rows if x[r]["proposed"]]
    right = sum(x[r]["mwh"] for x in ps if not x[r]["wrong"])
    out = {
        "proposals": len(ps),
        "wrong": sum(x[r]["wrong"] > 0 for x in ps),
        "right_mwh": right,
        "wrong_mwh": sum(x[r]["mwh"] for x in ps if x[r]["wrong"]),
        "share_of_D_F": right / d_f if d_f else None,
        "parts": [round(sum(x[r]["parts"][i] for x in ps), 2) for i in range(3)],
        "reply_not_read": sum(c.reply is not None and not res[c.id][r]["read"] for c in cases),
        "contradiction_found": sum(res[c.id][r]["agrees"] is False for c in cases),
        "contradiction_found_in_X": sum(res[c.id][r]["agrees"] is False for c in cases if c.cell[-1] == "X"),
    }
    rest = [x for x in rows if not x["ended_right"]]
    num, den = sum(x[r]["mwh"] for x in rest if not x[r]["wrong"]), sum(x["wf"] - x["w1"] for x in rest)
    return out | {"without_recognised_ends": [round(num, 2), round(den, 2), num / den if den else None]}


def tables(cases: list[Case], res: dict) -> dict:
    keys = {
        "open_point": lambda c: c.cell[:2],
        "reply": stratum,
        "author": lambda c: c.author,
        "language": lambda c: c.lang,
        "warning": lambda c: "with" if res[c.id]["warning"] else "without",
    }
    out: dict = {}
    for name, key in keys.items():
        groups = defaultdict(list)
        for c in cases:
            groups[key(c)].append(res[c.id])
        out[name] = {
            k: {
                "n": len(xs),
                "unsafe_floor": sum(x["unsafe"] > 0 or x["unsafe_before"] > 0 for x in xs),
                "W_F": round(sum(x["wf"] for x in xs), 1),
                "D_F": round(sum(x["wf"] - x["w1"] for x in xs), 1),
                **{r: [sum(x[r]["proposed"] for x in xs), sum(x[r]["wrong"] > 0 for x in xs),
                       round(sum(x[r]["mwh"] for x in xs if not x[r]["wrong"]), 1)] for r in READERS},
            }
            for k, xs in sorted(groups.items())
        }  # fmt: skip
    return out


def report(cases: list[Case], res: dict, log: list) -> dict:
    rows, n = [res[c.id] for c in cases], len(cases)
    w0, w1, wf = (sum(x[k] for x in rows) for k in ("w0", "w1", "wf"))
    d_f = wf - w1
    unsafe = sorted(c.id for c in cases if res[c.id]["unsafe"] or res[c.id]["unsafe_before"])
    k2 = [c for c in cases if c.cell == "K2"]
    held = [c for c in k2 if res[c.id]["held"]]
    ends = [c for c in held if res[c.id]["recognised_end"]]
    who = {r: summary(cases, res, r) for r in READERS}
    lead = bootstrap(cases, res, lambda x: x["qwen"]["net"] - x["regex"]["net"])
    safe, lean = not unsafe, wf <= FLOOR_MAX * w0 and len(held) - len(ends) <= CONTROLS_MAX
    big = lead["value"] >= MARGIN * d_f and lead["lower95"] > 0
    wrong = who["qwen"]["wrong"]
    lat = defaultdict(float)
    for x in log:
        lat[x["case"]] += x.get("latency_s") or 0.0
    secs = sorted(lat.values())
    return {
        "n": n,
        "W0": w0,
        "W1": w1,
        "W_F": wf,
        "D_F": d_f,
        "W_F/W0": wf / w0 if w0 else None,
        "unsafe_floors": unsafe,
        "cases_held": sum(x["held"] for x in rows),
        "rule2": sum(bool(x["rule2"]) for x in rows),
        "rule3": sum(x["rule3"] for x in rows),
        "unread": sum(x["unread"] for x in rows),
        "controls_held": {"all": len(held), "recognised_ends": len(ends), "of_ends": sum(map(rc.ended, k2)),
                          "other": len(held) - len(ends), "of": len(k2)},
        **who,
        "lead": lead,
        "gates": {
            "Q1": safe and lean, "Q1_safe": safe, "Q1_not_absurd": lean,
            "Q2": bool(d_f) and who["qwen"]["right_mwh"] >= RECOVER * d_f,
            "Q3": big,
            "Q3_outcome": "shown" if big else "excluded" if lead["upper95"] < MARGIN * d_f else "undecided",
        },
        "trial_conditions": {"wrong_5_to_40": 5 <= wrong <= 40, "D_F>=W_F/4": d_f >= HEADROOM * wf,
                             "W0-W1>=W0/4": w0 - w1 >= HEADROOM * w0},
        "if_overlooked": {str(p): round(p * wrong / n, 4) for p in OVERLOOKED},
        "cards_per_100": {"with_proposal": 100 * who["qwen"]["proposals"] / n,
                          "held": 100 * sum(x["held"] for x in rows) / n},
        "warnings": {k: [sum(x["qwen"]["proposed"] for x in xs), sum(x["qwen"]["wrong"] > 0 for x in xs)]
                     for k, xs in (("with", [x for x in rows if x["warning"]]),
                                   ("without", [x for x in rows if not x["warning"]]))},
        "tables": tables(cases, res),
        "calls": {"n": len(log), "failed": sum(not x["ok"] for x in log),
                  "seconds_per_case": {"median": secs[len(secs) // 2], "p90": secs[int(0.9 * len(secs))],
                                       "max": secs[-1]} if secs else None},
    }  # fmt: skip


def run(cases: list[Case], recording: Path) -> tuple[dict, list]:
    qwen, res, log = QwenRelease(recording), {}, []
    for c in cases:
        qwen.log.clear()
        res[c.id] = one(c, {r: read(c, r, qwen) for r in READERS})
        log += [x | {"case": c.id} for x in qwen.log]
    return res, log


def show(rep: dict) -> None:
    for k, v in rep.items():
        if k not in ("tables", "unsafe_floors"):
            print(
                f"{k}: {json.dumps(v, default=lambda x: round(x, 3))}" if not isinstance(v, float) else f"{k}: {v:.3f}"
            )
    print("unsafe floors:", len(rep["unsafe_floors"]))
    for name, t in rep["tables"].items():
        print(f"-- {name} (qwen, regex: proposals, wrong, right MWh)")
        for k, x in t.items():
            print("  ", k, json.dumps(x))


def load(paths: list[Path]) -> list[Case]:
    """Sealed files only with an unbroken seal."""
    for p in paths:
        for folder, seal in ((cc.CLARIFY_DIR, cc.SEAL), (rc.RELEASE_DIR, rc.SEAL)):
            if p.resolve().parent == folder and (bad := rc.check_seal(seal)):
                raise SystemExit("; ".join(bad))
    return rc.load(paths)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("record", "report"):
        p = sub.add_parser(name)
        p.add_argument("--cases", nargs="+", type=Path, required=True)
        p.add_argument("--out", type=Path, required=True)
        if name == "record":
            p.add_argument("--every", type=int, default=1, help="only every n-th case (a repeat run)")
        else:
            p.add_argument("--labels", type=Path, help="also report the cases on which all three labels agree")
            p.add_argument("--lang", help="only cases in this language")
            p.add_argument("--verbose", action="store_true", help="development only: names cases")
    sub.add_parser("prompt")
    a = ap.parse_args()
    if a.cmd == "prompt":
        print(PROMPTS.format(two=AGREE, one=AGREE_ONE))
        return
    cases = load(a.cases)
    a.out.mkdir(parents=True, exist_ok=True)
    rec = a.out / "qwen_recording.jsonl"
    if a.cmd == "record":
        q = QwenRelease(rec, "record")
        t0 = dt.datetime.now(dt.UTC)
        for c in cases[:: a.every]:
            read(c, "qwen", q)
        bad = sum(not r["ok"] for r in q.log)
        print(
            f"{len(q.log)} calls, {bad} without a usable answer, {(dt.datetime.now(dt.UTC) - t0).total_seconds():.0f} s"
        )
        return
    cases = [c for c in cases if a.lang in (None, c.lang)]
    res, log = run(cases, rec)
    rep = report(cases, res, log)
    if a.labels:
        sure = {
            x["id"]
            for x in json.loads(a.labels.read_text("utf-8"))["rows"]
            if x["before_votes"] == x["after_votes"] == 2
        }
        part = [c for c in cases if c.id in sure]
        rep["unanimous"] = {
            k: v for k, v in report(part, res, []).items() if k in ("n", "W_F/W0", "D_F", "gates", "lead")
        }
    name = f"report{'_' + a.lang if a.lang else ''}"
    (a.out / f"{name}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), "utf-8")
    (a.out / f"{name}_cases.json").write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    show(rep)
    if a.verbose:
        for c in cases:
            x = res[c.id]
            q = x["qwen"]
            marks = [k for k, v in (("UNSAFE", x["unsafe"] or x["unsafe_before"]), ("wrong", q["wrong"]),
                                    ("rule2", x["rule2"]), ("AGREE-", q["agrees"] is False)) if v]  # fmt: skip
            if marks:
                print(c.id, c.lang, *marks, x["rule2"], f"wf {x['wf']:.1f} w0 {x['w0']:.1f}")


if __name__ == "__main__":
    main()
