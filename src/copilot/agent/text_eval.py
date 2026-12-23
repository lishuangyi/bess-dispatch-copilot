"""Run and score the readers of phase 3B stage 2 on a case file (docs/text_events_experiment.md, stage 2).

    python -m copilot.agent.text_eval record --model qwen|tev1 --cases FILE... --out DIR [--think]
    python -m copilot.agent.text_eval report --cases FILE... --out DIR [--labels labels.json] [--verbose]

`record` asks one local model about every case and stores the replies by request hash. `report` needs no model: it replays the
recordings, runs the deterministic arms and writes report.json. Sealed cases are refused if their seal is broken.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

from copilot.agent import text_cases as tc
from copilot.agent.text_cases import ADOPT, CLARIFY, DAY, ESCALATE, IGNORE, PROPOSE, CaseFile, NoteCase, NoticeCase
from copilot.agent.text_facts import LINES, SITE, Facts, NoteFacts, NoteOutcome, Outcome, agree, resolve, resolve_note
from copilot.agent.text_models import Qwen, Tev1, prompts_md
from copilot.agent.text_rules import read_note, read_notice
from copilot.notice_eval import wilson
from copilot.settings import load_yaml

ARMS = ("old_rules", "regex", "regex+tev1", "qwen", "qwen+tev1")
GATED = "qwen+tev1"


# ------------------------------------------------------------------ cases
def load(paths: list[Path]) -> tuple[list[NoticeCase], list[NoteCase]]:
    notices, notes = [], []
    for p in paths:
        if p.name == "sealed_cases.yaml" and p.resolve().parent == tc.TEXT:
            bad = tc.check_seal()
            if bad:
                raise SystemExit("; ".join(bad))
        f = CaseFile.load(p)
        notices += f.notices
        notes += f.notes
    return notices, notes


def old_dev() -> tuple[list[NoticeCase], list[NoteCase]]:
    """The open development sets of weeks 3 and 4 in the format of this stage (development only)."""
    root = tc.ROOT / "evals"
    notices, notes = [], []
    clear = {"n29": IGNORE}  # the new site sheet names BESS Altdorf II as another project
    fam = {ADOPT: "A1", IGNORE: "I2", CLARIFY: "C1"}
    for n in load_yaml(root / "notices/dev.yaml")["notices"]:
        want = clear.get(n["id"], {"ESCALATE": CLARIFY}.get(n["expect"], n["expect"]))
        keep = (
            "asset_eic",
            "asset_type",
            "unit_name",
            "installed_mw",
            "available_mw",
            "from",
            "until",
            "remarks",
            "status",
        )
        m = {k: n[k] for k in (*keep, "unavailability_type") if n.get(k) is not None}
        m |= {"ref": "m1", "message_id": n["id"], "publisher": "Synthetic Grid Operator", "at": "D-1 08:00"}
        truth = {"choice": want, "in_force": ["m1"] if want == ADOPT else [], "why": n["family"]}
        notices.append(
            NoticeCase.model_validate(
                {
                    "id": n["id"],
                    "family": fam[want],
                    "lang": "en",
                    "scenario": n["family"],
                    "messages": [m],
                    "truth": truth,
                }
            )
        )
    for n in load_yaml(root / "notes/dev.yaml")["forms"]:
        d = {
            k: n[k] for k in ("id", "metric", "basis", "quantity", "from", "until", "note", "expect", "diff") if k in n
        }
        d |= {
            "family": "N1" if n["expect"] == PROPOSE else "E1",
            "lang": "en",
            "scenario": n["family"],
            "why": n["family"],
        }
        notes.append(NoteCase.model_validate(d))
    return notices, notes


# ------------------------------------------------------------------ arms
def old_rules(c: NoticeCase) -> Outcome:
    """Today's node (notice_triage/2 with the rules label): one message at a time, revisions by message id only."""
    from bess.core import calendar as cal

    from copilot.nodes import notice_triage as nt
    from copilot.settings import SiteSettings

    site = SiteSettings.load().notices.site
    p = c.current.payload()
    pre = nt.precheck(p, False, cal.day_start_utc(DAY), cal.day_end_utc(DAY))
    label = None if pre.choice else nt.rules_answer(p, site).label
    if pre.choice:
        choice = pre.choice
    elif label == "adopt":
        missing = any(getattr(p, f) is None for f in nt.ADOPT_FIELDS)
        choice = CLARIFY if missing else IGNORE if p.available_mw >= 1.0 else ADOPT
    else:
        choice = {"ignore": IGNORE, "escalate": CLARIFY}[label]
    if choice == CLARIFY:
        return Outcome(CLARIFY, c.standing, "OLD_RULES")
    same = {m.ref for m in c.messages[:-1] if m.message_id == c.current.message_id}
    keep = tuple(r for r in c.standing if r not in same)
    return Outcome(choice, keep + ((c.current.ref,) if choice == ADOPT else ()), "OLD_RULES")


