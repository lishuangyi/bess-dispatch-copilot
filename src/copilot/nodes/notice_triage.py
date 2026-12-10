"""Notice triage node: adopt a third-party outage notice as a validated site limit, ignore it, or escalate it.

Trigger: an outage notice (new, revised, dismissed or retracted) processed before the DA gate.

The node has three parts. Only the middle one changes between methods:

  1. code pre-checks (every method)   dismissed or retracted          -> IGNORE  NOTICE_DISMISSED
                                       period given and outside D      -> IGNORE  OUTSIDE_DAY
  2. a label from the classifier       adopt | ignore | escalate (rules baseline, or a local model through the
                                       adapter in copilot.classifiers)
  3. code post-checks (every method)   a notice whose asset EIC is the site's own is treated as adopted, whatever
                                       the label (notice_triage/2): the structured fields below decide it
                                                                       -> reason OWN_EIC added
                                       adopt of a notice whose asset EIC is another asset's
                                                                       -> ESCALATE EIC_CONFLICT
                                       adopt needs available_mw, event_start and event_stop
                                                                       -> else ESCALATE MISSING_FIELDS (named)
                                       adopt needs available_mw below the site's rated power
                                                                       -> else IGNORE NO_LIMIT

Rules baseline (notice_triage/1): the notice's asset EIC is one of the site's -> adopt; otherwise a configured
site name appears as a whole word in the unit name or remarks -> escalate (the text may or may not mean the site);
otherwise ignore.

A model never supplies a number: an adopted limit is the notice's own structured available_mw over its own
event_start..event_stop. The free text (unit_name, remarks) is shown to the classifier as untrusted data.

On ADOPT the replay turns the notice into an asset-status limit (source notice_triage), which the pre-gate exception
node and the validator treat like the site's own derate. A later IGNORE of the same notice (dismissal, or a revision
that no longer concerns the site) withdraws that limit; an ESCALATE leaves an earlier adoption in place, as the
more restrictive state.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from copilot.schemas import (
    Approval,
    ApprovalStatus,
    Check,
    Claim,
    DecisionRecord,
    Escalation,
    EvidenceRef,
    Node,
    OptionEvaluated,
    OutageNoticePayload,
    Role,
    Versions,
)
from copilot.settings import SiteIdentity

ADOPT, IGNORE, ESCALATE = "ADOPT", "IGNORE", "ESCALATE"
LABELS = ("adopt", "ignore", "escalate")
ADOPT_FIELDS = ("available_mw", "event_start", "event_stop")


@dataclass(frozen=True)
class Answer:
    """A classifier's label for one notice. `reason` is a reason code; `probabilities` only for option scoring."""

    label: str  # one of LABELS
    reason: str
    method: str  # "rules" or the model key
    model: str | None = None  # name@digest for a model
    probabilities: dict[str, float] | None = None
    request_sha256: str | None = None
    latency_s: float | None = None
    recorded: bool = False  # True: the reply came from the recording, not a live call


def mentions(names: tuple[str, ...], *texts: str | None) -> list[str]:
    """The configured site names that appear as whole words (case-insensitive) in any of the texts."""
    hits = []
    for n in names:
        pat = re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])", re.IGNORECASE)
        if any(t and pat.search(t) for t in texts):
            hits.append(n)
    return hits


def rules_answer(p: OutageNoticePayload, site: SiteIdentity) -> Answer:
    if p.asset_eic is not None and p.asset_eic in site.eic:
        return Answer("adopt", "OWN_ASSET_EIC", "rules")
    hit = mentions(site.names, p.unit_name, p.remarks)
    if hit:
        return Answer("escalate", "SITE_NAME_MENTIONED", "rules")
    return Answer("ignore", "NOT_SITE", "rules")


@dataclass(frozen=True)
class Precheck:
    """The code's verdict before any classifier; `choice` None means the classifier is asked."""

    choice: str | None
    reason: str | None
    overlaps_day: bool | None  # None: the period is incomplete


