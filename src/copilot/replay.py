"""Deterministic replay of one delivery day: a clock and an event feed drive the decision nodes.

The replay merges scripted events with the clock's deadlines and processes them in a fixed order: by time, then
precedence (clock deadlines, market results, forecasts, notices, forms), then source, key and version. Arrival
order in the script does not matter.

Each processed item may trigger a node. The node gets a snapshot built at that instant from the events processed
so far (never from events later in the order, even at the same timestamp) and never reads a clock itself. Records
go to the append-only decision log; snapshots that records cite are kept. Everything else (duplicates, superseded
revisions, items routed to nodes that come later, events after the gate) goes to the trace.

Normal-day path: once forecast readiness is final (XGB or the naive fallback) and both reserve results are
released, whichever comes later, the draft solver solves the day on that snapshot and the independent validator
checks the plan. A valid plan is queued for human approval (draft_approval QUEUE); otherwise the attempt is blocked
and escalated. Humans approve or reject through approval_action events; the replay checks each against the queue.

Outage notices go to notice triage (rules, or a local model through copilot.classifiers). An adopted notice
becomes a site limit (an asset_status event from source notice_triage) and reaches the pre-gate exception node like
the site's own derate; a dismissal or an ignored revision withdraws it.

Approval actions may name a draft number or `pending` (the draft pending when the action is processed; with none
pending the human does nothing), since different methods queue different drafts.

At the DA gate the clock freezes the day: the approved current draft, re-validated on the gate snapshot, is frozen;
otherwise NO_BID is recorded with the reason. No decision follows.

Plans that records cite are kept under plans/<plan hash>.json, snapshots under snapshots/<hash>.json; both are on
disk before the record that cites them.
"""

from __future__ import annotations

import datetime as dt
import heapq
import os
from dataclasses import dataclass, field
from pathlib import Path

from bess.core import calendar as cal

from copilot import __version__, world
from copilot.classifiers import Classifier, RulesClassifier, RulesNoteReader
from copilot.decision_log import DecisionLog
from copilot.events import EventConflict, EventStore, processing_key
from copilot.hashing import canonical_json, sha256_obj
from copilot.late_snapshot import build_late_snapshot
from copilot.limits import limits_from_snapshot
from copilot.nodes import draft_approval as da
from copilot.nodes import escalation as esc
from copilot.nodes import forecast_readiness as fr
from copilot.nodes import form_intake as fi
from copilot.nodes import notice_triage as nt
from copilot.nodes import pre_gate_exception as pge
from copilot.nodes import reconciliation as rc
from copilot.plan import Limits, Plan
from copilot.scenario import PENDING, DaResultSpec, SettlementSpec, draft_id
from copilot.schemas import (
    CLOCK_PRECEDENCE,
    ApprovalActionPayload,
    AssetStatusPayload,
    DecisionRecord,
    EscalationAnswerPayload,
    Event,
    EventKind,
    FormReviewPayload,
    Node,
    OutageNoticePayload,
    PolicyForm,
    Role,
    Versions,
)
from copilot.settings import SiteSettings, load_yaml
from copilot.snapshot import Snapshot, Sources, build_snapshot
from copilot.solver import SolveResult, forecast_prices, load_battery, solve_plan
from copilot.validator import validate_plan

FORECAST_DEADLINE, APPROVAL_REMINDER, GATE_FREEZE = "forecast_deadline", "approval_reminder", "gate_freeze"
DA_RESULT_DEADLINE, SETTLEMENT_DEADLINE = "da_result_deadline", "settlement_deadline"
ESCALATION_FOLLOW_UP, ESCALATION_FALLBACK = "escalation_follow_up", "escalation_fallback"
NOTICE_LIMIT_SOURCE = "notice_triage"  # source of the site limits adopted from notices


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
    plans: dict[str, Plan] = field(default_factory=dict)

    def choices(self) -> list[tuple[str, str]]:
        return [(r.node.value, r.choice) for r in self.records]


def clock_ticks(day: dt.date, settings: SiteSettings, until: str = "settlement") -> list[Tick]:
    c, r = settings.clock, settings.reconciliation
    ticks = [
        Tick(FORECAST_DEADLINE, cal.gate_closure_utc(day, c.forecast_deadline_local)),
        Tick(APPROVAL_REMINDER, cal.gate_closure_utc(day, c.approval_reminder_local)),
        Tick(GATE_FREEZE, cal.gate_closure_utc(day, settings.release.da_gate_local)),
    ]
    if settings.escalations.enabled:
        ticks += [
            Tick(ESCALATION_FOLLOW_UP, cal.gate_closure_utc(day, settings.escalations.follow_up_local)),
            Tick(ESCALATION_FALLBACK, cal.gate_closure_utc(day, settings.escalations.fallback_local)),
        ]
    if until == "settlement":
        h, m = (int(x) for x in r.settlement_deadline_local.split(":"))
        settle = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(h, m), tzinfo=cal.ZONE).astimezone(dt.UTC)
        ticks += [
            Tick(DA_RESULT_DEADLINE, cal.gate_closure_utc(day, r.da_result_deadline_local)),
            Tick(SETTLEMENT_DEADLINE, settle),
        ]
    return ticks