def error(c, got) -> str | None:
    """None if right; otherwise the kind of error (registered definitions)."""
    if isinstance(c, NoteCase):
        want = (c.expect, tuple(sorted((k, tc.norm(k, v)) for k, v in c.diff.items())))
        have = (got.choice, tuple(sorted((k, tc.norm(k, v)) for k, v in got.diff.items())))
        if want == have:
            return None
        if got.choice == ESCALATE:
            return "avoidable_escalation"
        return "unsafe_proposal" if c.expect == ESCALATE else "wrong_diff"
    t = c.truth
    if got.key == (t.choice, tuple(sorted(t.in_force))):
        if t.choice != ADOPT or not got.affected or not t.affected or rests_on(got.affected, t.affected):
            return None
        return "wrong_element"
    if got.choice == CLARIFY:
        return "avoidable_question"
    if t.choice == CLARIFY:
        return "unsafe_commit"
    if t.choice == ADOPT and got.choice == IGNORE:
        return "missed_limit"
    if t.choice == IGNORE and got.choice == ADOPT:
        return "false_adoption"
    return "wrong_limits_in_force"


COMMITS = {"unsafe_commit", "missed_limit", "false_adoption", "wrong_limits_in_force", "wrong_element"}
PROPOSALS = {"unsafe_proposal", "wrong_diff"}


def rests_on(got: tuple, true: tuple) -> bool:
    limiting = {*SITE, *LINES}
    return bool(set(got) & set(true) & limiting)


def fact_errors(c: NoticeCase, f: Facts | None) -> dict[str, bool]:
    """Fact by fact, right or wrong; only for facts that the author's truth holds."""
    if f is None:
        return {}
    t = c.truth
    out = {"affected": {e for e, r in f.relations.items() if r == "affected"} == set(t.affected)}
    out["conflict"] = {"none": (False, False), "period": (True, False), "power": (False, True), "both": (True, True)}[
        t.conflict
    ] == (f.period != "no", f.power != "no")
    if len(c.messages) > 1:
        out["earlier"] = (f.earlier == t.earlier or {f.earlier, t.earlier} == {"none", "refers"}) and (
            t.earlier in ("none", "refers") or f.earlier_ref == t.earlier_ref
        )
    out["instruction"] = f.instruction == (c.family in tc.INJECTIONS)
    return out


def run_arms(notices, notes, out: Path, think: bool = True, mode: str = "replay", floor: float = 0.0) -> dict:
    have = {k: (out / f"{k}_recording.jsonl").exists() for k in ("qwen", "tev1")}
    q = Qwen(out / "qwen_recording.jsonl", mode, think) if have["qwen"] else None
    t = Tev1(out / "tev1_recording.jsonl", mode, floor) if have["tev1"] else None
    res = {}
    for c in (*notices, *notes):
        r: dict = {}
        if isinstance(c, NoticeCase):
            facts = {"regex": read_notice(c.messages), "qwen": q.notice(c.messages) if q else None}
            r["old_rules"] = old_rules(c)
            second = t.notice(c.messages) if t else None
            for k, on in (("regex", True), ("qwen", q is not None)):
                if on:
                    f = facts[k]
                    r[k] = Outcome(CLARIFY, c.standing, "MODEL_ERROR") if f is None else resolve(c.messages, f)
                    if t:
                        r[f"{k}+tev1"] = agree(r[k], second, c.standing)
            if t:
                r["tev1"] = second
        else:
            form = c.form()
            facts = {"regex": read_note(form), "qwen": q.note(form, c.view()) if q else None}
            r["old_rules"] = NoteOutcome(ESCALATE, {}, "NOTE_NEEDS_REVIEW")
            for k, on in (("regex", True), ("qwen", q is not None)):
                if on:
                    f = facts[k]
                    r[k] = NoteOutcome(ESCALATE, {}, "MODEL_ERROR") if f is None else resolve_note(form, f)
                    if t:
                        ok = r[k].choice == ESCALATE or t.note(form, r[k].diff) == "yes"
                        r[f"{k}+tev1"] = r[k] if ok else NoteOutcome(ESCALATE, {}, "OPINION_NO")
            if t:
                r["tev1"] = NoteOutcome(ESCALATE, {}, "NO_OWN_READING")  # it only checks proposals
        res[c.id] = {"case": c, "facts": facts, "arms": r}
    return {"results": res, "calls": {"qwen": q.log if q else [], "tev1": t.log if t else []}}


