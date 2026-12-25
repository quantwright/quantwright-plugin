# SPDX-License-Identifier: MIT
"""A qwk that `uv tool install` put in UV_TOOL_BIN_DIR (not on PATH) is found; uv absent says the exact fix."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = ROOT / "hooks" / "qw_launch.py"


def _env(tmp_path, **extra):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    # what every Windows session has: cmd.exe starts the stub qwk.cmd there
    win = {k: os.environ[k] for k in ("SystemRoot", "ComSpec", "PATHEXT") if os.name == "nt" and k in os.environ}
    return {"PATH": "/usr/bin:/bin", "HOME": str(home), "USERPROFILE": str(home), **win, **extra}


def _run(hook, env):
    return subprocess.run([sys.executable, str(LAUNCH), hook], input=b"{}", env=env, capture_output=True, timeout=120)


def _stub_qwk(folder: Path):
    folder.mkdir(parents=True)
    if os.name == "nt":  # `uv tool install` puts qwk.exe there; a .cmd is found (PATHEXT) and started the same way
        (folder / "qwk.cmd").write_text("@echo STUB-QWK-RAN %*\n")
        return
    (folder / "qwk").write_text("#!/bin/sh\necho STUB-QWK-RAN \"$@\"\n")
    (folder / "qwk").chmod(0o755)


def test_qwk_in_uv_tool_bin_dir_off_path_is_used(tmp_path):
    bindir = tmp_path / "toolbin"
    _stub_qwk(bindir)
    r = _run("h8", _env(tmp_path, UV_TOOL_BIN_DIR=str(bindir)))
    assert r.returncode == 0 and b"STUB-QWK-RAN hook h8" in r.stdout, r.stderr.decode()[-500:]


def test_qwk_in_home_local_bin_off_path_is_used(tmp_path):
    env = _env(tmp_path)
    _stub_qwk(Path(env["HOME"]) / ".local" / "bin")
    r = _run("h8", env)
    assert b"STUB-QWK-RAN hook h8" in r.stdout, r.stderr.decode()[-500:]


def test_no_uv_session_start_prints_the_exact_fix(tmp_path):
    from quantwright.lab import plugin_venv
    data = tmp_path / "data"
    code, out, _ = plugin_venv.ensure({"CLAUDE_PLUGIN_DATA": str(data), "PATH": "/nonexistent", "HOME": str(tmp_path / "h")}, root=ROOT)
    assert code == 0 and "curl -LsSf https://astral.sh/uv/install.sh | sh" in out and "command not found" in out
