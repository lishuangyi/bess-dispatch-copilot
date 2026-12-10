"""Typed records of the duty agent: events, operator policy forms, decision records and snapshot manifests.

Every timestamp is timezone-aware and stored in UTC. Models are frozen and reject unknown fields, so a record that
validates today means the same thing when it is read back from the log.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, model_validator

SCHEMA_VERSION = "4"  # 2: escalation, forecast_issued events; 3: approval actions, draft ids, plan targets;
# 4: structured outage notices, notice triage records, DA results, settlement statements, reconciliation


def _utc(t: dt.datetime) -> dt.datetime:
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return t.astimezone(dt.UTC)


UtcDatetime = Annotated[dt.datetime, AfterValidator(_utc)]
Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:\-]+$")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- events


class EventKind(StrEnum):
    MARKET_RESULT = "market_result"
    FORECAST_ISSUED = "forecast_issued"
    ASSET_STATUS = "asset_status"
    OUTAGE_NOTICE = "outage_notice"
    POLICY_FORM = "policy_form"
    APPROVAL_ACTION = "approval_action"
    DA_RESULT = "da_result"
    SETTLEMENT = "settlement"
    FORM_REVIEW = "form_review"
    ESCALATION_ANSWER = "escalation_answer"


# Fixed processing order at one instant. Clock deadlines (not stored events, precedence -1 in the replay) come
# first, so a fact arriving exactly at a deadline is late for it. Then market facts, forecasts, the site's own
# asset status, external notices, and human input last (an operator reacting to a notice is processed after it, an
# approval after a form).
CLOCK_PRECEDENCE = -1
EVENT_PRECEDENCE = {
    EventKind.MARKET_RESULT: 0,
    EventKind.DA_RESULT: 0,
    EventKind.SETTLEMENT: 0,
    EventKind.FORECAST_ISSUED: 1,
    EventKind.ASSET_STATUS: 2,
    EventKind.OUTAGE_NOTICE: 3,
    EventKind.POLICY_FORM: 4,
    EventKind.APPROVAL_ACTION: 5,
    EventKind.FORM_REVIEW: 5,
    EventKind.ESCALATION_ANSWER: 5,
}


class OutageNoticePayload(Frozen):
    """A synthetic urgent market message about an unavailability, with field names after the public EEX Transparency
    fields. The structured fields are what a publisher filled in, possibly incomplete; `unit_name` and `remarks` are
    free text written by a third party: untrusted data, never instructions.

    The event's effective interval is [event_start, event_stop) when both are given; otherwise the scenario sets it
    from what is known, and triage treats a missing field as missing."""

    kind: Literal[EventKind.OUTAGE_NOTICE] = EventKind.OUTAGE_NOTICE
    message_id: Id
    event_status: Literal["active", "dismissed"] = "active"
    unavailability_type: Literal["planned", "unplanned"] = "planned"
    publisher: str = Field(max_length=200)
    asset_eic: str | None = Field(default=None, max_length=32)  # EIC of the affected unit or connection, if given
    asset_type: Literal["production", "consumption", "storage", "transmission"] | None = None
    unit_name: str | None = Field(default=None, max_length=200)
    bidding_zone: str | None = Field(default=None, max_length=32)
    installed_mw: float | None = Field(default=None, ge=0)
    available_mw: float | None = Field(default=None, ge=0)
    event_start: UtcDatetime | None = None
    event_stop: UtcDatetime | None = None
    remarks: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> OutageNoticePayload:
        if self.event_start is not None and self.event_stop is not None and self.event_stop <= self.event_start:
            raise ValueError("event_stop must be after event_start")
        return self


class AssetStatusPayload(Frozen):
    """The site's own EMS or SCADA reports a derate or a stored-energy window: structured and trusted, unlike
    third-party outage notices (which go through triage). The limits hold over the event's effective interval.
    `reason` is free text, shown and never interpreted."""

    kind: Literal[EventKind.ASSET_STATUS] = EventKind.ASSET_STATUS
    available_mw: float | None = Field(default=None, ge=0)
    e_min_mwh: float | None = Field(default=None, ge=0)
    e_max_mwh: float | None = Field(default=None, ge=0)
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check(self) -> AssetStatusPayload:
        if self.available_mw is None and self.e_min_mwh is None and self.e_max_mwh is None:
            raise ValueError("an asset status sets at least one limit")
        if self.e_min_mwh is not None and self.e_max_mwh is not None and self.e_min_mwh > self.e_max_mwh:
            raise ValueError("e_min_mwh exceeds e_max_mwh")
        return self


class MarketResultPayload(Frozen):
    kind: Literal[EventKind.MARKET_RESULT] = EventKind.MARKET_RESULT
    market: Literal["fcr", "afrr", "da"]
    delivery_day: dt.date
    data: dict[str, JsonValue] = Field(default_factory=dict)


class ForecastIssuedPayload(Frozen):
    """A price-forecast job finished. `run_at` is the information instant the job used (at or before the event's
    available_at). `null_slots` is a fault injected by a stress scenario: those slots come out empty. Nodes never see
    this payload; they see the resulting forecast in the snapshot."""

    kind: Literal[EventKind.FORECAST_ISSUED] = EventKind.FORECAST_ISSUED
    delivery_day: dt.date
    model: Literal["xgb"] = "xgb"
    run_at: UtcDatetime
    null_slots: tuple[Annotated[int, Field(ge=0)], ...] = ()


class Metric(StrEnum):
    AVAILABLE_POWER = "available_power"
    SOC_MIN = "soc_min"
    SOC_MAX = "soc_max"
    MAX_CYCLES = "max_cycles"


UNITS = {Metric.AVAILABLE_POWER: "MW", Metric.SOC_MIN: "MWh", Metric.SOC_MAX: "MWh", Metric.MAX_CYCLES: "cycles/day"}


class Role(StrEnum):
    OPERATOR = "operator"
    ASSET_MANAGER = "asset_manager"
    TRADER = "trader"


class PolicyForm(Frozen):
    """A structured operator input. The free-text `note` is stored and shown but never applied automatically;
    a proposed change from a note becomes a separate form only after a human confirms it."""

    kind: Literal[EventKind.POLICY_FORM] = EventKind.POLICY_FORM
    form_id: Id
    version: int = Field(ge=1)
    asset_id: Id
    metric: Metric
    basis: Literal["stored_charge", "discharge", "throughput"] | None = None
    quantity: float = Field(ge=0)
    unit: str
    effective_from: UtcDatetime
    effective_until: UtcDatetime
    submitted_at: UtcDatetime
    submitted_by: Role
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _check(self) -> PolicyForm:
        if self.unit != UNITS[self.metric]:
            raise ValueError(f"{self.metric} is given in {UNITS[self.metric]}, not {self.unit}")
        if self.effective_until <= self.effective_from:
            raise ValueError("effective_until must be after effective_from")
        if (self.metric == Metric.MAX_CYCLES) != (self.basis is not None):
            raise ValueError("basis is required for max_cycles and only for it")
        return self


class ApprovalActionPayload(Frozen):
    """A human approves or rejects a queued draft. The replay checks it against the queue: the draft must be the
    current one and still pending, the role must be allowed, and any plan or snapshot hash given must match.
    `comment` is untrusted text, stored and never interpreted."""

    kind: Literal[EventKind.APPROVAL_ACTION] = EventKind.APPROVAL_ACTION
    draft_id: Id
    action: Literal["approve", "reject"]
    role: Role
    plan_hash: Sha256 | None = None
    snapshot_hash: Sha256 | None = None
    comment: str | None = Field(default=None, max_length=500)


class FormReviewPayload(Frozen):
    """A human confirms or rejects a proposal read from a form's note. `proposal_id` may end in ":pending" (the
    proposal open when the action is processed). `comment` is untrusted text, stored and never interpreted."""

    kind: Literal[EventKind.FORM_REVIEW] = EventKind.FORM_REVIEW
    proposal_id: Id
    action: Literal["confirm", "reject"]
    role: Role
    comment: str | None = Field(default=None, max_length=500)


class EscalationAnswerPayload(Frozen):
    """A human answers an escalated notice: it limits the site (adopt) or it does not (ignore). `record_id` names the
    escalation record, or ends in ":pending" for the latest open notice escalation. `comment` is untrusted text."""

    kind: Literal[EventKind.ESCALATION_ANSWER] = EventKind.ESCALATION_ANSWER
    record_id: Id
    answer: Literal["adopt", "ignore"]
    role: Role
    comment: str | None = Field(default=None, max_length=500)


class DaAward(Frozen):
    delivery_start_utc: UtcDatetime
    net_mw: float  # awarded position: + sells (discharge), - buys (charge)
    price_eur_mwh: float  # clearing price of the slot


class DaResultPayload(Frozen):
    """The day-ahead auction result for the site's frozen bid (simulated after the gate; never seen before it)."""

    kind: Literal[EventKind.DA_RESULT] = EventKind.DA_RESULT
    delivery_day: dt.date
    resolution: Literal["hour", "quarterhour"]
    awards: tuple[DaAward, ...]