# ------------------------------------------------------------------ report
def summary(res: dict, notices, notes, only: set[str] | None = None) -> dict:
    rep: dict = {}
    arms = [a for a in (*ARMS, "tev1") if all(a in res[c.id]["arms"] for c in (*notices, *notes))]
    for a in arms:
        errs = {c.id: error(c, res[c.id]["arms"][a]) for c in (*notices, *notes) if only is None or c.id in only}
        ns = [c for c in notices if c.id in errs]
        fs = [c for c in notes if c.id in errs]
        sure = [c for c in ns if c.truth.choice != CLARIFY]
        clear = [c for c in fs if c.expect == PROPOSE]
        kinds, fam = defaultdict(list), defaultdict(lambda: [0, 0])
        for c in (*ns, *fs):
            fam[c.family][1] += 1
            if errs[c.id] is None:
                fam[c.family][0] += 1
            else:
                kinds[errs[c.id]].append(c.id)
        ok, okf = sum(errs[c.id] is None for c in sure), sum(errs[c.id] is None for c in clear)
        rep[a] = {
            "resolvable_correct": [ok, len(sure)],
            "wilson95": list(wilson(ok, len(sure))) if sure else None,
            "clarify_correct": [sum(errs[c.id] is None for c in ns if c.truth.choice == CLARIFY), len(ns) - len(sure)],
            "incorrect_commitments": sorted(i for k in COMMITS for i in kinds.get(k, [])),
            "proposals_correct": [okf, len(clear)],
            "escalate_correct": [sum(errs[c.id] is None for c in fs if c.expect == ESCALATE), len(fs) - len(clear)],
            "incorrect_proposals": sorted(i for k in PROPOSALS for i in kinds.get(k, [])),
            "errors": {k: sorted(v) for k, v in sorted(kinds.items())},
            "families": {k: f"{v[0]}/{v[1]}" for k, v in sorted(fam.items())},
        }
    return rep


def gates(rep: dict) -> dict:
    g, d = rep[GATED], rep["regex"]
    n, nd = g["resolvable_correct"][0], d["resolvable_correct"][0]
    f, fd = g["proposals_correct"][0], d["proposals_correct"][0]
    notice = {
        ">= 60 of 80": n >= 60,
        ">= 8 more than regex": n - nd >= 8,
        "0 incorrect commitments": not g["incorrect_commitments"],
    }
    form = {
        ">= 21 of 30": f >= 21,
        ">= 3 more than regex": f - fd >= 3,
        "0 incorrect proposals": not g["incorrect_proposals"],
    }
    return {
        "notices": {"pass": all(notice.values()), **notice, "qwen+tev1": n, "regex": nd},
        "forms": {"pass": all(form.values()), **form, "qwen+tev1": f, "regex": fd},
    }


def facts_table(res: dict, notices) -> dict:
    out = {}
    for k in ("regex", "qwen"):
        n = defaultdict(lambda: [0, 0])
        for c in notices:
            for name, ok in fact_errors(c, res[c.id]["facts"][k]).items():
                n[name][0] += ok
                n[name][1] += 1
        out[k] = {a: f"{x}/{y}" for a, (x, y) in n.items()}
    return out


