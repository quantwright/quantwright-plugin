# SPDX-License-Identifier: MIT
"""qw_launch.py with qwk's dependencies missing: every hook exits 0 (the artifact check too) and prints the
install line. h2 runs from the plugin's source with the standard library only, so it needs none of them. `nacl` is made unimportable by a stub package beside the launcher; HOME points away; no qwk on PATH."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def broken_env(tmp_path):
    stub = tmp_path / "plugin"
    for part in ("hooks", "quantwright"):
        shutil.copytree(ROOT / part, stub / part, ignore=shutil.ignore_patterns("__pycache__"))
    (stub / "nacl").mkdir(parents=True)
    (stub / "nacl" / "__init__.py").write_text("raise ModuleNotFoundError(\"No module named 'nacl'\", name='nacl')\n")
    home = tmp_path / "home"
    home.mkdir()
    return {"PATH": "/usr/bin:/bin", "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PLUGIN_ROOT": str(stub)}


def _run(hook, env):
    return subprocess.run([sys.executable, str(Path(env["CLAUDE_PLUGIN_ROOT"]) / "hooks" / "qw_launch.py"), hook], input=b"{}", env=env, capture_output=True, timeout=120)


@pytest.mark.parametrize("hook,code", [("artifact-check", 0), ("h8", 0), ("h9", 0)])
def test_missing_dependency_gives_the_install_line(hook, code, broken_env):
    r = _run(hook, broken_env)
    assert r.returncode == code, r.stderr.decode()[-800:]
    assert b"uv tool install quantwright" in r.stderr
    assert b"Traceback" not in r.stderr


def test_h2_runs_without_qwks_dependencies(broken_env):
    r = _run("h2", broken_env)
    assert r.returncode == 0 and r.stdout == b"" and b"uv tool install quantwright" not in r.stderr, r.stderr[-800:]


def test_session_start_says_it_on_screen_once(broken_env):
    """An exit-0 hook's stderr is not shown; the session-start hook also gives a systemMessage, and no other hook does."""
    import json
    r = _run("venv", broken_env)
    assert r.returncode == 0
    assert "uv tool install quantwright" in json.loads(r.stdout)["systemMessage"]
    assert _run("h8", broken_env).stdout == b""
