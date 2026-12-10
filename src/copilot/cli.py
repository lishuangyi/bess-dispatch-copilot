"""Command line: `copilot replay` runs one delivery day from a scenario script; `copilot queue` shows the drafts of
a replayed day; `copilot golden` checks the draft solver and the validator against bess's candidate plan;
`copilot triage-eval` scores a notice triage method on a labelled notice set."""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

from copilot.settings import SiteSettings


def _replay(args) -> None:
    from copilot.adapters.bess import load_sources, settings_sha256
    from copilot.replay import replay_day
    from copilot.scenario import Scenario

    settings = SiteSettings.load()
    day = dt.date.fromisoformat(args.day)
    scenario = Scenario.load(Path(args.scenario))
    clf = _classifier(settings, args)
    notes = _note_reader(settings, args)
    out = Path(args.out) if args.out else Path("runs") / f"{day}_{scenario.name}"
    res = replay_day(
        day,
        settings,
        load_sources(settings),
        scenario.build_events(day, settings.release, settings.site_id),
        settings_sha256(settings),
        out_dir=out,
        classifier=clf,
        world_specs=(scenario.da_result, scenario.settlement),
        until=args.until,
        note_reader=notes,
    )
    print(f"{day} {scenario.name}: {len(res.records)} decisions, {len(res.trace)} trace rows -> {out}")
    for r in res.records:
        print(f"  {r.as_of:%Y-%m-%d %H:%M}Z  {r.node.value:20s} {r.choice:15s} {','.join(r.reason_codes)}")


def _classifier(settings: SiteSettings, args):
    from copilot.classifiers import make_classifier

    method = args.triage or settings.notices.method
    rec = Path(args.recording) if args.recording else Path("results") / "recordings" / f"triage_{method}.jsonl"
    return make_classifier(settings.notices, method, rec, args.model_mode)


def _note_reader(settings: SiteSettings, args):
    from copilot.classifiers import make_note_reader

    method = getattr(args, "notes", None) or settings.forms.note_method
    rec = (
        Path(args.recording_notes)
        if getattr(args, "recording_notes", None)
        else (Path("results") / "recordings" / f"notes_{method}.jsonl")
    )
    return make_note_reader(settings.forms, settings.notices, method, rec, args.model_mode)


def _triage_eval(args) -> None:
    import json

    from copilot.notice_eval import NoticeSet, summarise, triage_one
    from copilot.solver import load_battery

    settings = SiteSettings.load()
    ns = NoticeSet.load(Path(args.set))
    _require_seal(ns.split)
    clf = _classifier(settings, args)
    rated = load_battery(settings.battery_file).p_max_mw
    rows = [triage_one(n, clf, rated, settings.notices.site.eic) for n in ns.notices]
    summary = summarise(rows)
    method = args.triage or settings.notices.method
    summary |= {
        "set": ns.name,
        "set_version": ns.version,
        "split": ns.split,
        "method": method,
        "model": getattr(clf, "model_id", None),
        "rules": settings.notices.version,
        "min_adopt_probability": settings.notices.min_adopt_probability,
    }
    out = Path(args.out) if args.out else Path("results") / "notices" / f"{ns.name}_v{ns.version}_{method}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"summary": summary, "rows": [r.__dict__ | {"error": r.error} for r in rows]}, indent=1, default=str)
        + "\n",
        encoding="utf-8",
    )
    lo, hi = summary["accuracy_wilson95"]
    print(
        f"{ns.name} v{ns.version} ({ns.split}), {method}: {summary['correct']}/{summary['n']} correct "
        f"[{lo:.2f}, {hi:.2f}] -> {out}"
    )
    for e, v in summary["errors"].items():
        print(f"  {e:22s} {v['count']:3d}  {' '.join(v['ids'])}")
    lat = summary["live_latency_s"]
    if lat["n"]:
        print(f"  live latency p50 {lat['p50']:.2f} s, p95 {lat['p95']:.2f} s over {lat['n']} calls")


