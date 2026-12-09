import datetime as dt
import json

import pytest

from copilot.decision_log import DecisionLog, LogIntegrityError
from copilot.schemas import Approval, ApprovalStatus, DecisionRecord, Node, Role, Versions

EFF = dt.datetime(2026, 3, 9, 10, 10, tzinfo=dt.UTC)
H = "a" * 64
COMMIT = "8bcfb47c9898f1cfa44a143c84e927603e89ed4d"


def rec(rid, prior=None, status=ApprovalStatus.PENDING, decided=None):
    return DecisionRecord(
        record_id=rid,
        prior_record_id=prior,
        node=Node.DRAFT_APPROVAL,
        site_id="BESS-01",
        delivery_day=dt.date(2026, 3, 10),
        trigger="clock:11:10",
        as_of=EFF,
        choice="submit_draft",
        snapshot_hash=H,
        versions=Versions(copilot="0.1.0", bess_commit=COMMIT, rules="r1"),
        approval=Approval(status=status, role=Role.TRADER, snapshot_hash=H, decided_at=decided),
    )


def test_append_and_read_back(tmp_path):
    log = DecisionLog(tmp_path / "d.jsonl")
    a = log.append(rec("r1"))
    b = log.append(rec("r2"))
    assert a.prev_record_hash is None and b.prev_record_hash == a.record_hash
    assert [r.record_id for r in log.records()] == ["r1", "r2"]


def test_status_change_is_a_new_record_and_the_original_is_kept(tmp_path):
    log = DecisionLog(tmp_path / "d.jsonl")
    log.append(rec("r1"))
    log.append(rec("r1-approved", prior="r1", status=ApprovalStatus.APPROVED, decided=EFF))
    recs = log.records()
    assert recs[0].approval.status == ApprovalStatus.PENDING
    assert log.latest("r1").approval.status == ApprovalStatus.APPROVED


def test_rewriting_a_record_id_is_refused(tmp_path):
    log = DecisionLog(tmp_path / "d.jsonl")
    log.append(rec("r1"))
    with pytest.raises(LogIntegrityError, match="already exists"):
        log.append(rec("r1", status=ApprovalStatus.APPROVED, decided=EFF))


def test_prior_must_exist(tmp_path):
    with pytest.raises(LogIntegrityError, match="prior"):
        DecisionLog(tmp_path / "d.jsonl").append(rec("r2", prior="nope"))


def test_edited_line_is_detected(tmp_path):
    p = tmp_path / "d.jsonl"
    log = DecisionLog(p)
    log.append(rec("r1"))
    log.append(rec("r2"))
    lines = p.read_text().splitlines()
    d = json.loads(lines[0])
    d["choice"] = "no_bid"
    lines[0] = json.dumps(d)
    p.write_text("\n".join(lines) + "\n")
    with pytest.raises(LogIntegrityError, match="modified"):
        DecisionLog(p)


def test_removed_line_is_detected(tmp_path):
    p = tmp_path / "d.jsonl"
    log = DecisionLog(p)
    for i in range(3):
        log.append(rec(f"r{i}"))
    lines = p.read_text().splitlines()
    p.write_text("\n".join([lines[0], lines[2]]) + "\n")
    with pytest.raises(LogIntegrityError, match="chain broken"):
        DecisionLog(p)


def test_reopened_log_continues_the_chain(tmp_path):
    p = tmp_path / "d.jsonl"
    first = DecisionLog(p).append(rec("r1"))
    second = DecisionLog(p).append(rec("r2"))
    assert second.prev_record_hash == first.record_hash
    assert len(DecisionLog(p).records()) == 2


def test_a_log_of_another_schema_version_is_refused_clearly(tmp_path):
    p = tmp_path / "d.jsonl"
    DecisionLog(p).append(rec("r1"))
    d = json.loads(p.read_text())
    d["schema_version"] = "1"
    p.write_text(json.dumps(d) + "\n")
    with pytest.raises(LogIntegrityError, match="schema version '1'"):
        DecisionLog(p)