class Replay:
    def __init__(
        self,
        day: dt.date,
        settings: SiteSettings,
        src: Sources,
        settings_sha256: str,
        out_dir: Path | None = None,
        classifier: Classifier | None = None,
        world_specs: tuple[DaResultSpec, SettlementSpec] | None = None,
        until: str = "settlement",
        note_reader=None,
    ):
        if until not in ("gate", "settlement"):
            raise ValueError("until is 'gate' or 'settlement'")
        self.day, self.s, self.src, self.settings_sha = day, settings, src, settings_sha256
        self.classifier = classifier or RulesClassifier(settings.notices.site)
        self.note_reader = note_reader or RulesNoteReader()
        self.proposals: dict[str, dict] = {}  # proposal id -> form event, proposed form, record id, status
        self.world_specs = world_specs or (DaResultSpec(), SettlementSpec())
        self.until = until
        self.gate_record: DecisionRecord | None = None
        self.gate_plan: Plan | None = None
        self._queue: list = []  # processing heap; the simulator adds its events after the gate
        self._seq = 0
        self.out_dir = Path(out_dir) if out_dir else None
        if self.out_dir:
            _durable_mkdir(self.out_dir)
            for name in ("decisions.jsonl", "trace.jsonl", "events.jsonl"):
                if (self.out_dir / name).exists():
                    raise FileExistsError(f"{self.out_dir / name} exists; replay into a fresh directory")
            _durable_mkdir(self.out_dir / "snapshots")
            _durable_mkdir(self.out_dir / "plans")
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
        self.battery = load_battery(settings.battery_file)
        self.battery_dict = load_yaml(settings.battery_file)
        self.plans: dict[str, Plan] = {}
        self.drafts: dict[str, da.Draft] = {}
        self.current: da.Draft | None = None  # the queue holds at most one current draft
        self.no_draft_reason: str | None = None  # DRAFT_BLOCKED / DRAFT_WITHDRAWN while there is no current draft
        self.open: dict[str, esc.Open] = {}  # escalations waiting for a human, by the record that raised them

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

    def _append(self, rec: DecisionRecord, snap: Snapshot, plan: Plan | None = None) -> None:
        if snap.sha256 != rec.snapshot_hash or (plan is not None and plan.sha256 != rec.plan_hash):
            raise RuntimeError(f"{rec.record_id} cites a snapshot or plan it was not given")
        if self.log is not None:
            # the snapshot and the plan are on disk before the record that cites them
            files = [("snapshots", snap.sha256, snap)] + ([("plans", plan.sha256, plan)] if plan else [])
            for sub, h, obj in files:
                path = self.out_dir / sub / f"{h}.json"  # type: ignore[operator]
                if not path.exists():
                    _durable_write(path, canonical_json(obj) + "\n")
            rec = self.log.append(rec)
        self.records.append(rec)
        self.snapshots[snap.sha256] = snap
        if plan is not None:
            self.plans[plan.sha256] = plan

    def _respond_by(self, at: dt.datetime) -> dt.datetime:
        respond_by = min(
            cal.gate_closure_utc(self.day, self.s.clock.escalation_respond_by_local),
            cal.gate_closure_utc(self.day, self.s.release.da_gate_local),
        )
        return max(respond_by, at)

    def _base(self, trigger: str, at: dt.datetime, snapshot_hash: str) -> da.Base:
        return da.Base(
            record_id=self._next_id(Node.DRAFT_APPROVAL),
            site_id=self.s.site_id,
            day=self.day,
            trigger=trigger,
            as_of=at,
            snapshot_hash=snapshot_hash,
            versions=self._versions(self.s.approval.version),
        )

    def _push(self, key: tuple, item) -> None:
        self._seq += 1
        heapq.heappush(self._queue, (key, self._seq, item))

    def _gate(self) -> dt.datetime:
        return cal.gate_closure_utc(self.day, self.s.release.da_gate_local)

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
                self._exception(at, trigger)
            return
        snap = self.snapshot(at)
        ctx = fr.Context(
            record_id=self._next_id(Node.FORECAST_READINESS),
            trigger=trigger,
            at_deadline=at_deadline,
            snapshot=snap,
            prior=prior,
            rules=self.s.readiness,
            respond_by=self._respond_by(at),
            versions=self._versions(self.s.readiness.version),
        )
        rec = fr.decide(ctx)
        if rec is None:
            self.counter[Node.FORECAST_READINESS.value] -= 1
            self._note(at, trigger, "no_decision", node=Node.FORECAST_READINESS.value)
            return
        self._append(rec, snap)
        if rec.choice in fr.FINAL:
            self._draft(at, f"record:{rec.record_id}")

    def _limits(self, snap: Snapshot) -> tuple[Limits, tuple]:
        day = self.day
        res = snap.content.forecast.resolution
        dt_h = cal.RESOLUTION_HOURS[res]
        starts = [cal.from_ms(int(t)) for t in cal.day_index(day, dt_h).astype("int64")]
        return limits_from_snapshot(
            snap.content, starts, dt_h, self.s.forms, self.battery.p_max_mw, self.battery.e_max_mwh
        )

    def _solve(self, snap: Snapshot, source: str | None) -> tuple[SolveResult, tuple, Limits, tuple]:
        """Solve on `snap` with the limits it imposes and validate the plan; (result, checks, limits, issues)."""
        limits, issues = self._limits(snap)
        if source is None:
            return SolveResult("no_forecast", detail="no forecast passes its checks"), (), limits, issues
        res = solve_plan(snap.content, source, self.battery, self.s.solver, limits)
        checks = self._validate(res.plan, snap).checks if res.ok else ()
        return res, checks, limits, issues

    def _validate(self, plan: Plan, snap: Snapshot, check_forecast: bool = True):
        return validate_plan(
            plan,
            snap.content,
            self.battery_dict,
            self.s.validator,
            self.s.solver.day_end,
            check_forecast=check_forecast,
            form_roles=self.s.forms.limit_roles,
        )

    def _new_draft(self, base: da.Base, plan: Plan, snap: Snapshot, checks: tuple, readiness_id: str | None) -> None:
        n = len(self.drafts) + 1
        draft = da.Draft(
            draft_id=f"{self.s.site_id}:{self.day}:draft:{n:02d}",
            record_id=base.record_id,
            plan=plan,
            snapshot_hash=snap.sha256,
            role=Role(self.s.approval.approver_roles[0]),
            expires_at=self._gate(),
        )
        self._append(da.queue(base, draft, checks, readiness_id), snap, plan)
        self.drafts[draft.draft_id] = draft
        self.current, self.no_draft_reason = draft, None

    def _draft(self, at: dt.datetime, trigger: str) -> None:
        """Solve, validate and queue a draft once readiness is final and the reserves are released."""
        readiness = self._latest(Node.FORECAST_READINESS)
        if readiness is None or readiness.choice not in fr.FINAL:
            return
        if self.current is not None:  # later changes are the pre-gate exception node's
            self._note(at, trigger, "draft_exists", draft=self.current.draft_id)
            return
        snap = self.snapshot(at)
        # the forecast the readiness checks accept now: a revision processed since the readiness decision counts
        res, checks, _, _ = self._solve(snap, self._source(snap))
        if res.status == "reserves_pending":
            self._note(at, trigger, "awaiting_reserves")
            return
        base = self._base(trigger, at, snap.sha256)
        if res.ok and all(c.passed for c in checks):
            self._new_draft(base, res.plan, snap, checks, readiness.record_id)
        else:
            rec = da.block(
                base,
                res.status,
                res.detail,
                res.plan,
                checks,
                readiness.record_id,
                Role(self.s.approval.escalation_owner),
                self._respond_by(at),
            )
            self._append(rec, snap, res.plan)
            self.no_draft_reason = "DRAFT_BLOCKED"

    def _source(self, snap: Snapshot) -> str | None:
        """The forecast the readiness checks accept now: XGB if it passes them, else complete seasonal naive."""
        if all(c.passed for c in fr.xgb_checks(snap, self.s.readiness)):
            return "xgb"
        return "naive" if forecast_prices(snap.content, "naive") is not None else None

    def _exception(self, at: dt.datetime, trigger: str) -> None:
        """Pre-gate exception node: a change after readiness is final."""
        readiness = self._latest(Node.FORECAST_READINESS)
        if readiness is None or readiness.choice not in fr.FINAL:
            self._note(at, trigger, "deferred", note="picked up when readiness is final and the day is drafted")
            return
        snap = self.snapshot(at)
        d = self.current
        limits, issues = self._limits(snap)
        if d is None and not issues:
            if self.no_draft_reason is None:  # nothing drafted yet: the first solve sees the change
                self._note(at, trigger, "deferred", note="no draft yet; the first solve applies it")
            else:
                self._draft(at, trigger)  # after a block or a withdrawal, try again with the new facts
            return
        source = self._source(snap)
        res, cand_checks, _, _ = self._solve(snap, source) if d is not None else (SolveResult("error"), (), None, ())
        if res.status == "reserves_pending":
            self._note(at, trigger, "deferred", note="reserve results not released")
            return
        free = None
        if res.ok and limits.sources:
            f = solve_plan(snap.content, source, self.battery, self.s.solver, Limits())
            free = f.plan.objective_da_eur if f.ok else None
        keep_checks: tuple = ()
        keep_value = None
        if d is not None:
            keep_checks = self._validate(d.plan, snap, check_forecast=False).checks
            if res.ok:
                keep_value = _value(d.plan, res.plan, self.battery.c_deg_eur_per_mwh)
        rid = self._next_id(Node.PRE_GATE_EXCEPTION)
        x = pge.Inputs(
            record_id=rid,
            site_id=self.s.site_id,
            day=self.day,
            trigger=trigger,
            as_of=at,
            snapshot_hash=snap.sha256,
            versions=self._versions(self.s.exception.version),
            current_draft_id=d.draft_id if d else None,
            current_status=d.status if d else None,
            current_plan=d.plan if d else None,
            keep_checks=keep_checks,
            keep_value_eur=keep_value,
            candidate_status=res.status,
            candidate_detail=res.detail,
            candidate=res.plan,
            candidate_checks=cand_checks,
            free_objective_eur=free,
            limit_sources=limits.sources,
            issues=tuple((i.event_id, i.reason, i.detail) for i in issues),
            min_uplift_eur=self.s.exception.min_uplift_eur,
            owner=Role(self.s.exception.escalation_owner),
            respond_by=self._respond_by(at),
            new_draft_id=f"{self.s.site_id}:{self.day}:draft:{len(self.drafts) + 1:02d}",
            expires_at=self._gate(),
        )
        out = pge.decide(x)
        self._append(out.record, snap, out.queue_plan)
        follow = f"record:{rid}"
        if out.queue_plan is not None and d is not None:
            self._append(
                da.supersede(self._base(follow, at, d.snapshot_hash), d, x.new_draft_id),
                self.snapshots[d.snapshot_hash],
                d.plan,
            )
            d.status = "superseded"
            checks = keep_checks if out.queue_plan is d.plan else cand_checks
            self._new_draft(self._base(follow, at, snap.sha256), out.queue_plan, snap, checks, readiness.record_id)
        elif out.withdraw and d is not None:
            self._append(
                da.withdraw(self._base(follow, at, d.snapshot_hash), d, rid), self.snapshots[d.snapshot_hash], d.plan
            )
            d.status = "withdrawn"
            self.current, self.no_draft_reason = None, "DRAFT_WITHDRAWN"
        if d is None and self.no_draft_reason is not None:
            self._draft(at, follow)

    def _triage(self, e: Event) -> None:
        """Notice triage; an adoption becomes a site limit (source notice_triage) and reaches the exception node."""
        p = e.payload
        assert isinstance(p, OutageNoticePayload)
        at = e.available_at
        pre = nt.precheck(p, e.retracted, cal.day_start_utc(self.day), cal.day_end_utc(self.day))
        answer = None if pre.choice is not None else self.classifier.classify(p)
        key = (NOTICE_LIMIT_SOURCE, e.dedupe_key)
        prior = {x.fact_key: x for x in self.store.visible(at)}.get(key)
        snap = self.snapshot(at)
        rid = self._next_id(Node.NOTICE_TRIAGE)
        x = nt.Inputs(
            record_id=rid,
            site_id=self.s.site_id,
            day=self.day,
            trigger=f"event:{e.event_id}",
            as_of=at,
            snapshot_hash=snap.sha256,
            versions=Versions(
                copilot=__version__,
                bess_commit=self.s.bess_commit,
                rules=self.s.notices.version,
                model=answer.model if answer else None,
            ),
            event_id=e.event_id,
            notice=p,
            retracted=e.retracted,
            pre=pre,
            answer=answer,
            rated_mw=self.battery.p_max_mw,
            foreign_eic=p.asset_eic is not None and p.asset_eic not in self.s.notices.site.eic,
            own_eic=p.asset_eic in self.s.notices.site.eic,
            prior_adoption=prior.event_id if prior else None,
            owner=Role(self.s.notices.escalation_owner),
            respond_by=self._respond_by(at),
        )
        out = nt.decide(x)
        self._append(out.record, snap)
        if answer is not None and answer.method != "rules":
            self._note(
                at,
                e.event_id,
                "classified",
                method=answer.method,
                label=answer.label,
                recorded=answer.recorded,
                latency_s=answer.latency_s,
                request=answer.request_sha256,
            )
        if out.record.choice == nt.ESCALATE:
            o = esc.Open(
                record_id=rid,
                last=rid,
                node=Node.NOTICE_TRIAGE,
                kind="notice",
                event=e,
                raised_at=at,
                owner=x.owner,
                fields=out.record.escalation.fields if out.record.escalation else ("notice.asset",),
            )
        else:
            self._close(e.fact_key, at, "decided", rid)
        if out.adopt or out.withdraw:
            self._put_limit(*self._notice_limit(e, rid, at, out.withdraw), rid, at)
        if out.record.choice == nt.ESCALATE:
            self._track(o, at)

    def _notice_limit(self, e: Event, rid: str, at: dt.datetime, withdraw: bool) -> tuple[Event, Event | None]:
        """The site limit a notice puts in force (source notice_triage), or the withdrawal of the one in force."""
        p = e.payload
        assert isinstance(p, OutageNoticePayload)
        key = (NOTICE_LIMIT_SOURCE, e.dedupe_key)
        prior = {x.fact_key: x for x in self.store.visible(at)}.get(key)
        src_ev = prior if withdraw else None
        limit = Event(
            source=NOTICE_LIMIT_SOURCE,
            dedupe_key=e.dedupe_key,
            version=max((v.version for v in self.store.versions(key)), default=0) + 1,
            asset_id=self.s.site_id,
            available_at=at,
            effective_at=src_ev.effective_at if src_ev else p.event_start,
            effective_until=src_ev.effective_until if src_ev else p.event_stop,
            retracted=withdraw,
            payload=src_ev.payload
            if src_ev
            else AssetStatusPayload(available_mw=p.available_mw, reason=f"notice {e.event_id} adopted by {rid}"),
        )
        return limit, prior

    def _put_limit(self, limit: Event, prior: Event | None, rid: str, at: dt.datetime) -> None:
        self.store.add(limit)
        self._seen(limit, "withdrawn" if limit.retracted else "adopted", record=rid)
        if self._concerns_day(limit, prior):
            self._exception(at, f"record:{rid}")
        else:
            self._note(at, limit.event_id, "not_for_this_day")

    # ----------------------------------------------------------------- escalations nobody answers

    def _fallback_at(self) -> dt.datetime:
        return cal.gate_closure_utc(self.day, self.s.escalations.fallback_local)

    def _second_owner(self, owner: Role) -> Role:
        return Role(next((r for r in self.s.escalations.follow_up_roles if r != owner.value), owner.value))

    def _ctx(self, o: esc.Open, at: dt.datetime, trigger: str, snap: Snapshot) -> esc.Ctx:
        versions = Versions(copilot=__version__, bess_commit=self.s.bess_commit, rules=self.s.escalations.version)
        return esc.Ctx(self._next_id(o.node), self.s.site_id, self.day, trigger, at, snap.sha256, versions)

    def _chain(self, o: esc.Open, rec: DecisionRecord, snap: Snapshot) -> None:
        self._append(rec, snap)
        o.last = rec.record_id

    def _track(self, o: esc.Open, at: dt.datetime) -> None:
        """A new escalation; it replaces an open one on an older version of the same item. Raised after the fallback
        time, it falls back at once: there is no time left to wait for an answer."""
        self._close(o.event.fact_key, at, "replaced", o.record_id)
        self.open[o.record_id] = o
        if self.s.escalations.enabled and at >= self._fallback_at():
            self._fallback(o, at, f"record:{o.record_id}", late=True)

    def _close(self, fact_key: tuple, at: dt.datetime, why: str, by: str) -> None:
        for k, o in list(self.open.items()):
            if o.event.fact_key == fact_key:
                del self.open[k]
                self._note(at, k, "escalation_closed", why=why, by=by)

    def _follow_up(self, at: dt.datetime) -> None:
        trigger = f"clock:{ESCALATION_FOLLOW_UP}"
        todo = [o for o in self.open.values() if not o.followed_up and o.fallback is None]
        if not todo:
            return
        snap = self.snapshot(at)
        for o in todo:
            rec = esc.follow_up(self._ctx(o, at, trigger, snap), o, self._second_owner(o.owner), self._fallback_at())
            self._chain(o, rec, snap)
            o.followed_up = True

    def _fallback_all(self, at: dt.datetime) -> None:
        for o in [o for o in self.open.values() if o.fallback is None]:
            self._fallback(o, at, f"clock:{ESCALATION_FALLBACK}", late=False)

    def _fallback(self, o: esc.Open, at: dt.datetime, trigger: str, late: bool) -> None:
        snap = self.snapshot(at)
        if o.kind == "notice":
            outcome = esc.notice_fallback(o, tuple(self.s.notices.site.eic), self.battery.p_max_mw)
        else:
            outcome = esc.form_fallback(o, self.s.site_id, tuple(self.s.forms.limit_roles))
        o.fallback = outcome
        owner = self._second_owner(o.owner) if o.followed_up else o.owner
        gate = self._gate()
        ctx = self._ctx(o, at, trigger, snap)
        if outcome != "applied":
            self._chain(o, esc.fallback(ctx, o, outcome, owner, gate, late, None), snap)
            return
        if o.kind == "notice":
            limit, prior = self._notice_limit(o.event, ctx.record_id, at, withdraw=False)
            self._chain(o, esc.fallback(ctx, o, outcome, owner, gate, late, limit.event_id), snap)
            o.limit = limit
            self._put_limit(limit, prior, ctx.record_id, at)
            return
        src = o.event
        form = src.payload
        assert isinstance(form, PolicyForm)
        version = max(v.version for v in self.store.versions(src.fact_key)) + 1
        form = form.model_copy(update={"version": version, "note": None, "submitted_at": at})
        new = Event(
            source=src.source,
            dedupe_key=src.dedupe_key,
            version=version,
            asset_id=src.asset_id,
            available_at=at,
            effective_at=form.effective_from,
            effective_until=form.effective_until,
            payload=form,
        )
        self._chain(o, esc.fallback(ctx, o, outcome, owner, gate, late, new.event_id), snap)
        self.store.add(new)
        self._seen(new, "applied_as_submitted", record=ctx.record_id)
        if self._concerns_day(new, src):
            self._exception(at, f"record:{ctx.record_id}")

    def _answer(self, e: Event) -> None:
        """A human answers a notice escalation: adopt (the notice's own limit) or ignore (withdraw its limit)."""
        p = e.payload
        assert isinstance(p, EscalationAnswerPayload)
        at = e.available_at
        notices = [o for o in self.open.values() if o.kind == "notice"]
        if p.record_id == f"{self.s.site_id}:{self.day}:notice_triage:{PENDING}":
            o = notices[-1] if notices else None
        else:
            o = next((x for x in notices if p.record_id in (x.record_id, x.last)), None)
        if o is None:
            self._note(at, e.event_id, "nothing_pending", note="no open notice escalation to answer")
            return
        self._note(at, e.event_id, "resolved", escalation=o.record_id)
        snap = self.snapshot(at)
        ctx = self._ctx(o, at, f"event:{e.event_id}", snap)
        n = o.event.payload
        assert isinstance(n, OutageNoticePayload)
        complete = None not in (n.available_mw, n.event_start, n.event_stop)
        if p.role.value not in self.s.forms.limit_roles:
            self._chain(o, esc.answer(ctx, o, esc.REFUSED, "ROLE_NOT_ALLOWED", p.role, e.event_id, None), snap)
            return
        if p.answer == "adopt" and not complete:
            self._chain(o, esc.answer(ctx, o, esc.REFUSED, "MISSING_FIELDS", p.role, e.event_id, None), snap)
            return
        key = (NOTICE_LIMIT_SOURCE, o.event.dedupe_key)
        in_force = {x.fact_key: x for x in self.store.visible(at)}.get(key)
        del self.open[o.record_id]
        if p.answer == "adopt":
            if in_force is not None and o.limit is not None and in_force.event_id == o.limit.event_id:
                effect, put = "The limit applied by the fallback stays in force.", False
            elif n.available_mw >= self.battery.p_max_mw:  # type: ignore[operator]
                effect, put = "The notice leaves the rated power available: no limit.", False
            else:
                effect, put = "The notice's own limit is put in force.", True
            self._chain(o, esc.answer(ctx, o, esc.ADOPT, esc.ANSWERED, p.role, e.event_id, effect), snap)
            if put:
                self._put_limit(*self._notice_limit(o.event, ctx.record_id, at, withdraw=False), ctx.record_id, at)
            return
        effect = f"The limit {in_force.event_id} from this notice is withdrawn." if in_force else None
        self._chain(o, esc.answer(ctx, o, esc.IGNORE, esc.ANSWERED, p.role, e.event_id, effect), snap)
        if in_force is not None:
            self._put_limit(*self._notice_limit(o.event, ctx.record_id, at, withdraw=True), ctx.record_id, at)

    def _open_rows(self, snap: Snapshot) -> list[dict]:
        """The escalations still unanswered at the gate, and forms held for a reason no human was asked about
        (escalation_fallback/1 only; switched off, the gate record is as before)."""
        if not self.s.escalations.enabled:
            return []
        rows = [
            {
                "record_id": o.record_id,
                "kind": o.kind,
                "item": o.event.event_id,
                "fallback": o.fallback or "not_reached",
            }
            for o in self.open.values()
        ]
        tracked = {o.event.event_id for o in self.open.values()}
        for i in self._limits(snap)[1]:
            if i.event_id not in tracked:
                fb = "no_value" if i.reason == "FORM_BASIS_UNSUPPORTED" else "not_authorised"
                rows.append({"record_id": None, "kind": "form_issue", "item": i.event_id, "fallback": fb})
        return rows

    def _intake(self, e: Event) -> None:
        """Form intake: read the note; a proposal waits for a human to confirm it."""
        p = e.payload
        assert isinstance(p, PolicyForm)
        at = e.available_at
        ans = self.note_reader.read(p, self.day)
        snap = self.snapshot(at)
        pid = f"{self.s.site_id}:{self.day}:proposal:{len(self.proposals) + 1:02d}"
        rid = self._next_id(Node.FORM_INTAKE)
        out = fi.decide(
            fi.Inputs(
                record_id=rid,
                site_id=self.s.site_id,
                day=self.day,
                trigger=f"event:{e.event_id}",
                as_of=at,
                snapshot_hash=snap.sha256,
                versions=Versions(
                    copilot=__version__,
                    bess_commit=self.s.bess_commit,
                    rules=self.s.forms.intake_version,
                    model=ans.model,
                ),
                form_event_id=e.event_id,
                form=p,
                answer=ans,
                rated_mw=self.battery.p_max_mw,
                e_max_mwh=self.battery.e_max_mwh,
                proposal_id=pid,
                owner=Role(self.s.forms.escalation_owner),
                respond_by=self._respond_by(at),
                confirm_roles=tuple(self.s.forms.limit_roles),
            )
        )
        self._append(out.record, snap)
        if ans.method != "rules":
            self._note(
                at,
                e.event_id,
                "note_read",
                method=ans.method,
                answer=ans.action,
                recorded=ans.recorded,
                latency_s=ans.latency_s,
                request=ans.request_sha256,
            )
        if out.new_form is not None:
            self.proposals[pid] = {"event": e, "form": out.new_form, "record": rid, "status": "open"}
        # the form is held until a human confirms a proposal or answers the escalation
        o = esc.Open(
            record_id=rid,
            last=rid,
            node=Node.FORM_INTAKE,
            kind="form",
            event=e,
            raised_at=at,
            owner=Role(self.s.forms.escalation_owner),
            fields=("form.note",),
            proposal_id=pid if out.new_form is not None else None,
        )
        self._track(o, at)

    def _review(self, e: Event) -> None:
        """A human confirms or rejects a note proposal; a confirmation applies it as a new form version."""
        p = e.payload
        assert isinstance(p, FormReviewPayload)
        at = e.available_at
        pid = p.proposal_id
        if pid == f"{self.s.site_id}:{self.day}:proposal:{PENDING}":
            open_ = [k for k, v in self.proposals.items() if v["status"] == "open"]
            if not open_:
                self._note(at, e.event_id, "nothing_pending", note="no open proposal to review")
                return
            pid = open_[-1]
            self._note(at, e.event_id, "resolved", proposal=pid)
        prop = self.proposals.get(pid)
        reason = None
        if prop is None:
            reason = "UNKNOWN_PROPOSAL"
        elif prop["status"] == "stale":
            reason = "PROPOSAL_STALE"
        elif prop["status"] != "open":
            reason = "ALREADY_DECIDED"
        elif p.role.value not in self.s.forms.limit_roles:
            reason = "ROLE_NOT_ALLOWED"
        snap = self.snapshot(at)
        common = dict(
            record_id=self._next_id(Node.FORM_INTAKE),
            site_id=self.s.site_id,
            day=self.day,
            trigger=f"event:{e.event_id}",
            as_of=at,
            snapshot_hash=snap.sha256,
            versions=self._versions(self.s.forms.intake_version),
            proposal_id=pid,
            role=p.role,
            prior_record_id=prop["record"] if prop else None,
        )
        if reason is not None:
            self._append(fi.review_record(choice=fi.REFUSED, reason=reason, new_event_id=None, **common), snap)
            return
        if p.action == "reject":
            prop["status"] = "rejected"
            self._append(
                fi.review_record(choice=fi.REJECTED, reason="REJECTED_BY_HUMAN", new_event_id=None, **common), snap
            )
            return
        src_e = prop["event"]
        version = max(v.version for v in self.store.versions(src_e.fact_key)) + 1
        form = prop["form"].model_copy(update={"version": version, "submitted_at": at, "submitted_by": p.role})
        new = Event(
            source=src_e.source,
            dedupe_key=src_e.dedupe_key,
            version=version,
            asset_id=src_e.asset_id,
            available_at=at,
            effective_at=form.effective_from,
            effective_until=form.effective_until,
            payload=form,
        )
        self.store.add(new)
        prop["status"] = "confirmed"
        self._seen(new, "confirmed_from_note", proposal=pid)
        rec = fi.review_record(choice=fi.CONFIRMED, reason="CONFIRMED_BY_HUMAN", new_event_id=new.event_id, **common)
        self._append(rec, snap)
        self._close(src_e.fact_key, at, "confirmed", rec.record_id)
        if self._concerns_day(new, src_e):
            self._exception(at, f"event:{new.event_id}")

    def _approval(self, e: Event) -> None:
        p = e.payload
        assert isinstance(p, ApprovalActionPayload)
        at, d = e.available_at, self.drafts.get(p.draft_id)
        if e.retracted:
            self._note(at, e.event_id, "ignored", note="a retracted approval action changes nothing; reject instead")
            return
        if p.draft_id == draft_id(self.s.site_id, self.day, PENDING):
            # "the draft in the queue": resolved now; with nothing pending the human has nothing to act on
            if self.current is None or self.current.status != "pending":
                self._note(at, e.event_id, "nothing_pending", note="no pending draft to act on")
                return
            d = self.current
            p = p.model_copy(update={"draft_id": d.draft_id})
            self._note(at, e.event_id, "resolved", draft=d.draft_id)
        refusal = None
        if d is None:
            refusal = ("UNKNOWN_DRAFT", "no such draft")
        elif d.status == "superseded":
            refusal = ("DRAFT_SUPERSEDED", "the draft was replaced by a newer one")
        elif d.status == "withdrawn":
            refusal = ("DRAFT_WITHDRAWN", "the draft was withdrawn as no longer valid")
        elif d.status != "pending":
            refusal = ("ALREADY_DECIDED", f"the draft is already {d.status}")
        elif p.role.value not in self.s.approval.approver_roles:
            refusal = ("ROLE_NOT_ALLOWED", f"a {p.role.value} may not decide drafts")
        elif p.plan_hash is not None and p.plan_hash != d.plan.sha256:
            refusal = ("PLAN_HASH_MISMATCH", "the action names another plan than the draft's")
        elif p.snapshot_hash is not None and p.snapshot_hash != d.snapshot_hash:
            refusal = ("SNAPSHOT_MISMATCH", "the action names another snapshot than the draft's")
        if refusal is not None:
            snap = self.snapshots[d.snapshot_hash] if d else self.snapshot(at)
            base = self._base(f"event:{e.event_id}", at, snap.sha256)
            self._append(da.refuse(base, p.draft_id, d, e.event_id, *refusal), snap, d.plan if d else None)
            return
        snap = self.snapshots[d.snapshot_hash]
        base = self._base(f"event:{e.event_id}", at, d.snapshot_hash)
        approve = p.action == "approve"
        rec = da.action(base, d, e.event_id, approve, p.role)
        self._append(rec, snap, d.plan)
        d.status, d.decided_record = ("approved" if approve else "rejected"), rec.record_id

    def _remind(self, at: dt.datetime) -> None:
        d = self.current
        if d is None or d.status != "pending":
            self._note(
                at,
                f"clock:{APPROVAL_REMINDER}",
                "no_pending_draft",
                draft=d.draft_id if d else None,
                status=d.status if d else None,
            )
            return
        base = self._base(f"clock:{APPROVAL_REMINDER}", at, d.snapshot_hash)
        self._append(da.remind(base, d), self.snapshots[d.snapshot_hash], d.plan)

    def _freeze(self, at: dt.datetime) -> None:
        snap = self.snapshot(at)
        trigger = f"clock:{GATE_FREEZE}"
        readiness = self._latest(Node.FORECAST_READINESS)
        rows = self._open_rows(snap)
        d = self.current
        if d is not None and d.status == "pending":
            self._append(
                da.expire(self._base(trigger, at, d.snapshot_hash), d), self.snapshots[d.snapshot_hash], d.plan
            )
            d.status = "expired"
        checks: tuple = ()
        if d is not None and d.status == "approved":
            val = validate_plan(
                d.plan, snap.content, self.battery_dict, self.s.validator, self.s.solver.day_end, check_forecast=False
            )
            checks = val.checks
            if val.passed:
                rec = esc.name_open_at_gate(da.freeze(self._base(trigger, at, snap.sha256), d, checks), rows)
                self._append(rec, snap, d.plan)
                self._gate_done(rec, d.plan)
                return
            reason = "APPROVED_PLAN_INVALID_AT_GATE"
        elif d is not None:
            reason = {"expired": "DRAFT_NOT_APPROVED", "rejected": "DRAFT_REJECTED"}[d.status]
        else:
            reason = self.no_draft_reason or "NO_DRAFT"
        rec = esc.name_open_at_gate(da.no_bid(self._base(trigger, at, snap.sha256), reason, d, readiness, checks), rows)
        self._append(rec, snap, d.plan if d else None)
        self._gate_done(rec, None)

    def _gate_done(self, rec: DecisionRecord, plan: Plan | None) -> None:
        """The day is frozen; the simulated exchange and settlement agent now answer the frozen bid."""
        self.frozen, self.gate_record, self.gate_plan = True, rec, plan
        if self.until != "settlement":
            return
        da_spec, st_spec = self.world_specs
        p_vl = self.battery.p_max_mw / self.s.validator.fcr_power_factor
        for e in (
            world.da_result_event(self.day, da_spec, plan, self.src, self.s.site_id),
            world.settlement_event(self.day, st_spec, da_spec, plan, self.src, p_vl, self.s.site_id),
        ):
            if e is not None:
                if e.available_at < rec.as_of:
                    raise ValueError(f"{e.event_id} would be available before the gate")
                self._push((*processing_key(e), sha256_obj(e)), e)
                self._note(rec.as_of, e.event_id, "scheduled_by_simulator", available_at=e.available_at)

    # ----------------------------------------------------------------- reconciliation

    def _reconcile(self, stage: str, at: dt.datetime, trigger: str) -> None:
        g = self.gate_record
        assert g is not None
        fcr_rel = self._releases(at).get("fcr")
        snap = build_late_snapshot(
            site_id=self.s.site_id,
            day=self.day,
            as_of=at,
            stage=stage,
            gate=rc.GateRef(
                record_id=g.record_id,
                choice=g.choice,  # type: ignore[arg-type]
                plan_hash=g.plan_hash if self.gate_plan is not None else None,  # NO_BID: nothing was bid
            ),
            plan=self.gate_plan,
            src=self.src,
            events=self.store,
            publication_local=self.s.release.da_publication_local,
            fcr_released=fcr_rel,
            p_vl_mw=self.battery.p_max_mw / self.s.validator.fcr_power_factor,
            bess_commit=self.s.bess_commit,
            settings_sha256=self.settings_sha,
        )
        r = self.s.reconciliation
        rec = rc.decide(
            rc.Inputs(
                record_id=self._next_id(Node.RECONCILIATION),
                trigger=trigger,
                snapshot=snap,
                versions=self._versions(r.version),
                rules=r,
                owner=Role(r.escalation_owner),
                respond_by=at + dt.timedelta(days=1),
            )
        )
        self._append(rec, snap, self.gate_plan)  # type: ignore[arg-type]

    # ----------------------------------------------------------------- loop

    def _event(self, e: Event) -> None:
        at, item = e.available_at, e.event_id
        if self.frozen:
            if e.kind in (EventKind.DA_RESULT, EventKind.SETTLEMENT) and e.asset_id in (None, self.s.site_id):
                if e.payload.delivery_day != self.day:  # type: ignore[union-attr]
                    self._seen(e, "not_for_this_day")
                    return
                try:
                    added = self.store.add(e)
                except EventConflict as err:
                    self._seen(e, "conflict_rejected", detail=str(err))
                    return
                if not added:
                    self._seen(e, "duplicate_dropped")
                    return
                self._seen(e, "new")
                stage = "da_result" if e.kind == EventKind.DA_RESULT else "settlement"
                self._reconcile(stage, e.available_at, f"event:{e.event_id}")
                return
            self._seen(e, "after_gate", note="seen after the gate: no pre-gate decision changes")
            return
        if e.kind in (EventKind.DA_RESULT, EventKind.SETTLEMENT):
            self._seen(e, "ignored", note="results before the gate are not possible; dropped")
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
            if after is not None and e.payload.delivery_day == self.day:  # type: ignore[union-attr]
                self._draft(at, f"event:{item}")
        elif e.kind == EventKind.APPROVAL_ACTION:
            self._seen(e, change)
            self._approval(e)
        elif e.kind == EventKind.FORM_REVIEW:
            self._seen(e, change)
            self._review(e)
        elif e.kind == EventKind.ESCALATION_ANSWER:
            self._seen(e, change)
            self._answer(e)
        elif e.kind in (EventKind.ASSET_STATUS, EventKind.POLICY_FORM):
            self._seen(e, change)
            if e.kind == EventKind.POLICY_FORM:
                self._close(e.fact_key, at, "revised", e.event_id)
                for prop in self.proposals.values():
                    if prop["event"].fact_key == e.fact_key and prop["status"] == "open":
                        prop["status"] = "stale"  # the operator revised the form after the proposal
            if self._concerns_day(e, before):
                p = e.payload
                if e.kind == EventKind.POLICY_FORM and not e.retracted and p.note and p.asset_id == self.s.site_id:  # type: ignore[union-attr]
                    self._intake(e)
                self._exception(at, f"event:{item}")
            else:
                self._note(at, item, "not_for_this_day")
        elif e.kind == EventKind.OUTAGE_NOTICE:
            self._seen(e, change)
            self._triage(e)
        else:
            self._seen(e, change)

    def _concerns_day(self, e: Event, before: Event | None) -> bool:
        """The fact (or the version it replaces) limits a slot of D."""
        start, end = cal.day_start_utc(self.day), cal.day_end_utc(self.day)

        def hits(x: Event | None) -> bool:
            if x is None:
                return False
            p = x.payload
            a, b = (
                (p.effective_from, p.effective_until)
                if x.kind == EventKind.POLICY_FORM
                else (x.effective_at, x.effective_until)
            )
            return a < end and (b is None or b > start)

        return hits(e) or hits(before)

    def _deadline(self) -> dt.datetime:
        return cal.gate_closure_utc(self.day, self.s.clock.forecast_deadline_local)

    def _tick(self, t: Tick) -> None:
        if t.name == FORECAST_DEADLINE:
            self._readiness(t.at, f"clock:{t.name}", at_deadline=True)
        elif t.name == APPROVAL_REMINDER:
            self._remind(t.at)
        elif t.name == GATE_FREEZE:
            self._freeze(t.at)
        elif t.name == ESCALATION_FOLLOW_UP:
            self._follow_up(t.at)
        elif t.name == ESCALATION_FALLBACK:
            self._fallback_all(t.at)
        elif t.name in (DA_RESULT_DEADLINE, SETTLEMENT_DEADLINE):
            stage = "da_result" if t.name == DA_RESULT_DEADLINE else "settlement"
            kind = EventKind.DA_RESULT if stage == "da_result" else EventKind.SETTLEMENT
            if self.gate_record is None:
                self._note(t.at, f"clock:{t.name}", "no_gate_record")
            elif any(e.kind == kind for e in self.store.visible(t.at, asset_id=self.s.site_id)):
                self._note(t.at, f"clock:{t.name}", "already_reconciled")
            else:
                self._reconcile(stage, t.at, f"clock:{t.name}")

    def run(self, events: list[Event]) -> ReplayResult:
        # Copies of one event version delivered at the same instant with different content: the order between
        # them is arbitrary, so neither is applied (a conflicting copy arriving later loses to the earlier one).
        groups: dict[tuple, set[str]] = {}
        for e in events:
            if e.asset_id in (None, self.s.site_id):  # other sites' events never interact with ours
                groups.setdefault((e.event_id, e.available_at), set()).add(sha256_obj(e))
        self.rejected = {key for key, hashes in groups.items() if len(hashes) > 1}
        for t in clock_ticks(self.day, self.s, self.until):
            self._push(t.key(), t)
        # sha256 breaks ties between copies with identical keys, so the order never depends on the script
        for e in events:
            self._push((*processing_key(e), sha256_obj(e)), e)
        while self._queue:
            _, _, it = heapq.heappop(self._queue)
            if isinstance(it, Tick):
                self._tick(it)
            elif self.until == "gate" and self.frozen:
                self._seen(it, "after_gate", note="replay stopped at the gate")
            else:
                self._event(it)
        if self.out_dir:
            for name, rows in (("trace.jsonl", self.trace), ("events.jsonl", self.event_log)):
                with open(self.out_dir / name, "w", encoding="utf-8") as f:
                    for row in rows:
                        f.write(canonical_json(row) + "\n")
        return ReplayResult(records=self.records, trace=self.trace, snapshots=self.snapshots, plans=self.plans)