class SettledSlot(Frozen):
    delivery_start_utc: UtcDatetime
    awarded_mwh: float  # + sold, - bought
    delivered_mwh: float  # metered, same sign convention
    price_eur_mwh: float
    cash_eur: float  # + received, - paid


class ReserveLine(Frozen):
    product: Literal["fcr", "afrr_pos", "afrr_neg"]
    block: int = Field(ge=0, lt=6)
    mw: float = Field(ge=0)


class SettlementPayload(Frozen):
    """A settlement statement for D (simulated): day-ahead slots, reserve capacity lines and the capacity payments."""

    kind: Literal[EventKind.SETTLEMENT] = EventKind.SETTLEMENT
    delivery_day: dt.date
    da: tuple[SettledSlot, ...]
    reserves: tuple[ReserveLine, ...]
    fcr_eur: float
    afrr_eur: float


EventPayload = Annotated[
    OutageNoticePayload
    | MarketResultPayload
    | ForecastIssuedPayload
    | AssetStatusPayload
    | PolicyForm
    | ApprovalActionPayload
    | DaResultPayload
    | SettlementPayload
    | FormReviewPayload
    | EscalationAnswerPayload,
    Field(discriminator="kind"),
]


class Event(Frozen):
    """A fact the agent may learn. It is visible from `available_at` on; it concerns the world from `effective_at`.

    (source, dedupe_key) names one fact; `version` numbers its revisions. A higher version supersedes a lower one
    once both are available; `retracted` withdraws the fact."""

    source: Id
    dedupe_key: Id
    version: int = Field(ge=1)
    asset_id: Id | None = None
    available_at: UtcDatetime
    effective_at: UtcDatetime
    effective_until: UtcDatetime | None = None
    retracted: bool = False
    payload: EventPayload

    @property
    def kind(self) -> EventKind:
        return EventKind(self.payload.kind)

    @property
    def fact_key(self) -> tuple[str, str]:
        return (self.source, self.dedupe_key)

    @property
    def event_id(self) -> str:
        return f"{self.source}:{self.dedupe_key}:v{self.version}"

    @model_validator(mode="after")
    def _check(self) -> Event:
        if self.effective_until is not None and self.effective_until <= self.effective_at:
            raise ValueError("effective_until must be after effective_at")
        if isinstance(self.payload, ForecastIssuedPayload) and self.payload.run_at > self.available_at:
            raise ValueError("a forecast cannot be issued before the job ran")
        if isinstance(self.payload, AssetStatusPayload) and (self.effective_until is None or self.asset_id is None):
            raise ValueError("an asset status names its asset and the end of its interval")
        return self


