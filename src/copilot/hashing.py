"""Canonical JSON and SHA-256 hashes for snapshots, plans and records.

Canonical form: keys sorted, no insignificant whitespace, UTC timestamps in ISO 8601 with a 'Z', floats in their
shortest round-trip repr, NaN encoded as null. Two equal objects always hash the same, across runs and machines.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from typing import Any

import polars as pl
from pydantic import BaseModel


def _norm(x: Any) -> Any:
    if isinstance(x, BaseModel):
        return _norm(x.model_dump(mode="python"))
    if isinstance(x, dict):
        return {str(k): _norm(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_norm(v) for v in x]
    if isinstance(x, float):
        return None if math.isnan(x) else x
    if isinstance(x, dt.datetime):
        if x.tzinfo is None:
            raise ValueError("naive datetime in a hashed object")
        return x.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")
    if isinstance(x, dt.date):
        return x.isoformat()
    if hasattr(x, "item"):  # numpy scalar
        return _norm(x.item())
    return x


def canonical_json(obj: Any) -> str:
    return json.dumps(_norm(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_obj(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


def sha256_frame(df: pl.DataFrame) -> str:
    """Hash of a frame's schema and rows, in row order (callers sort first when order is not meaningful)."""
    payload = {"schema": [[n, str(t)] for n, t in df.schema.items()], "rows": df.rows()}
    return sha256_obj(payload)


def sha256_file(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()
