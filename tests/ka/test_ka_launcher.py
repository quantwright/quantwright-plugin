# SPDX-License-Identifier: MIT
"""FOR-KA-FILES part 2: the plugin install alone gives the agent's shell a `qwk`, and the status line finds it too."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

from quantwright.lab import band

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("qw_launch", ROOT / "hooks" / "qw_launch.py")
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


def test_the_path_line_is_written_once_and_survives_a_shell(tmp_path, monkeypatch):
    root = tmp_path / "a plugin's folder"
    (root / "scripts").mkdir(parents=True)
    exe = root / "scripts" / "qwk"
    exe.write_text("#!/bin/sh\necho mine $1 $CLAUDE_PLUGIN_DATA\n")
    exe.chmod(0o755)
    monkeypatch.setattr(launch, "ROOT", str(root))
    f = tmp_path / "env.sh"
    f.write_text("export OTHER=1\n")
    env = {"CLAUDE_ENV_FILE": str(f), "CLAUDE_PLUGIN_DATA": str(tmp_path / "it's data")}
    launch.qwk_on_path(env)
    launch.qwk_on_path(env)
    text = f.read_text()
    assert text.startswith("export OTHER=1\n") and text.count("export PATH=") == 1 and "CLAUDE_PLUGIN_DATA" not in text
    launch.qwk_on_path({**env, "CLAUDE_CONFIG_DIR": str(tmp_path)})
    if shutil.which("sh"):
        r = subprocess.run(["sh", "-c", f'. "{f}"; qwk lab'], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
        assert r.stdout.strip() == "mine lab " + env["CLAUDE_PLUGIN_DATA"], r.stderr


def test_no_env_file_or_one_that_cannot_be_written_is_silent(tmp_path):
    launch.qwk_on_path({})
    launch.qwk_on_path({"CLAUDE_ENV_FILE": str(tmp_path)})  # a folder
    launch.qwk_on_path({"CLAUDE_ENV_FILE": str(tmp_path / "no" / "such")})


def test_the_status_line_names_the_plugin_s_own_qwk_when_none_is_installed(tmp_path, monkeypatch):
    import quantwright.kitroot as kr
    clear = "PYTHONPATH= " if os.name == "posix" else ""  # a sh word; Claude Code may start a status line without a shell on Windows
    own = tmp_path / "kit dir" / "scripts" / "qwk"
    own.parent.mkdir(parents=True)
    own.write_text("#!/bin/sh\n")
    own.chmod(0o755)
    monkeypatch.setattr(kr, "KIT_ROOT", tmp_path / "kit dir")
    monkeypatch.setenv("PATH", "/usr/bin" + os.pathsep + str(own.parent))  # the agent's shell, after the session start
    assert band.status_line()["command"] == f"{clear}'{own.as_posix()}' lab band"
    other = tmp_path / "bin" / ("qwk" if os.name == "posix" else "qwk.exe")
    other.parent.mkdir()
    other.write_text("#!/bin/sh\n")
    other.chmod(0o755)
    monkeypatch.setenv("PATH", str(other.parent))
    assert band.status_line()["command"] == f"{clear}qwk lab band"