# --------------------------------------------------------------------------- decision records


class Node(StrEnum):
    FORECAST_READINESS = "forecast_readiness"
    NOTICE_TRIAGE = "notice_triage"
    PRE_GATE_EXCEPTION = "pre_gate_exception"
    DRAFT_APPROVAL = "draft_approval"
    RECONCILIATION = "reconciliation"
    FORM_INTAKE = "form_intake"  # reading a form's note: part of form intake, not one of the five decision nodes


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


class Check(Frozen):
    name: Id
    passed: bool
    detail: str = ""


class OptionEvaluated(Frozen):
    option_id: Id
    checks: tuple[Check, ...] = ()
    objective_eur: float | None = None


class EvidenceRef(Frozen):
    """A value the decision relied on: a field path in the snapshot, optional slot, the value and its unit."""

    path: str = Field(min_length=1, max_length=256)
    slot: int | None = Field(default=None, ge=0)
    value: JsonValue = None
    unit: str | None = None


class Claim(Frozen):
    """One explanation sentence, tied to the evidence it rests on (indices into `evidence`)."""

    text: str = Field(max_length=500)
    evidence: tuple[int, ...] = ()


class Escalation(Frozen):
    """What a human must supply: the missing fields, who supplies them and by when."""

    fields: tuple[str, ...] = Field(min_length=1)
    owner: Role
    respond_by: UtcDatetime


