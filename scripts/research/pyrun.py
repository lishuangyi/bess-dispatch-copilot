"""Experiment 6: run the researcher's own Python in the sandbox: pyrun <workspace> script.py [args] (10 min limit)."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox import command  # noqa: E402

if __name__ == "__main__":
    ws = Path(sys.argv[1])
    try:
        r = subprocess.run(command(ws, ["python", *sys.argv[2:]]), timeout=600)
        sys.exit(r.returncode)
    except subprocess.TimeoutExpired:
        sys.exit("pyrun: stopped after 10 minutes")
