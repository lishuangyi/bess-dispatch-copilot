"""Experiment 6: runs a candidate `decide(ctx, state)` inside the sandbox, one JSON line in, one JSON line out.

    python decide_worker.py /work/<candidate>.py

The planner (outside) sends one gate-time context per delivery day; the worker keeps `state` across the days of the
chain and answers {"ok": true, "out": {...}} or {"ok": false, "error": "..."}. It never sees settled outcomes except
those already in the context (past auctions).
"""

import importlib.util
import json
import sys
import traceback


def main() -> None:
    spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        decide = mod.decide
    except Exception:
        print(json.dumps({"ok": False, "fatal": True, "error": traceback.format_exc(limit=3)}), flush=True)
        return
    state: dict = {}
    for line in sys.stdin:
        ctx = json.loads(line)
        try:
            out = decide(ctx, state)
            print(json.dumps({"ok": True, "out": out}, default=float), flush=True)
        except Exception:
            print(json.dumps({"ok": False, "error": traceback.format_exc(limit=3)}), flush=True)


if __name__ == "__main__":
    main()