class Approval(Frozen):
    status: ApprovalStatus
    role: Role | None = None
    expires_at: UtcDatetime | None = None
    decided_at: UtcDatetime | None = None
    plan_hash: Sha256 | None = None  # an approval binds one plan and one input snapshot
    snapshot_hash: Sha256 | None = None

    @model_validator(mode="after")
    def _check(self) -> Approval:
        if self.status != ApprovalStatus.NOT_REQUIRED and (self.role is None or self.snapshot_hash is None):
            raise ValueError("an approval needs a role and the snapshot it binds")
        if self.status in (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED) and self.decided_at is None:
            raise ValueError("an approved or rejected record needs decided_at")
        return self


class Versions(Frozen):
    copilot: str
    bess_commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    rules: str
    policy: str | None = None
    model: str | None = None


class DecisionRecord(Frozen):
    """One append-only decision. A status change is a new record naming `prior_record_id`; nothing is rewritten.
    `prev_record_hash` and `record_hash` are set by the decision log when the record is appended."""

    schema_version: Literal["4"] = SCHEMA_VERSION
    record_id: Id
    prior_record_id: Id | None = None
    draft_id: Id | None = None  # the queued draft this record creates or acts on
    node: Node
    site_id: Id
    delivery_day: dt.date
    trigger: str = Field(min_length=1, max_length=256)
    as_of: UtcDatetime
    options: tuple[OptionEvaluated, ...] = ()
    choice: str = Field(min_length=1, max_length=64)
    reason_codes: tuple[Id, ...] = ()
    escalation: Escalation | None = None
    evidence: tuple[EvidenceRef, ...] = ()
    explanation: tuple[Claim, ...] = ()
    snapshot_hash: Sha256
    plan_hash: Sha256 | None = None
    versions: Versions
    approval: Approval
    prev_record_hash: Sha256 | None = None
    record_hash: Sha256 | None = None

    @model_validator(mode="after")
    def _check(self) -> DecisionRecord:
        for c in self.explanation:
            if any(i >= len(self.evidence) for i in c.evidence):
                raise ValueError("a claim cites evidence that is not in the record")
        if self.approval.snapshot_hash not in (None, self.snapshot_hash):
            raise ValueError("the approval binds a different snapshot than the record")
        if self.approval.plan_hash not in (None, self.plan_hash):
            raise ValueError("the approval binds a different plan than the record")
        return self


# --------------------------------------------------------------------------- snapshot manifest


class InputRef(Frozen):
    """One input as the snapshot saw it: its name, the cut-off applied and a hash of the visible projection."""

    name: Id
    cutoff_utc: UtcDatetime | None = None
    released_at: UtcDatetime | None = None
    sha256: Sha256 | None = None
    detail: dict[str, Any] = Field(default_factory=dict)


class SnapshotManifest(Frozen):
    schema_version: Literal["4"] = SCHEMA_VERSION
    site_id: Id
    delivery_day: dt.date
    as_of: UtcDatetime
    stage: str
    bess_commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
    settings_sha256: Sha256
    inputs: tuple[InputRef, ...]
    events: tuple[str, ...]  # visible event ids (source:key:vN), in processing order
    content_sha256: Sha256  # hash of the snapshot content this manifest describes