def _note_eval(args) -> None:
    import json

    from copilot.note_eval import NoteSet, read_one, summarise_notes
    from copilot.solver import load_battery

    settings = SiteSettings.load()
    ns = NoteSet.load(Path(args.set))
    _require_seal(ns.split)
    reader = _note_reader(settings, args)
    b = load_battery(settings.battery_file)
    rows = [read_one(f, reader, b.p_max_mw, b.e_max_mwh) for f in ns.forms]
    method = args.notes or settings.forms.note_method
    summary = summarise_notes(rows) | {
        "set": ns.name,
        "set_version": ns.version,
        "split": ns.split,
        "method": method,
        "model": getattr(reader, "model_id", None),
    }
    out = Path(args.out) if args.out else Path("results") / "notes" / f"{ns.name}_v{ns.version}_{method}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows_out = [r.__dict__ | {"correct": r.correct, "error": r.error} for r in rows]
    out.write_text(json.dumps({"summary": summary, "rows": rows_out}, indent=1, default=str) + "\n", encoding="utf-8")
    lo, hi = summary["accuracy_wilson95"]
    print(
        f"{ns.name} v{ns.version} ({ns.split}), {method}: {summary['correct']}/{summary['n']} correct "
        f"[{lo:.2f}, {hi:.2f}] -> {out}"
    )
    for e, v in summary["errors"].items():
        print(f"  {e:22s} {v['count']:3d}  {' '.join(v['ids'])}")
    if summary["latency_p50_s"] is not None:
        print(f"  latency p50 {summary['latency_p50_s']:.2f} s")


def _require_seal(split: str) -> None:
    if split not in ("sealed", "stress"):
        return
    from copilot.seal import check_manifest

    problems = check_manifest()
    if problems:
        raise SystemExit("the sealed sets do not match evals/SEALED.sha256:\n  " + "\n  ".join(problems))


def _seal(args) -> None:
    from copilot.seal import MANIFEST, check_manifest, manifest_sha256, write_manifest

    if args.write:
        if Path(MANIFEST).exists() and not args.force:
            raise SystemExit(f"{MANIFEST} exists; a sealed set is never re-sealed in place (use a new version)")
        print(f"sealed: {write_manifest()}  {MANIFEST}")
        return
    problems = check_manifest()
    print("\n".join(problems) if problems else f"seal ok: {manifest_sha256()}  {MANIFEST}")
    if problems:
        raise SystemExit(1)


def _cases_sha(split: str) -> str:
    from copilot.hashing import sha256_obj

    files = sorted(Path("evals/cases", split).glob("*.yaml"))
    return sha256_obj({f.name: f.read_text(encoding="utf-8") for f in files})


