"""Experiment 6: a bubblewrap sandbox for code written by the researcher (docs/research_agent_experiment.md).

Inside: the copilot venv and its interpreter (read-only), one work directory (read-write, mounted at /work), a private
/tmp; no network, no other files (no data, no repository, no home). Used for the researcher's analysis scripts and for
the worker that runs its `decide` during planning.
"""

from __future__ import annotations

from pathlib import Path

VENV = Path(__file__).resolve().parents[2] / ".venv"
UV_PYTHON = Path.home() / ".local/share/uv/python"


def command(workdir: Path, argv: list[str], ro: list[Path] = (), writable: bool = True) -> list[str]:
    """bwrap argv running `argv` (e.g. ["python", "script.py"]) in /work = `workdir`; `ro`: extra read-only binds."""
    workdir = Path(workdir).resolve()
    cmd = ["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64"]
    cmd += ["--symlink", "usr/bin", "/bin", "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache"]
    cmd += ["--ro-bind", str(UV_PYTHON), str(UV_PYTHON), "--ro-bind", str(VENV), str(VENV)]
    cmd += ["--bind" if writable else "--ro-bind", str(workdir), "/work"]
    for p in ro:
        cmd += ["--ro-bind", str(Path(p).resolve()), str(Path(p).resolve())]
    cmd += ["--chdir", "/work", "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev"]
    cmd += ["--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    cmd += ["--setenv", "PATH", f"{VENV}/bin:/usr/bin", "--setenv", "HOME", "/work"]
    cmd += ["--setenv", "PYTHONDONTWRITEBYTECODE", "1"]
    cmd += ["--setenv", "OMP_NUM_THREADS", "2", "--setenv", "POLARS_MAX_THREADS", "2"]
    py = str(VENV / "bin/python")
    return cmd + [py if a == "python" else a for a in argv]
