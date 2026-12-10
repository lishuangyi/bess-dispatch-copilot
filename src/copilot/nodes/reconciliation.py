"""Reconciliation node: an independent ledger checks the DA result and the settlement statement against the frozen
draft. Choices: CONSISTENT, WAIT (data not there yet), FLAG (discrepancy, escalated).

Triggers (after the gate only): the DA result or settlement event arriving, and the clock deadlines for each
(DA result by D-1 13:30, settlement by D+1 12:00). A deadline that passes without the data records WAIT; data
arriving later is reconciled then.

The node sees a late snapshot (copilot.late_snapshot), separate from every pre-gate snapshot: the frozen bid, the
published clearing prices of D, the reserve commitments and FCR results, and the DA result or statement. The ledger
below is this module's own arithmetic; it shares no code with the simulator (copilot.world) or the bess backtest.
Slots are matched by their UTC start.

DA result checks: awards on exactly the bid's slots (none on a NO_BID day), award = bid, reported price =
published price. Settlement checks: day-ahead slots as awarded, price as published, cash = price x awarded energy,
delivered = awarded; FCR MW = share x P_VL and aFRR MW = accepted MW per block; FCR pay = sum of share x P_VL x
block price. The aFRR capacity pay is pay-as-bid at bess's own bid prices, which the agent never sees: it is
reported, not checked. A forecast price different from the clearing price is normal and never checked.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from copilot.hashing import sha256_obj
from copilot.schemas import (
    Approval,
    ApprovalStatus,
    Check,
    Claim,
    DaResultPayload,
    DecisionRecord,
    Escalation,
    Event,
    EvidenceRef,
    Frozen,
    Node,
    OptionEvaluated,
    Role,
    SettlementPayload,
    SnapshotManifest,
    UtcDatetime,
    Versions,
)
from copilot.settings import ReconRules
from copilot.snapshot import BlockCommitment, ReserveResults

CONSISTENT, WAIT, FLAG = "CONSISTENT", "WAIT", "FLAG"
CHECK_REASON = {
    "slots_aligned": "SLOTS_MISALIGNED",
    "no_bid_no_award": "NO_BID_AWARD",
    "award_matches_bid": "AWARD_MISMATCH",
    "price_matches_published": "PRICE_MISMATCH",
    "cash_matches": "CASH_MISMATCH",
    "delivered_as_awarded": "DELIVERY_SHORTFALL",
    "reserve_mw_matches": "RESERVE_MISMATCH",
    "fcr_pay_matches": "FCR_PAY_MISMATCH",
}


# --------------------------------------------------------------------------- late snapshot content


class BidSlot(Frozen):
    delivery_start_utc: UtcDatetime
    net_mw: float  # + sell (discharge), - buy (charge); 0 everywhere on a NO_BID day


class PriceRow(Frozen):
    delivery_start_utc: UtcDatetime
    price_eur_mwh: float | None


class GateRef(Frozen):
    record_id: str
    choice: Literal["FREEZE", "NO_BID"]
    plan_hash: str | None = None


class ReconContent(Frozen):
    site_id: str
    delivery_day: dt.date
    as_of: UtcDatetime
    stage: Literal["da_result", "settlement"]
    gate: GateRef
    resolution: Literal["hour", "quarterhour"]
    dt_h: float = Field(gt=0)
    bid: tuple[BidSlot, ...]
    prices_published: bool
    da_prices: tuple[PriceRow, ...] = ()
    commitments: tuple[BlockCommitment, ...]
    fcr_results: ReserveResults
    p_vl_mw: float = Field(gt=0)
    da_result: Event | None = None
    settlement: Event | None = None


class ReconSnapshot(Frozen):
    content: ReconContent
    manifest: SnapshotManifest

    @property
    def sha256(self) -> str:
        return sha256_obj(self.manifest)


# --------------------------------------------------------------------------- ledger


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def _bad(name: str, n_bad: int, first: int | None, what: str) -> Check:
    return Check(
        name=name,
        passed=n_bad == 0,
        detail="" if n_bad == 0 else f"{n_bad} slot(s) or line(s), first {first}: {what}",
    )


def check_da_result(c: ReconContent, r: DaResultPayload, tol: ReconRules) -> tuple[list[Check], dict]:
    bid = {b.delivery_start_utc: b.net_mw for b in c.bid}
    price = {p.delivery_start_utc: p.price_eur_mwh for p in c.da_prices}
    checks: list[Check] = []
    if c.gate.choice == "NO_BID":
        awarded = [a for a in r.awards if abs(a.net_mw) > tol.tol_mw]
        checks.append(_bad("no_bid_no_award", len(awarded), 0 if awarded else None, "an award without a bid"))
        return checks, {"expected_cash_eur": 0.0, "awarded_slots": len(awarded)}
    starts = [a.delivery_start_utc for a in r.awards]
    aligned = starts == [b.delivery_start_utc for b in c.bid]
    checks.append(Check(name="slots_aligned", passed=aligned, detail="" if aligned else f"{len(starts)} awards"))
    off = [
        k
        for k, a in enumerate(r.awards)
        if a.delivery_start_utc in bid and abs(a.net_mw - bid[a.delivery_start_utc]) > tol.tol_mw
    ]
    checks.append(_bad("award_matches_bid", len(off), off[0] if off else None, "awarded MW differs from the bid"))
    wrong = [
        k
        for k, a in enumerate(r.awards)
        if price.get(a.delivery_start_utc) is None or abs(a.price_eur_mwh - price[a.delivery_start_utc]) > tol.tol_price
    ]
    checks.append(_bad("price_matches_published", len(wrong), wrong[0] if wrong else None, "price differs"))
    cash = sum((price.get(a.delivery_start_utc) or 0.0) * a.net_mw * c.dt_h for a in r.awards)
    return checks, {"expected_cash_eur": cash, "awarded_slots": len(r.awards)}


def check_settlement(
    c: ReconContent, s: SettlementPayload, award_mw: dict[dt.datetime, float], tol: ReconRules
) -> tuple[list[Check], dict]:
    price = {p.delivery_start_utc: p.price_eur_mwh for p in c.da_prices}
    checks: list[Check] = []
    if c.gate.choice == "NO_BID":
        traded = [x for x in s.da if abs(x.awarded_mwh) > tol.tol_mwh or abs(x.cash_eur) > tol.tol_eur]
        checks.append(_bad("no_bid_no_award", len(traded), 0 if traded else None, "energy settled without a bid"))
    else:
        aligned = [x.delivery_start_utc for x in s.da] == [b.delivery_start_utc for b in c.bid]
        checks.append(Check(name="slots_aligned", passed=aligned, detail="" if aligned else f"{len(s.da)} slots"))
        off = [
            k
            for k, x in enumerate(s.da)
            if abs(x.awarded_mwh - award_mw.get(x.delivery_start_utc, 0.0) * c.dt_h) > tol.tol_mwh
        ]
        checks.append(_bad("award_matches_bid", len(off), off[0] if off else None, "settled energy differs"))
        wrong = [
            k
            for k, x in enumerate(s.da)
            if price.get(x.delivery_start_utc) is None
            or abs(x.price_eur_mwh - price[x.delivery_start_utc]) > tol.tol_price
        ]
        checks.append(_bad("price_matches_published", len(wrong), wrong[0] if wrong else None, "price differs"))
        cash = [k for k, x in enumerate(s.da) if abs(x.cash_eur - x.price_eur_mwh * x.awarded_mwh) > tol.tol_eur]
        checks.append(_bad("cash_matches", len(cash), cash[0] if cash else None, "cash is not price x energy"))
        short = [k for k, x in enumerate(s.da) if abs(x.delivered_mwh - x.awarded_mwh) > tol.tol_mwh]
        checks.append(_bad("delivered_as_awarded", len(short), short[0] if short else None, "metered energy differs"))
    # reserves: expected MW per (product, block) from the commitments
    exp: dict[tuple[str, int], float] = {}
    for b in c.commitments:
        for product, mw in (
            ("fcr", (b.fcr_share or 0.0) * c.p_vl_mw),
            ("afrr_pos", b.afrr_pos_mw or 0.0),
            ("afrr_neg", b.afrr_neg_mw or 0.0),
        ):
            if mw > tol.tol_mw:
                exp[(product, b.block)] = mw
    got: dict[tuple[str, int], float] = {}
    for line in s.reserves:
        got[(line.product, line.block)] = got.get((line.product, line.block), 0.0) + line.mw
    keys = sorted(set(exp) | set(got))
    res_bad = [k for k in keys if abs(exp.get(k, 0.0) - got.get(k, 0.0)) > tol.tol_mw]
    checks.append(
        Check(
            name="reserve_mw_matches",
            passed=not res_bad,
            detail="" if not res_bad else f"{len(res_bad)} line(s), first {res_bad[0][0]} block {res_bad[0][1]}",
        )
    )
    fprice = {f.block: f.price_eur_mw for f in c.fcr_results.fcr}
    fcr_exp = sum((b.fcr_share or 0.0) * c.p_vl_mw * fprice.get(b.block, 0.0) for b in c.commitments)
    ok = abs(s.fcr_eur - fcr_exp) <= tol.tol_eur
    checks.append(
        Check(
            name="fcr_pay_matches",
            passed=ok,
            detail="" if ok else f"reported {s.fcr_eur:.2f} EUR, ledger {fcr_exp:.2f} EUR",
        )
    )
    facts = {
        "ledger_da_cash_eur": sum((price.get(t) or 0.0) * mw * c.dt_h for t, mw in award_mw.items())
        if c.gate.choice == "FREEZE"
        else 0.0,
        "reported_da_cash_eur": sum(x.cash_eur for x in s.da),
        "ledger_fcr_eur": fcr_exp,
        "reported_fcr_eur": s.fcr_eur,
        "reported_afrr_eur": s.afrr_eur,
        "delivered_mwh": sum(x.delivered_mwh for x in s.da),
        "awarded_mwh": sum(x.awarded_mwh for x in s.da),
    }
    return checks, facts


# --------------------------------------------------------------------------- decision


@dataclass(frozen=True)
class Inputs:
    record_id: str
    trigger: str
    snapshot: ReconSnapshot
    versions: Versions
    rules: ReconRules
    owner: Role
    respond_by: dt.datetime


def decide(x: Inputs) -> DecisionRecord:
    c = x.snapshot.content
    checks: list[Check] = []
    facts: dict = {}
    data = c.da_result if c.stage == "da_result" else c.settlement
    award_src = None
    if data is None:
        choice, reasons = WAIT, ("DA_RESULT_MISSING" if c.stage == "da_result" else "SETTLEMENT_MISSING",)
    elif not c.prices_published:
        choice, reasons = WAIT, ("PRICES_NOT_PUBLISHED",)
    else:
        if c.stage == "da_result":
            checks, facts = check_da_result(c, data.payload, x.rules)  # type: ignore[arg-type]
        else:
            if c.da_result is not None:
                award_src = c.da_result.event_id
                award = {a.delivery_start_utc: a.net_mw for a in c.da_result.payload.awards}  # type: ignore[union-attr]
            else:
                award_src = "frozen_bid"
                award = {b.delivery_start_utc: b.net_mw for b in c.bid}
            if c.gate.choice == "NO_BID":
                award = {}
            checks, facts = check_settlement(c, data.payload, award, x.rules)  # type: ignore[arg-type]
        failed = [k for k in checks if not k.passed]
        if failed:
            choice, reasons = FLAG, tuple(dict.fromkeys(CHECK_REASON[k.name] for k in failed))
        else:
            choice, reasons = CONSISTENT, ("LEDGER_MATCHES",)
    ev = [
        EvidenceRef(path="trigger", value=x.trigger),  # 0
        EvidenceRef(path="gate.choice", value=c.gate.choice),  # 1
        EvidenceRef(path="gate.plan_hash", value=c.gate.plan_hash),  # 2
        EvidenceRef(path=f"{c.stage}.event_id", value=data.event_id if data else None),  # 3
        EvidenceRef(path="da_prices.published", value=c.prices_published),  # 4
        EvidenceRef(path="checks.failed", value=[k.name for k in checks if not k.passed]),  # 5
        EvidenceRef(path="checks.first_failure", value=next((k.detail for k in checks if not k.passed), None)),  # 6
        EvidenceRef(path="ledger.expected_award_source", value=award_src),  # 7
    ]
    for k in sorted(facts):
        ev.append(
            EvidenceRef(
                path=f"ledger.{k}",
                value=facts[k],
                unit="EUR" if k.endswith("_eur") else ("MWh" if k.endswith("_mwh") else None),
            )
        )
    n_fixed = len(ev) - len(facts)
    idx = {k: n_fixed + i for i, k in enumerate(sorted(facts))}
    claims: list[Claim] = []
    what = "DA result" if c.stage == "da_result" else "settlement statement"
    if choice == WAIT:
        why = "has not arrived" if data is None else "cannot be checked: D's clearing prices are not published yet"
        claims.append(Claim(text=f"Wait: the {what} for {c.delivery_day} {why}.", evidence=(3, 4)))
    elif choice == CONSISTENT:
        claims.append(
            Claim(
                text=f"Consistent: every check of the {what} against the frozen {c.gate.choice} passes.",
                evidence=(1, 3, 5),
            )
        )
    else:
        first = next(k for k in checks if not k.passed)
        claims.append(
            Claim(
                text=f"Flag: the {what} fails {', '.join(k.name for k in checks if not k.passed)} "
                f"({first.name}: {first.detail}).",
                evidence=(3, 5, 6),
            )
        )
    if "ledger_da_cash_eur" in idx and c.gate.choice == "FREEZE":
        claims.append(
            Claim(
                text=f"Ledger DA cash {facts['ledger_da_cash_eur']:.2f} EUR, "
                f"reported {facts['reported_da_cash_eur']:.2f} EUR; "
                f"FCR pay ledger {facts['ledger_fcr_eur']:.2f} EUR, reported {facts['reported_fcr_eur']:.2f} EUR; aFRR "
                f"capacity pay {facts['reported_afrr_eur']:.2f} EUR as reported (pay-as-bid, not recomputed).",
                evidence=(
                    idx["ledger_da_cash_eur"],
                    idx["reported_da_cash_eur"],
                    idx["ledger_fcr_eur"],
                    idx["reported_fcr_eur"],
                    idx["reported_afrr_eur"],
                ),
            )
        )
    escalation = None
    if choice == FLAG:
        escalation = Escalation(
            fields=tuple(k.name for k in checks if not k.passed), owner=x.owner, respond_by=x.respond_by
        )
        claims.append(
            Claim(text=f"Escalated to the {x.owner.value}; answer needed by {_iso(x.respond_by)}.", evidence=())
        )
    return DecisionRecord(
        record_id=x.record_id,
        node=Node.RECONCILIATION,
        site_id=c.site_id,
        delivery_day=c.delivery_day,
        trigger=x.trigger,
        as_of=c.as_of,
        options=(
            OptionEvaluated(option_id="consistent", checks=tuple(checks)),
            OptionEvaluated(option_id="wait"),
            OptionEvaluated(option_id="flag"),
        ),
        choice=choice,
        reason_codes=reasons,
        escalation=escalation,
        evidence=tuple(ev),
        explanation=tuple(claims),
        snapshot_hash=x.snapshot.sha256,
        plan_hash=c.gate.plan_hash,
        versions=x.versions,
        approval=Approval(status=ApprovalStatus.NOT_REQUIRED),
    )
