"""Cases of phase 3D stage 2 (docs/confirm_release_experiment.md): the recipe of phase 3C, new authors, English only.

    python -m copilot.agent.release_cases plan
    python -m copilot.agent.release_cases check FILE.yaml ... [--author P]     # prints ids and counts, never a text
    python -m copilot.agent.release_cases export FILE.yaml ... --out DIR --ids FILE
    python -m copilot.agent.release_cases select --cases FILE ... --a DIR --b DIR --ids FILE --out DIR

Format, quotas, caps and the selection rule are those of `clarify_cases`, which stays as it was.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import yaml

from copilot.agent import clarify_cases as cc
from copilot.agent import text_cases as tc
from copilot.agent.clarify_cases import Case, CaseFile

ROOT = tc.ROOT
RELEASE_DIR = ROOT / "evals/release"
SEAL = RELEASE_DIR / "SEALED.sha256"
AUTHORS = "PQRS"
K2_ENDED, K2_OTHER = 6, 14  # of the 20 controls K2: the only earlier limit has ended / anything else
K2_WRITE = {"ended": 2, "other": 4}  # per author
NEAR = 0.5
GERMAN = re.compile(
    r"[äöüß]|\b(?:und|oder|nicht|der|das|ist|sind|wird|werden|uhr|bis|von|wir|ihr|euch|eure?|kein\w*|nur|auch|bleibt|"
    r"trafo|umspannwerk|abgang|meldung|heute|morgen|dienstag|montag)\b",
    re.I,
)


@contextmanager
def our_authors():
    """The recipe deals cases out over `clarify_cases.AUTHORS`; here these are four other letters."""
    old, cc.AUTHORS = cc.AUTHORS, AUTHORS
    try:
        yield
    finally:
        cc.AUTHORS = old


def plan() -> dict[str, dict[str, int]]:
    with our_authors():
        return {a: cells | {"K2": sum(K2_WRITE.values())} for a, cells in cc.plan().items()}


def ended(c: Case) -> bool:
    """A control in which an earlier limit was in force and has ended, so that nothing is left."""
    return c.cell == "K2" and any(m.limit_in_force for m in c.messages[:-1])


def load(paths) -> list[Case]:
    cases = [c for p in paths for c in CaseFile.load(p).cases]
    dup = [k for k, n in Counter(c.id for c in cases).items() if n > 1]
    if dup:
        raise SystemExit(f"duplicate ids: {dup}")
    return cases


def all_text(c: Case) -> str:
    return (
        " ".join(x for m in c.messages for x in (m.unit_name, m.remarks) if x) + " " + (c.reply.text if c.reply else "")
    )


def not_english(cases) -> list[str]:
    """Cases that are not marked as English or hold a German word (the name of the substation line stays)."""
    return [c.id for c in cases if c.lang != "en" or GERMAN.search(all_text(c))]


def earlier_grams() -> dict[str, set[str]]:
    """The character n-grams of every earlier set that is in the repository or in the local results."""
    out = {}
    raw = ROOT / "results/agent/phase3c/raw"
    for p in [
        cc.CLARIFY_DIR / "sealed_cases.yaml",
        *sorted(raw.glob("dev/dev_?.yaml")),
        *sorted(raw.glob("drafts/*/*.yaml")),
    ]:
        if p.exists():
            out |= {f"3C:{c.id}": tc._grams(cc.texts(c)) for c in CaseFile.load(p).cases}
    for p in (tc.TEXT / "dev.yaml", tc.TEXT / "sealed_cases.yaml"):
        f = tc.CaseFile.load(p)
        out |= {f"3B:{c.id}": tc._grams(tc.texts(c)) for c in f.notices}
    return out


def copies_of_earlier(cases) -> list[tuple[str, str, float]]:
    old = earlier_grams()
    out = []
    for c in cases:
        g = tc._grams(cc.texts(c))
        out += [(c.id, k, round(j, 2)) for k, o in old.items() if (j := len(g & o) / max(1, len(g | o))) > NEAR]
    return out


def select(cases: list[Case], a: dict, b: dict, nid: dict[str, str]) -> dict:
    """The registered selection. K2 is filled in two parts first, in the same order; the rest of K2 is left out."""
    with our_authors():
        votes = cc.select(cases, a, b, nid)["rows"]
        good = {r["id"] for r in votes if r["before_votes"] and r["after_votes"]}
        k2 = [c for c in sorted(cases, key=cc.order) if c.cell == "K2" and c.id in good]
        use = {c.id for c in [c for c in k2 if ended(c)][:K2_ENDED] + [c for c in k2 if not ended(c)][:K2_OTHER]}
        spare = [c.id for c in cases if c.cell == "K2" and c.id not in use]
        out = cc.select([c for c in cases if c.id not in spare], a, b, nid)
    out["rows"] += [r | {"use": "reserve" if r["id"] in good else "excluded"} for r in votes if r["id"] in spare]
    chosen = [c for c in cases if c.id in set(out["chosen"])]
    out["k2_ended"] = sum(ended(c) for c in chosen)
    return out


def check_seal(seal: Path = SEAL) -> list[str]:
    """What is missing or changed among the files that a seal lists."""
    if not seal.exists():
        return [f"{seal.relative_to(ROOT)} is missing"]
    rows = (line.split(maxsplit=1) for line in seal.read_text(encoding="utf-8").splitlines())
    good = {n for h, n in rows if (ROOT / n).exists() and hashlib.sha256((ROOT / n).read_bytes()).hexdigest() == h}
    names = [line.split(maxsplit=1)[1] for line in seal.read_text(encoding="utf-8").splitlines()]
    return [f"{n} is missing or changed since sealing" for n in names if n not in good]


def write(path: Path, split: str, cases: list[Case]) -> None:
    rows = [c.model_dump(mode="json", by_alias=True, exclude_none=True) for c in cases]
    body = {"name": f"phase3d_{path.stem}", "split": split, "cases": rows}
    path.write_text(yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000), encoding="utf-8")
    CaseFile.load(path)


def check(cases: list[Case], author: str | None) -> bool:
    ok = True
    print(f"valid: {len(cases)} cases")
    if author:
        want, have = plan()[author], Counter(c.cell for c in cases)
        diff = {k: (have.get(k, 0), want.get(k, 0)) for k in cc.CELLS if have.get(k, 0) != want.get(k, 0)}
        n = sum(ended(c) for c in cases)
        foreign = [c.id for c in cases if c.author != author]
        print("differences from the plan (have, to write):", diff or "none")
        print(f"K2 with an ended earlier limit: {n} (to write: {K2_WRITE['ended']})")
        ok = not diff and n == K2_WRITE["ended"] and not foreign
    for name, bad in (
        ("not English", not_english(cases)),
        ("near copies among these files", cc.near_copies(cases, NEAR)),
        ("near copies of an earlier set", copies_of_earlier(cases)),
    ):
        print(f"{name}:", bad or "none")
        ok = ok and not bad
    for k, v in cc.balance(cases).items():
        print(f"{k}: {v}")
    print("COMPLETE" if ok else "NOT COMPLETE")
    return ok


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    p = sub.add_parser("check")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--author", choices=list(AUTHORS))
    p = sub.add_parser("export")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ids", type=Path, required=True, help="the neutral numbers; not for annotators")
    p = sub.add_parser("select")
    p.add_argument("--cases", nargs="+", type=Path, required=True)
    for k in ("--a", "--b", "--ids", "--out"):
        p.add_argument(k, type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "plan":
        for x, cells in plan().items():
            print(x, sum(cells.values()), " ".join(f"{k}:{n}" for k, n in cells.items()))
        return
    cases = load(a.files if a.cmd != "select" else a.cases)
    if a.cmd == "check":
        raise SystemExit(0 if check(cases, a.author) else 1)
    a.out.mkdir(parents=True, exist_ok=True)
    known = json.loads(a.ids.read_text(encoding="utf-8")) if a.ids.exists() else {}
    if a.cmd == "export":
        nid = cc.neutral(cases, known)
        a.ids.write_text(json.dumps(nid, indent=1), encoding="utf-8")
        new = [c for c in cases if c.id not in known]
        for part, cs in (("before", new), ("after", [c for c in new if c.reply is not None])):
            rows = sorted((cc.visible(c, nid[c.id], part == "after") for c in cs), key=lambda r: r["id"])
            (a.out / f"{part}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{len(rows)} cases -> {a.out / part}.json")
        return
    want = {"before": {known[c.id] for c in cases}, "after": {known[c.id] for c in cases if c.reply is not None}}

    def labels(d: Path) -> dict:
        read = {k: [r for f in sorted(d.glob(f"{k}*.json")) for r in json.loads(f.read_text("utf-8"))] for k in want}
        return {k: cc.answers(read[k], w, f"{d}/{k}") for k, w in want.items()}

    s = select(cases, labels(a.a), labels(a.b), known)
    (a.out / "labels.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    final = [c for c in cases if c.id in set(s["chosen"])]
    write(a.out / "sealed_cases.yaml", "sealed", final)
    write(a.out / "reserve_cases.yaml", "draft", [c for c in cases if c.id not in set(s["chosen"])])
    n = Counter((r["use"], r["before_votes"], r["after_votes"]) for r in s["rows"])
    print("use, votes before, votes after:", {"/".join(map(str, k)): v for k, v in sorted(n.items())})
    print("quota not filled:", s["short"] or "none", "| K2 ended:", s["k2_ended"], "| swaps:", len(s["swaps"]))
    print("balance missing:", s["balance_missing"], cc.balance(final))
    print({k: round(v, 2) for k, v in cc.volumes(final).items()})


if __name__ == "__main__":
    main()