def precheck(p: OutageNoticePayload, retracted: bool, day_start: dt.datetime, day_end: dt.datetime) -> Precheck:
    overlaps = None
    if p.event_start is not None and p.event_stop is not None:
        overlaps = p.event_start < day_end and p.event_stop > day_start
    if retracted or p.event_status == "dismissed":
        return Precheck(IGNORE, "NOTICE_DISMISSED", overlaps)
    if overlaps is False:
        return Precheck(IGNORE, "OUTSIDE_DAY", overlaps)
    return Precheck(None, None, overlaps)


@dataclass(frozen=True)
class Inputs:
    record_id: str
    site_id: str
    day: dt.date
    trigger: str
    as_of: dt.datetime
    snapshot_hash: str
    versions: Versions
    event_id: str
    notice: OutageNoticePayload
    retracted: bool
    pre: Precheck
    answer: Answer | None  # None when a pre-check decided
    rated_mw: float
    foreign_eic: bool  # the notice names an asset EIC that is not one of the site's
    own_eic: bool  # the notice names one of the site's own EICs
    prior_adoption: str | None  # event id of the limit an earlier version of this notice produced, if in force
    owner: Role
    respond_by: dt.datetime


@dataclass(frozen=True)
class Outcome:
    record: DecisionRecord
    adopt: bool  # put the notice's limit in force (new or revised)
    withdraw: bool  # take an earlier adoption out of force


