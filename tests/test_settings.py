import json
import re
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

from copilot.settings import ARTIFACT_ENV, CONFIG_DIR, SiteSettings, artifact_path, artifact_root

REPO = Path(__file__).resolve().parents[1]
TEXT = {".py", ".toml", ".yaml", ".yml", ".md", ".txt", ".cfg", ".json"}


def test_site_settings_load_and_paths_are_relative():
    s = SiteSettings.load()
    for rel in s.artifacts.model_dump().values():
        assert not Path(rel).is_absolute()


def test_artifact_root_comes_from_the_environment(tmp_path):
    with pytest.raises(RuntimeError, match=ARTIFACT_ENV):
        artifact_root({})
    assert artifact_root({ARTIFACT_ENV: str(tmp_path)}) == tmp_path
    with pytest.raises(ValueError):
        artifact_path("/abs/path", tmp_path)


def test_vendored_bess_configs_name_the_pinned_commit():
    s = SiteSettings.load()
    for p in (CONFIG_DIR / "bess").glob("*.yaml"):
        assert s.bess_commit in p.read_text(encoding="utf-8").splitlines()[0]


def test_installed_bess_is_the_pinned_commit():
    s = SiteSettings.load()
    assert metadata.version("bess-da-arbitrage") == "0.5.0"
    direct = json.loads(metadata.distribution("bess-da-arbitrage").read_text("direct_url.json") or "{}")
    assert direct.get("vcs_info", {}).get("commit_id") == s.bess_commit


def _repo_text_files():
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [REPO / f for f in out if Path(f).suffix in TEXT and (REPO / f).is_file()]


def test_no_machine_paths_or_email_addresses_in_the_repo():
    # pattern split so that this file does not match itself
    bad = re.compile(r"(/ho" r"me/|/Us" r"ers/|[A-Za-z]:\\\\Users|[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z.]{2,})")
    hits = [
        f"{p.relative_to(REPO)}: {m.group(0)}"
        for p in _repo_text_files()
        for m in bad.finditer(p.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert hits == []