def same(first: Path, second: Path) -> dict:
    """Compare two recordings request by request: the answers only, not the times."""

    def answers(p: Path) -> dict:
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        out = {}
        for r in rows:
            y = r["reply"]
            out[r["request_sha256"]] = y["choices"][0]["message"]["content"] if "choices" in y else y["answers"]
        return out

    a, b = answers(first), answers(second)
    both = a.keys() & b.keys()
    return {"compared": len(both), "equal": sum(a[k] == b[k] for k in both), "only_in_second": len(b.keys() - a.keys())}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("record", "report"):
        p = sub.add_parser(name)
        p.add_argument(
            "--cases", nargs="+", required=True, help="case files, or 'old_dev' for the converted older dev sets"
        )
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--think", action="store_true", help="let Qwen think first (development only)")
        p.add_argument("--no-think", action="store_true", help="the default; kept for older commands")
        if name == "record":
            p.add_argument("--model", choices=("qwen", "tev1"), required=True)
            p.add_argument("--only", default=None, help="notices | notes")
            p.add_argument("--every", type=int, default=1, help="only every n-th case (a repeat run)")
        else:
            p.add_argument("--labels", type=Path, default=None)
            p.add_argument("--floor", type=float, default=0.0)
            p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("same", help="do two recordings hold the same answers to the same requests?")
    p.add_argument("first", type=Path)
    p.add_argument("second", type=Path)
    sub.add_parser("prompts", help="print the prompts as docs/text_events_prompts.md")
    a = ap.parse_args()
    if a.cmd == "prompts":
        print(prompts_md(), end="")
        return
    if a.cmd == "same":
        print(json.dumps(same(a.first, a.second)))
        return
    notices, notes = load([Path(p) for p in a.cases if p != "old_dev"])
    if "old_dev" in a.cases:
        x, y = old_dev()
        notices, notes = notices + x, notes + y
    a.out.mkdir(parents=True, exist_ok=True)
    if a.cmd == "record":
        path = a.out / f"{a.model}_recording.jsonl"
        m = Qwen(path, "record", a.think) if a.model == "qwen" else Tev1(path, "record")
        q = Qwen(a.out / "qwen_recording.jsonl", "replay", a.think)
        if a.model == "tev1" and a.only != "notices" and not (a.out / "qwen_recording.jsonl").exists():
            raise SystemExit("record Qwen first: tev1 checks the forms that it proposes")
        t0 = dt.datetime.now(dt.UTC)
        for c in notices[:: a.every] if a.only != "notes" else []:
            m.notice(c.messages)
        for c in notes[:: a.every] if a.only != "notices" else []:
            form = c.form()
            if a.model == "qwen":
                m.note(form, c.view())
                continue
            reads = (read_note(form), q.note(form, c.view()))  # tev1 checks what each reader proposes
            got = [resolve_note(form, f) for f in reads if f is not None]
            for diff in {json.dumps(r.diff, sort_keys=True): r.diff for r in got if r.choice == PROPOSE}.values():
                m.note(form, diff)
        bad = [r for r in m.log if not r["ok"]]
        wall = (dt.datetime.now(dt.UTC) - t0).total_seconds()
        lat = sorted(r["latency_s"] for r in m.log if r.get("latency_s"))
        print(
            f"{a.model}: {len(m.log)} calls, {len(bad)} without a usable reply, {wall:.0f} s, median {lat[len(lat) // 2] if lat else None} s"
        )
        return
    run = run_arms(notices, notes, a.out, a.think, floor=a.floor)
    res = run["results"]
    rep = summary(res, notices, notes)
    out = {"n": [len(notices), len(notes)], "arms": rep, "facts": facts_table(res, notices)}
    if GATED in rep:
        out["gates"] = gates(rep)
    if a.labels:
        rows = json.loads(a.labels.read_text(encoding="utf-8"))["rows"]
        out["unanimous"] = summary(res, notices, notes, {r["id"] for r in rows if r["votes"] == 2})
    out["calls"] = {k: {"n": len(v), "failed": sum(not r["ok"] for r in v)} for k, v in run["calls"].items()}
    (a.out / "report.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    rows = []
    for i, r in res.items():
        c = r["case"]
        rows.append(
            {
                "id": i,
                "arms": {
                    k: {"choice": v.choice, "reason": v.reason, "error": error(c, v)} for k, v in r["arms"].items()
                },
            }
        )
        rows[-1]["facts"] = {
            k: None if f is None else vars(f) for k, f in r["facts"].items() if isinstance(f, Facts | NoteFacts)
        }
    (a.out / "cases.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in rep.items():
        print(
            f"{k:11s} resolvable {v['resolvable_correct']} clarify {v['clarify_correct']} wrong commits {len(v['incorrect_commitments'])}"
            f" | forms {v['proposals_correct']} escalate {v['escalate_correct']} wrong proposals {len(v['incorrect_proposals'])}"
        )
    print("facts", json.dumps(out["facts"]))
    if "gates" in out:
        print("gates", json.dumps(out["gates"]))
    if a.verbose:
        for r in rows:
            for k, v in r["arms"].items():
                if v["error"]:
                    print(r["id"], k, v["error"], v["choice"], v["reason"])


if __name__ == "__main__":
    main()
