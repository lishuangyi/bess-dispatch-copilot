"""The sealed sets: every file they consist of, and the SHA-256 manifest committed before their first run.

`evals/SEALED.sha256` lists `<sha256>  <path>` per file (sha256sum format). The sealed evaluation commands refuse to
run when a listed file is missing or changed, or when a sealed file is not listed. After the sealed results have been
seen, the sets are regression sets only: a changed prompt, rule or tool is confirmed on a new sealed set, and both
versions' results are reported.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

MANIFEST = Path("evals/SEALED.sha256")
SEALED_GLOBS = (
    "evals/cases/sealed/*.yaml",
    "evals/cases/stress/*.yaml",
    "evals/events/sealed/*.yaml",
    "evals/events/stress/*.yaml",
    "evals/notices/sealed.yaml",
    "evals/notes/sealed.yaml",
)
_SCRIPT = re.compile(r"(evals/events/[A-Za-z0-9_/]+\.yaml)")


def sealed_files(root: Path = Path(".")) -> list[Path]:
    """The sealed files and every event script they name."""
    files = {p for g in SEALED_GLOBS for p in root.glob(g)}
    for p in list(files):
        for m in _SCRIPT.findall(p.read_text(encoding="utf-8")):
            files.add(root / m)
    return sorted(files)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_manifest(root: Path = Path(".")) -> str:
    lines = [f"{_sha(p)}  {p.relative_to(root).as_posix()}" for p in sealed_files(root)]
    (root / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()


def check_manifest(root: Path = Path(".")) -> list[str]:
    """Problems with the seal (empty: every sealed file is listed and unchanged)."""
    path = root / MANIFEST
    if not path.exists():
        return [f"{MANIFEST} is missing"]
    listed = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, name = line.split(maxsplit=1)
            listed[name] = h
    problems = []
    for name, h in listed.items():
        p = root / name
        if not p.exists():
            problems.append(f"{name} is missing")
        elif _sha(p) != h:
            problems.append(f"{name} changed since sealing")
    for p in sealed_files(root):
        if p.relative_to(root).as_posix() not in listed:
            problems.append(f"{p.relative_to(root).as_posix()} is sealed but not listed")
    return problems


def manifest_sha256(root: Path = Path(".")) -> str:
    return hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest()