def _eval(args) -> None:
    import json

    from copilot.adapters.bess import load_sources, settings_sha256
    from copilot.cases import check_premises, load_cases, scenario_of, score
    from copilot.replay import replay_day, verify_run

    _require_seal(args.split)
    settings = SiteSettings.load()
    src, sha = load_sources(settings), settings_sha256(settings)
    clf, notes = _classifier(settings, args), _note_reader(settings, args)
    triage = args.triage or settings.notices.method
    note_m = args.notes or settings.forms.note_method
    method = f"triage={triage},notes={note_m}"
    tag = f"{args.split}_{triage}_{note_m}" + (f"_{args.tag}" if args.tag else "")
    runs = Path("runs") / "eval" / tag
    rows = []
    import shutil
    import time

    from copilot.cases import invariance, replace_day_prices
    from copilot.scenario import Scenario

    def run(case, scen, case_src, out):
        if out is not None and out.exists():
            shutil.rmtree(out)
        return replay_day(
            case.day,
            settings,
            case_src,
            scen.build_events(case.day, settings.release, settings.site_id),
            sha,
            out_dir=out,
            classifier=clf,
            world_specs=(scen.da_result, scen.settlement),
            note_reader=notes,
        )

    t_start = time.perf_counter()
    for case in load_cases(args.split):
        bad = check_premises(case, settings, src)
        if bad:
            sc = score(case, method, [], {}, settings)
            sc.invalid = bad
            rows.append(sc)
            continue
        case_src = replace_day_prices(src, case.day, case.replace_day_prices) if case.replace_day_prices else src
        out = runs / case.id
        res = run(case, scenario_of(case), case_src, out)
        try:
            verified = len(verify_run(out)) == len(res.records)
        except Exception:  # noqa: BLE001 (any verification failure fails the case)
            verified = False
        sc = score(case, method, res.records, res.plans, settings, verified)
        if case.invariant_against:
            # the control writes its log too: record and snapshot hashes exist only for a logged run
            control = run(case, Scenario.load(Path(case.invariant_against)), src, runs / f"{case.id}_control")
            sc.not_invariant = invariance(case.day, res.records, control.records)
        rows.append(sc)
    valid = [r for r in rows if not r.invalid]
    k = sum(r.passed for r in valid)
    from copilot.notice_eval import wilson

    lo, hi = wilson(k, len(valid))
    print(
        f"{args.split} cases, {method}: {k}/{len(valid)} days pass [{lo:.2f}, {hi:.2f}]"
        f"{f', {len(rows) - len(valid)} invalid' if len(valid) < len(rows) else ''}"
    )
    for r in rows:
        status = "INVALID" if r.invalid else ("pass" if r.passed else "FAIL")
        print(f"  {r.case_id} {r.family:14s} {r.day} {status:7s} gate {r.gate or '-'}")
        for what in ("invalid", "missing", "extra", "forbidden", "not_invariant"):
            for x in getattr(r, what):
                print(f"      {what:9s} {x}")
    out = Path("results") / "eval" / f"{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "split": args.split,
        "method": method,
        "valid": len(valid),
        "passed": k,
        "wilson95": [lo, hi],
        "wall_s": round(time.perf_counter() - t_start, 1),
        "model_mode": args.model_mode,
        "models": {"triage": getattr(clf, "model_id", None), "notes": getattr(notes, "model_id", None)},
        "case_files_sha256": _cases_sha(args.split),
    }
    rows_out = [r.__dict__ | {"passed": r.passed} for r in rows]
    out.write_text(json.dumps({"summary": summary, "cases": rows_out}, indent=1, default=str) + "\n", encoding="utf-8")
    print(f"-> {out}")


def _queue(args) -> None:
    from copilot.nodes import draft_approval as da
    from copilot.replay import verify_run

    records = verify_run(Path(args.run))
    state: dict[str, list] = {}
    for r in records:
        if r.draft_id and r.choice not in (da.REFUSE,):
            state.setdefault(r.draft_id, []).append(r)
    for draft_id, recs in state.items():
        q = recs[0]
        print(f"{draft_id}  plan {q.plan_hash[:16] if q.plan_hash else '-'}  snapshot {q.snapshot_hash[:16]}")
        for r in recs:
            who = f" by {r.approval.role.value}" if r.approval.decided_at else ""
            print(
                f"  {r.as_of:%Y-%m-%d %H:%M}Z  {r.choice:9s} {r.approval.status.value}{who} {','.join(r.reason_codes)}"
            )
    for r in records:
        if r.node.value == "form_intake":
            diff = next((e.value for e in r.evidence if e.path == "proposal.diff"), None)
            print(f"form note {r.as_of:%Y-%m-%d %H:%M}Z  {r.choice:9s} {','.join(r.reason_codes)} {diff or ''}")
    for r in records:
        if r.choice in (da.BLOCK, da.REFUSE):
            print(f"{r.as_of:%Y-%m-%d %H:%M}Z  {r.choice} {r.draft_id or ''} {','.join(r.reason_codes)}")
    gate = next(r for r in records if r.node.value == "draft_approval" and r.choice in da.GATE_CHOICES)
    print(f"gate: {gate.choice} {','.join(gate.reason_codes)} plan {gate.plan_hash[:16] if gate.plan_hash else '-'}")
    for r in records:
        if r.node.value == "reconciliation":
            print(f"reconciliation {r.as_of:%Y-%m-%d %H:%M}Z  {r.choice:10s} {','.join(r.reason_codes)}")


