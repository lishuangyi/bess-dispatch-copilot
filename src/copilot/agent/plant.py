"""Client of the plant: the deterministic tool server that runs in bess's interpreter (scripts/agent/plant.py)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BESS_PYTHON = os.environ.get("BESS_PYTHON", str(Path.home() / "code/BESS/.venv/bin/python"))


class PlantError(RuntimeError):
    pass


class PlantInfeasible(PlantError):
    """The solver proved that no schedule exists."""


class PlantClient:
    """One plant worker. Every answer must be the one to the request just sent; after anything else the channel cannot
    be trusted, and every further call fails."""

    def __init__(self, start: str, end: str, fill: float = 0.0, info_time: str = "12:00"):
        self.p = subprocess.Popen(
            [BESS_PYTHON, str(REPO / "scripts/agent/plant.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            cwd=REPO,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        self.n, self.broken = 0, None
        r = self._send({"start": start, "end": end, "fill": fill, "info_time": info_time})
        self.version, self.days = r["version"], r["days"]

    def _send(self, req: dict) -> dict:
        if self.broken:
            raise PlantError(self.broken)
        self.n += 1
        self.p.stdin.write(json.dumps(req | {"id": self.n}) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        try:
            r = json.loads(line)
            if r["id"] != self.n:
                self.broken = f"the plant answered request {r['id']} instead of {self.n}"
        except (ValueError, TypeError, KeyError):
            self.broken = f"unreadable plant answer: {line[:200]!r}" if line else "plant exited"
        if self.broken:
            raise PlantError(self.broken)
        if not r.get("ok"):
            kind = PlantInfeasible if r.get("kind") == "infeasible" else PlantError
            raise kind(r.get("error", "")[-800:])
        return r.get("out", r)

    def call(self, op: str, **kw) -> dict:
        return self._send({"op": op, **kw})

    def close(self) -> None:
        if self.p.poll() is None:
            self.p.stdin.close()
            self.p.wait(timeout=60)