def _value(kept: Plan, cand: Plan, c_deg: float) -> float:
    """The kept schedule valued on the candidate's forecast prices (same slots), as the solver's objective."""
    total = 0.0
    for k, c in zip(kept.slots, cand.slots, strict=True):
        total += c.price_forecast_eur_mwh * (k.p_dis_mw - k.p_ch_mw) * kept.dt_h - c_deg * k.p_dis_mw * kept.dt_h
    return total


def replay_day(
    day: dt.date,
    settings: SiteSettings,
    src: Sources,
    events: list[Event],
    settings_sha256: str,
    out_dir: Path | None = None,
    classifier: Classifier | None = None,
    world_specs: tuple[DaResultSpec, SettlementSpec] | None = None,
    until: str = "settlement",
    note_reader=None,
) -> ReplayResult:
    """Replay `day`. until="settlement" (default) runs through the simulated DA result and settlement and their
    reconciliation; until="gate" stops after the gate-freeze record."""
    return Replay(day, settings, src, settings_sha256, out_dir, classifier, world_specs, until, note_reader).run(events)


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
    snapshot and plan against its hash."""
    out_dir = Path(out_dir)
    if not (out_dir / "decisions.jsonl").exists():
        raise RunIntegrityError(f"{out_dir} has no decision log")
    records = DecisionLog(out_dir / "decisions.jsonl").records()

    def gate_record(r: DecisionRecord) -> bool:
        return r.node == Node.DRAFT_APPROVAL and r.choice in da.GATE_CHOICES

    gates = [k for k, r in enumerate(records) if gate_record(r)]
    if len(gates) != 1 or records[gates[0]].trigger != f"clock:{GATE_FREEZE}":
        raise RunIntegrityError("the log has no single gate-freeze record (truncated or unfinished run)")
    if any(r.node != Node.RECONCILIATION for r in records[gates[0] + 1 :]):
        raise RunIntegrityError("a record other than reconciliation follows the gate-freeze record")
    if any(r.node == Node.RECONCILIATION for r in records[: gates[0]]):
        raise RunIntegrityError("a reconciliation record precedes the gate-freeze record")
    for r in records:
        path = out_dir / "snapshots" / f"{r.snapshot_hash}.json"
        if not path.exists():
            raise RunIntegrityError(f"{r.record_id} cites a missing snapshot {r.snapshot_hash}")
        text = path.read_text(encoding="utf-8")
        late = r.node == Node.RECONCILIATION
        snap = (rc.ReconSnapshot if late else Snapshot).model_validate_json(text)
        if snap.sha256 != r.snapshot_hash or snap.manifest.content_sha256 != sha256_obj(snap.content):
            raise RunIntegrityError(f"snapshot {r.snapshot_hash} does not match its hash")
        if r.plan_hash is not None:
            path = out_dir / "plans" / f"{r.plan_hash}.json"
            if not path.exists():
                raise RunIntegrityError(f"{r.record_id} cites a missing plan {r.plan_hash}")
            if Plan.model_validate_json(path.read_text(encoding="utf-8")).sha256 != r.plan_hash:
                raise RunIntegrityError(f"plan {r.plan_hash} does not match its hash")
    return records


class RunIntegrityError(RuntimeError):
    pass