def _golden(args) -> None:
    import json

    import polars as pl

    from copilot.adapters.bess import load_sources, settings_sha256
    from copilot.golden import golden_day
    from copilot.settings import artifact_path

    settings = SiteSettings.load()
    src, sha = load_sources(settings), settings_sha256(settings)
    rows = pl.read_parquet(artifact_path(settings.artifacts.plan))  # the full plan: never given to a snapshot
    start, end = dt.date.fromisoformat(args.start), dt.date.fromisoformat(args.end)
    days = [d for d in sorted(set(rows["day"].to_list())) if start <= d <= end]
    out = Path(args.out) if args.out else Path("results") / "golden" / f"{start}_{end}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    results = []
    with open(out, "w", encoding="utf-8") as f:
        for d in days:
            g = golden_day(settings, src, rows, d, sha)
            results.append(g)
            f.write(json.dumps(g.row()) + "\n")
    same = sum(bool(g.same_schedule) for g in results)
    agree = sum(g.agrees for g in results)
    print(f"{len(results)} days {start}..{end}: {agree} agree, {same} identical schedules -> {out}")
    for g in results:
        if not g.agrees or not g.same_schedule:
            print(
                f"  {g.day} {g.status} same={g.same_schedule} ours={g.objective_ours_eur} "
                f"bess={g.objective_bess_eur} failed={g.ours_failed}/{g.bess_failed} {g.detail}"
            )


def _model_args(p) -> None:
    p.add_argument("--triage", default=None, help="notice triage method: rules or a configured model (qwen, tev1)")
    p.add_argument(
        "--model-mode",
        default="replay",
        choices=("replay", "record", "live"),
        help="replay: recorded replies only (no model call); record: call the local model and record new replies",
    )
    p.add_argument("--recording", default=None, help="reply recording (default results/recordings/triage_<m>.jsonl)")
    p.add_argument("--notes", default=None, help="form-note reader: rules (escalate every note) or a chat model (qwen)")
    p.add_argument("--recording-notes", default=None, help="note reply recording (default .../notes_<m>.jsonl)")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="copilot", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay", help="replay one delivery day (needs BESS_ARTIFACT_ROOT)")
    rp.add_argument("--day", required=True, help="delivery day, YYYY-MM-DD")
    rp.add_argument("--scenario", required=True, help="scenario YAML, e.g. evals/events/normal.yaml")
    rp.add_argument("--out", default=None, help="output directory (default runs/<day>_<scenario>)")
    rp.add_argument(
        "--until", default="settlement", choices=("gate", "settlement"), help="stop after the gate or run on"
    )
    _model_args(rp)
    rp.set_defaults(func=_replay)
    tp = sub.add_parser("triage-eval", help="score a notice triage method on a labelled notice set")
    tp.add_argument("--set", required=True, help="notice set YAML, e.g. evals/notices/dev.yaml")
    tp.add_argument("--out", default=None, help="JSON output (default results/notices/<set>_<method>.json)")
    _model_args(tp)
    tp.set_defaults(func=_triage_eval)
    np_ = sub.add_parser("note-eval", help="score a form-note reader on a labelled form set")
    np_.add_argument("--set", required=True, help="form set YAML, e.g. evals/notes/dev.yaml")
    np_.add_argument("--out", default=None, help="JSON output (default results/notes/<set>_<method>.json)")
    _model_args(np_)
    np_.set_defaults(func=_note_eval)
    se = sub.add_parser("seal", help="check (or, once, write) the manifest of the sealed sets")
    se.add_argument("--write", action="store_true")
    se.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    se.set_defaults(func=_seal)
    ev = sub.add_parser("eval", help="replay and score the cases of a split (evals/cases/<split>)")
    ev.add_argument("--split", default="dev", choices=["dev", "sealed", "stress"])
    ev.add_argument("--tag", default=None, help="suffix of the result file, e.g. rep2 for a repeat run")
    _model_args(ev)
    ev.set_defaults(func=_eval)
    qp = sub.add_parser("queue", help="the drafts of a replayed day and what happened to them")
    qp.add_argument("run", help="replay output directory")
    qp.set_defaults(func=_queue)
    gp = sub.add_parser("golden", help="solver and validator vs bess's candidate plan (needs BESS_ARTIFACT_ROOT)")
    gp.add_argument("--start", required=True, help="first delivery day, YYYY-MM-DD")
    gp.add_argument("--end", required=True, help="last delivery day, YYYY-MM-DD")
    gp.add_argument("--out", default=None, help="JSON lines output (default results/golden/<start>_<end>.jsonl)")
    gp.set_defaults(func=_golden)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
