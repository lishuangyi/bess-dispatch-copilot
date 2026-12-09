"""Deterministic replay of one delivery day: a clock and an event feed drive the decision nodes.

The replay merges scripted events with the clock's deadlines and processes them in a fixed order: by time, then
precedence (clock deadlines, market results, forecasts, notices, forms), then source, key and version. Arrival
order in the script does not matter.

Each processed item may trigger a node. The node gets a snapshot built at that instant from the events processed
so far (never from events later in the order, even at the same timestamp) and never reads a clock itself. Records
go to the append-only decision log; snapshots that records cite are kept. Everything else (duplicates, superseded
revisions, items routed to nodes that come later, events after the gate) goes to the trace.

At the DA gate the clock freezes the day: the gate snapshot is persisted and the latest approved draft is frozen,
or NO_BID is recorded when there is none (always the case until drafts exist in week 3). No decision follows.
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path

from bess.core import calendar as cal

from copilot import __version__
from copilot.decision_log import DecisionLog
from copilot.events import EventConflict, EventStore, processing_key
from copilot.hashing import canonical_json, sha256_obj
from copilot.nodes import forecast_readiness as fr
from copilot.schemas import (
    CLOCK_PRECEDENCE,
    Approval,
    ApprovalStatus,
    Claim,
    DecisionRecord,
    Event,
    EventKind,
    EvidenceRef,
    Node,
    OptionEvaluated,
    Versions,
)
from copilot.settings import SiteSettings
from copilot.snapshot import Snapshot, Sources, build_snapshot

GATE_RULES = "gate_freeze/1"
FORECAST_DEADLINE, APPROVAL_REMINDER, GATE_FREEZE = "forecast_deadline", "approval_reminder", "gate_freeze"


@dataclass(frozen=True)
class Tick:
    name: str
    at: dt.datetime

    def key(self) -> tuple:
        return (self.at, CLOCK_PRECEDENCE, "clock", self.name, 0)


@dataclass
class ReplayResult:
    records: list[DecisionRecord]
    trace: list[dict]
    snapshots: dict[str, Snapshot] = field(default_factory=dict)

    def choices(self) -> list[tuple[str, str]]:
        return [(r.node.value, r.choice) for r in self.records]


def clock_ticks(day: dt.date, settings: SiteSettings) -> list[Tick]:
    c = settings.clock
    return [
        Tick(FORECAST_DEADLINE, cal.gate_closure_utc(day, c.forecast_deadline_local)),
        Tick(APPROVAL_REMINDER, cal.gate_closure_utc(day, c.approval_reminder_local)),
        Tick(GATE_FREEZE, cal.gate_closure_utc(day, settings.release.da_gate_local)),
    ]


class Replay:
    def __init__(
        self,
        day: dt.date,
        settings: SiteSettings,
        src: Sources,
        settings_sha256: str,
        out_dir: Path | None = None,
    ):
        self.day, self.s, self.src, self.settings_sha = day, settings, src, settings_sha256
        self.out_dir = Path(out_dir) if out_dir else None
        if self.out_dir:
            _durable_mkdir(self.out_dir)
            for name in ("decisions.jsonl", "trace.jsonl", "events.jsonl"):
                if (self.out_dir / name).exists():
                    raise FileExistsError(f"{self.out_dir / name} exists; replay into a fresh directory")
            _durable_mkdir(self.out_dir / "snapshots")
            self.log: DecisionLog | None = DecisionLog(self.out_dir / "decisions.jsonl")
        else:
            self.log = None
        self.store = EventStore()
        self.records: list[DecisionRecord] = []
        self.trace: list[dict] = []
        self.event_log: list[dict] = []  # every delivered event with its payload and what happened to it
        self.snapshots: dict[str, Snapshot] = {}
        self.counter: dict[str, int] = {}
        self.frozen = False
        self.rejected: set[tuple] = set()

    # ----------------------------------------------------------------- helpers

    def _versions(self, rules: str) -> Versions:
        return Versions(copilot=__version__, bess_commit=self.s.bess_commit, rules=rules, model=self.src.forecaster_id)

    def _next_id(self, node: Node) -> str:
        n = self.counter.get(node.value, 0) + 1
        self.counter[node.value] = n
        return f"{self.s.site_id}:{self.day}:{node.value}:{n:02d}"

    def _note(self, at: dt.datetime, item: str, action: str, **kw) -> None:
        self.trace.append({"at": at, "item": item, "action": action, **kw})

    def _seen(self, e: Event, action: str, **kw) -> None:
        self._note(e.available_at, e.event_id, action, **kw)
        self.event_log.append({"action": action, "event": e.model_dump(mode="json")})

    def _releases(self, at: dt.datetime) -> dict[str, dt.datetime | None]:
        out: dict[str, dt.datetime | None] = {"fcr": None, "afrr": None}
        for e in self.store.visible(at, asset_id=self.s.site_id):
            if e.kind == EventKind.MARKET_RESULT and e.payload.delivery_day == self.day:  # type: ignore[union-attr]
                out[e.payload.market] = e.available_at  # type: ignore[union-attr]
        return out

    def snapshot(self, at: dt.datetime) -> Snapshot:
        return build_snapshot(
            site_id=self.s.site_id,
            day=self.day,
            as_of=at,
            src=self.src,
            release=self.s.release,
            events=self.store,
            bess_commit=self.s.bess_commit,
            settings_sha256=self.settings_sha,
            readiness=self.s.readiness,
            releases=self._releases(at),
        )

    def _append(self, rec: DecisionRecord, snap: Snapshot) -> None:
        if self.log is not None:
            # the snapshot is on disk before the record that cites it
            path = self.out_dir / "snapshots" / f"{snap.sha256}.json"  # type: ignore[operator]
            if not path.exists():
                path.parent.mkdir(exist_ok=True)
                _durable_write(path, canonical_json(snap) + "\n")
            rec = self.log.append(rec)
        self.records.append(rec)
        self.snapshots[snap.sha256] = snap

    def _latest(self, node: Node) -> DecisionRecord | None:
        recs = [r for r in self.records if r.node == node]
        return recs[-1] if recs else None

    # ----------------------------------------------------------------- nodes

    def _readiness(self, at: dt.datetime, trigger: str, at_deadline: bool) -> None:
        prior = self._latest(Node.FORECAST_READINESS)
        if prior is not None and prior.choice in fr.FINAL:
            if trigger.startswith("clock:"):
                self._note(at, trigger, "already_decided", record=prior.record_id)
            else:
                self._note(at, trigger, "routed", to=Node.PRE_GATE_EXCEPTION.value, note="not implemented until week 3")
            return
        snap = self.snapshot(at)
        respond_by = min(
            cal.gate_closure_utc(self.day, self.s.clock.escalation_respond_by_local),
            cal.gate_closure_utc(self.day, self.s.release.da_gate_local),
        )
        ctx = fr.Context(
            record_id=self._next_id(Node.FORECAST_READINESS),
            trigger=trigger,
            at_deadline=at_deadline,
            snapshot=snap,
            prior=prior,
            rules=self.s.readiness,
            respond_by=max(respond_by, at),
            versions=self._versions(self.s.readiness.version),
        )
        rec = fr.decide(ctx)
        if rec is None:
            self.counter[Node.FORECAST_READINESS.value] -= 1
            self._note(at, trigger, "no_decision", node=Node.FORECAST_READINESS.value)
            return
        self._append(rec, snap)

    def _freeze(self, at: dt.datetime) -> None:
        snap = self.snapshot(at)
        readiness = self._latest(Node.FORECAST_READINESS)
        evidence = (
            EvidenceRef(path="log:forecast_readiness", value=readiness.record_id if readiness else None),
            EvidenceRef(path="log:forecast_readiness.choice", value=readiness.choice if readiness else None),
            EvidenceRef(path="approval_queue.approved_drafts", value=0, unit="drafts"),
        )
        rec = DecisionRecord(
            record_id=self._next_id(Node.DRAFT_APPROVAL),
            node=Node.DRAFT_APPROVAL,
            site_id=self.s.site_id,
            delivery_day=self.day,
            trigger=f"clock:{GATE_FREEZE}",
            as_of=at,
            options=(OptionEvaluated(option_id="freeze_approved_draft"), OptionEvaluated(option_id="no_bid")),
            choice="NO_BID",
            reason_codes=("NO_APPROVED_DRAFT",),
            evidence=evidence,
            explanation=(
                Claim(text="Gate closed with no approved draft; no day-ahead bid is submitted.", evidence=(2,)),
                Claim(
                    text=f"Forecast readiness decision at the gate: {readiness.choice if readiness else 'none'}.",
                    evidence=(0, 1),
                ),
            ),
            snapshot_hash=snap.sha256,
            versions=self._versions(GATE_RULES),
            approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
        )
        self._append(rec, snap)
        self.frozen = True

    # ----------------------------------------------------------------- loop

    def _event(self, e: Event) -> None:
        at, item = e.available_at, e.event_id
        if self.frozen:
            self._seen(e, "after_gate", note="kept for reconciliation (week 4)")
            return
        if e.asset_id not in (None, self.s.site_id):
            self._seen(e, "other_site")
            return
        if (item, at) in self.rejected:
            self._seen(e, "conflict_rejected", detail="conflicting copies delivered at the same instant")
            return
        before = {x.fact_key: x for x in self.store.visible(at)}.get(e.fact_key)
        before_ver = max((x.version for x in self.store.versions(e.fact_key)), default=0)
        try:
            added = self.store.add(e)
        except EventConflict as err:
            self._seen(e, "conflict_rejected", detail=str(err))
            return
        if not added:
            self._seen(e, "duplicate_dropped")
            return
        if e.version < before_ver:
            self._seen(e, "superseded_on_arrival")
            return
        after = {x.fact_key: x for x in self.store.visible(at)}.get(e.fact_key)
        change = "retracted" if e.retracted else ("revised" if before is not None else "new")
        if e.kind == EventKind.FORECAST_ISSUED and e.payload.delivery_day == self.day:  # type: ignore[union-attr]
            self._seen(e, change)
            self._readiness(at, f"event:{item}", at_deadline=at >= self._deadline())
        elif e.kind == EventKind.MARKET_RESULT:
            self._seen(e, change, effect="reserve results visible" if after else "reserve results withdrawn")
        else:
            self._seen(e, change, routed="notice_triage/form_intake (week 4)")

    def _deadline(self) -> dt.datetime:
        return cal.gate_closure_utc(self.day, self.s.clock.forecast_deadline_local)

    def _tick(self, t: Tick) -> None:
        if t.name == FORECAST_DEADLINE:
            self._readiness(t.at, f"clock:{t.name}", at_deadline=True)
        elif t.name == APPROVAL_REMINDER:
            self._note(t.at, f"clock:{t.name}", "no_drafts", note="approval queue arrives in week 3")
        elif t.name == GATE_FREEZE:
            self._freeze(t.at)

    def run(self, events: list[Event]) -> ReplayResult:
        # Copies of one event version delivered at the same instant with different content: the order between
        # them is arbitrary, so neither is applied (a conflicting copy arriving later loses to the earlier one).
        groups: dict[tuple, set[str]] = {}
        for e in events:
            if e.asset_id in (None, self.s.site_id):  # other sites' events never interact with ours
                groups.setdefault((e.event_id, e.available_at), set()).add(sha256_obj(e))
        self.rejected = {key for key, hashes in groups.items() if len(hashes) > 1}
        items: list[tuple[tuple, Tick | Event]] = [(t.key(), t) for t in clock_ticks(self.day, self.s)]
        # sha256 breaks ties between copies with identical keys, so the order never depends on the script
        items += [((*processing_key(e), sha256_obj(e)), e) for e in events]
        for _, it in sorted(items, key=lambda x: x[0]):
            if isinstance(it, Tick):
                self._tick(it)
            else:
                self._event(it)
        if self.out_dir:
            for name, rows in (("trace.jsonl", self.trace), ("events.jsonl", self.event_log)):
                with open(self.out_dir / name, "w", encoding="utf-8") as f:
                    for row in rows:
                        f.write(canonical_json(row) + "\n")
        return ReplayResult(records=self.records, trace=self.trace, snapshots=self.snapshots)


def replay_day(
    day: dt.date,
    settings: SiteSettings,
    src: Sources,
    events: list[Event],
    settings_sha256: str,
    out_dir: Path | None = None,
) -> ReplayResult:
    return Replay(day, settings, src, settings_sha256, out_dir).run(events)


def _durable_write(path: Path, text: str) -> None:
    """Write, fsync, rename atomically, then fsync the directory, so the file survives a crash once this returns."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _durable_mkdir(path: Path) -> None:
    """Create `path` and any missing parents; sync the parent of each new directory so its entry survives."""
    missing = []
    p = path
    while not p.exists():
        missing.append(p)
        p = p.parent
    for d in reversed(missing):
        d.mkdir(exist_ok=True)  # another replay may create a shared parent at the same time
        _fsync_dir(d.parent)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def verify_run(out_dir: Path) -> list[DecisionRecord]:
    """Check a finished replay directory: the decision log chain, a terminal gate-freeze record, and every cited
    snapshot against its hash."""
    out_dir = Path(out_dir)
    if not (out_dir / "decisions.jsonl").exists():
        raise RunIntegrityError(f"{out_dir} has no decision log")
    records = DecisionLog(out_dir / "decisions.jsonl").records()
    if not records or records[-1].trigger != f"clock:{GATE_FREEZE}" or records[-1].node != Node.DRAFT_APPROVAL:
        raise RunIntegrityError("the log does not end with the gate-freeze record (truncated or unfinished run)")
    if sum(r.trigger == f"clock:{GATE_FREEZE}" for r in records) != 1:
        raise RunIntegrityError("the log has more than one gate-freeze record")
    for r in records:
        path = out_dir / "snapshots" / f"{r.snapshot_hash}.json"
        if not path.exists():
            raise RunIntegrityError(f"{r.record_id} cites a missing snapshot {r.snapshot_hash}")
        snap = Snapshot.model_validate_json(path.read_text(encoding="utf-8"))
        if snap.sha256 != r.snapshot_hash or snap.manifest.content_sha256 != sha256_obj(snap.content):
            raise RunIntegrityError(f"snapshot {r.snapshot_hash} does not match its hash")
    return records


class RunIntegrityError(RuntimeError):
    pass