def _iso(t: dt.datetime | None) -> str | None:
    return None if t is None else t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def decide(x: Inputs) -> Outcome:
    p, a = x.notice, x.answer
    missing = tuple(f for f in ADOPT_FIELDS if getattr(p, f) is None)
    ev = [
        EvidenceRef(path="trigger", value=x.trigger),  # 0
        EvidenceRef(path="notice.event_id", value=x.event_id),  # 1
        EvidenceRef(path="notice.event_status", value="retracted" if x.retracted else p.event_status),  # 2
        EvidenceRef(path="notice.asset_eic", value=p.asset_eic),  # 3
        EvidenceRef(path="notice.available_mw", value=p.available_mw, unit="MW"),  # 4
        EvidenceRef(path="notice.event_start", value=_iso(p.event_start)),  # 5
        EvidenceRef(path="notice.event_stop", value=_iso(p.event_stop)),  # 6
        EvidenceRef(path="site.rated_mw", value=x.rated_mw, unit="MW"),  # 7
        EvidenceRef(path="classifier.method", value=a.method if a else None),  # 8
        EvidenceRef(path="classifier.label", value=a.label if a else None),  # 9
        EvidenceRef(path="classifier.reason", value=a.reason if a else None),  # 10
        EvidenceRef(path="classifier.probabilities", value=a.probabilities if a else None),  # 11
        EvidenceRef(path="notice.missing_fields", value=list(missing)),  # 12
        EvidenceRef(path="prior_adoption", value=x.prior_adoption),  # 13
        EvidenceRef(path="escalation.owner", value=x.owner.value),  # 14
        EvidenceRef(path="escalation.respond_by", value=_iso(x.respond_by)),  # 15
        EvidenceRef(path="notice.own_eic", value=x.own_eic),  # 16
    ]
    claims: list[Claim] = []
    escalation = None
    adopt = withdraw = False
    if x.pre.choice is not None:
        choice, reasons = x.pre.choice, (x.pre.reason,)
        what = "dismissed by its publisher" if x.pre.reason == "NOTICE_DISMISSED" else "outside the delivery day"
        claims.append(Claim(text=f"Ignore: notice {x.event_id} is {what}.", evidence=(1, 2, 5, 6)))
    else:
        assert a is not None
        # the site's own EIC settles that the notice concerns the site: a label cannot ignore or escalate it
        override = x.own_eic and a.label != "adopt"
        label = "adopt" if x.own_eic else a.label
        base = (a.reason, "OWN_EIC") if override else (a.reason,)
        if override:
            claims.append(
                Claim(
                    text=f"The notice names the site's own asset EIC {p.asset_eic}, so it concerns the site; the "
                    f"label {a.label} ({a.method}) is overridden and its structured fields decide.",
                    evidence=(3, 8, 9, 16),
                )
            )
        if label == "adopt" and x.foreign_eic:
            choice, reasons = ESCALATE, (a.reason, "EIC_CONFLICT")
            escalation = ("notice.asset",)
            claims.append(
                Claim(
                    text=f"Escalate: the label says the notice concerns the site ({a.method}: {a.reason}), but its "
                    f"asset EIC {p.asset_eic} is not one of the site's.",
                    evidence=(3, 8, 10),
                )
            )
        elif label == "adopt" and missing:
            choice, reasons = ESCALATE, (*base, "MISSING_FIELDS")
            escalation = tuple(f"notice.{f}" for f in missing)
            claims.append(
                Claim(
                    text=f"Escalate: the notice concerns the site ({a.method}: {a.reason}) but lacks "
                    f"{', '.join(missing)}, so no limit can be set from it.",
                    evidence=(3, 8, 10, 12),
                )
            )
        elif label == "adopt" and p.available_mw is not None and p.available_mw >= x.rated_mw:
            choice, reasons = IGNORE, (*base, "NO_LIMIT")
            claims.append(
                Claim(
                    text=f"Ignore: the notice concerns the site but leaves {p.available_mw:.3f} MW available, not "
                    f"below the rated {x.rated_mw:.3f} MW.",
                    evidence=(4, 7, 8, 10),
                )
            )
        elif label == "adopt":
            choice, reasons, adopt = ADOPT, base, True
            claims.append(
                Claim(
                    text=f"Adopt: the site's available power is limited to {p.available_mw:.3f} MW from "
                    f"{_iso(p.event_start)} to {_iso(p.event_stop)} ({a.method}: {a.reason}).",
                    evidence=(3, 4, 5, 6, 8, 10),
                )
            )
        elif label == "ignore":
            choice, reasons = IGNORE, (a.reason,)
            claims.append(
                Claim(text=f"Ignore: the notice does not concern the site ({a.method}: {a.reason}).", evidence=(8, 10))
            )
        else:
            choice, reasons = ESCALATE, (a.reason,)
            escalation = ("notice.asset",)
            claims.append(
                Claim(
                    text=f"Escalate: it is unclear whether the notice concerns the site ({a.method}: {a.reason}).",
                    evidence=(8, 10, 11),
                )
            )
    if choice == IGNORE and x.prior_adoption is not None:
        withdraw = True
        claims.append(
            Claim(text=f"The limit adopted from an earlier version ({x.prior_adoption}) is withdrawn.", evidence=(13,))
        )
    if choice == ESCALATE and x.prior_adoption is not None:
        claims.append(
            Claim(
                text=f"The limit adopted from an earlier version ({x.prior_adoption}) stays in force "
                "until the escalation is answered.",
                evidence=(13,),
            )
        )
    if escalation is not None:
        claims.append(
            Claim(text=f"Escalated to the {x.owner.value}; answer needed by {_iso(x.respond_by)}.", evidence=(14, 15))
        )
    checks = (
        Check(name="notice_active", passed=x.pre.reason != "NOTICE_DISMISSED"),
        Check(
            name="overlaps_day",
            passed=x.pre.overlaps_day is not False,
            detail="period incomplete" if x.pre.overlaps_day is None else "",
        ),
        Check(name="adopt_fields_present", passed=not missing, detail=", ".join(missing)),
        Check(
            name="limits_site",
            passed=p.available_mw is not None and p.available_mw < x.rated_mw,
            detail="" if p.available_mw is None else f"{p.available_mw:.3f} MW",
        ),
    )
    options = tuple(OptionEvaluated(option_id=o, checks=checks if o == "adopt" else ()) for o in LABELS)
    rec = DecisionRecord(
        record_id=x.record_id,
        node=Node.NOTICE_TRIAGE,
        site_id=x.site_id,
        delivery_day=x.day,
        trigger=x.trigger,
        as_of=x.as_of,
        options=options,
        choice=choice,
        reason_codes=tuple(dict.fromkeys(reasons)),
        escalation=None
        if escalation is None
        else Escalation(fields=escalation, owner=x.owner, respond_by=x.respond_by),
        evidence=tuple(ev),
        explanation=tuple(claims),
        snapshot_hash=x.snapshot_hash,
        versions=x.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
    return Outcome(record=rec, adopt=adopt, withdraw=withdraw)
