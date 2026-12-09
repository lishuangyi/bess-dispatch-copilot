"""Append-only decision log (JSON Lines, one writer), hash-chained so that an edited or removed line is detected."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path

from copilot.hashing import canonical_json, sha256_obj
from copilot.schemas import SCHEMA_VERSION, DecisionRecord


class LogIntegrityError(RuntimeError):
    pass


def _digest(stored: dict) -> str:
    """Hash of a record exactly as written (minus its own hash), so a later schema default cannot change it."""
    return sha256_obj({k: v for k, v in stored.items() if k != "record_hash"})


def record_digest(r: DecisionRecord) -> str:
    return _digest(r.model_dump(mode="json"))


class DecisionLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._ids: set[str] = set()
        self._last_hash: str | None = None
        if self.path.exists():
            for r in self.verify():
                self._ids.add(r.record_id)
                self._last_hash = r.record_hash

    def append(self, record: DecisionRecord) -> DecisionRecord:
        """Chain `record` to the log and append it. Returns the stored record (with its hashes)."""
        if record.record_id in self._ids:
            raise LogIntegrityError(f"record {record.record_id} already exists; append a new record instead")
        if record.prior_record_id is not None and record.prior_record_id not in self._ids:
            raise LogIntegrityError(f"prior record {record.prior_record_id} is not in the log")
        chained = record.model_copy(update={"prev_record_hash": self._last_hash, "record_hash": None})
        stored = DecisionRecord.model_validate({**chained.model_dump(), "record_hash": record_digest(chained)})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not self.path.exists()
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(canonical_json(stored.model_dump(mode="json")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if new_file:  # the directory entry of a new log must survive a crash too
            fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        self._ids.add(stored.record_id)
        self._last_hash = stored.record_hash
        return stored

    def records(self) -> list[DecisionRecord]:
        return list(self.verify())

    def verify(self) -> Iterator[DecisionRecord]:
        """Read the log back, checking every record's hash and its link to the previous one."""
        prev = None
        seen: set[str] = set()
        if not self.path.exists():
            return
        with open(self.path, encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                raw = json.loads(line)
                if raw.get("schema_version") != SCHEMA_VERSION:
                    raise LogIntegrityError(
                        f"line {n}: schema version {raw.get('schema_version')!r} is not readable by this version "
                        f"(expects {SCHEMA_VERSION!r})"
                    )
                if raw.get("record_hash") != _digest(raw):
                    raise LogIntegrityError(f"line {n}: record {raw.get('record_id')} was modified")
                r = DecisionRecord.model_validate(raw)
                if r.prev_record_hash != prev:
                    raise LogIntegrityError(f"line {n}: chain broken (a record was removed or reordered)")
                if r.record_id in seen:
                    raise LogIntegrityError(f"line {n}: duplicate record {r.record_id}")
                seen.add(r.record_id)
                prev = r.record_hash
                yield r

    def latest(self, record_id: str) -> DecisionRecord:
        """The newest record in the chain of revisions that starts at `record_id`."""
        recs = self.records()
        cur = next(r for r in recs if r.record_id == record_id)
        while (nxt := next((r for r in recs if r.prior_record_id == cur.record_id), None)) is not None:
            cur = nxt
        return cur
