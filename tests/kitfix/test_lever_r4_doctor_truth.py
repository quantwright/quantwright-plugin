# SPDX-License-Identifier: MIT
"""`qwk doctor` claims only what it checked.
Doctor's uv probe once hit uv's cache lock inside Codex's sandbox and said "MCP calls go ahead unchecked",
while the real Codex guard (python3 hookrun.py h2 --codex, no uv, no lock) ran fine. Now a probe that can't run in a
sandbox says so and sends the user to their own terminal, and a lab with .codex/hooks.json is checked on the Codex
path itself."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))

from k2_fixtures import make_lab  # noqa: E402
from quantwright import doctor, hookgate  # noqa: E402

LOCK_ERR = ("error: Could not acquire lock\n  Caused by: Could not create temporary file\n"
            "  Caused by: Operation not permitted (os error 1)\n")


def _fake_uv(tmp_path: Path) -> Path:
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    (d / "uv").write_text("#!/bin/sh\nexit 0\n")
    (d / "uv").chmod(0o755)
    return d


def _failing_run(stderr: str):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 2, "", stderr)
    return run


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_a_probe_stopped_by_the_sandbox_says_it_cannot_check_and_names_the_users_own_terminal(tmp_path):
    env = {"PATH": str(_fake_uv(tmp_path)), "HOME": str(tmp_path)}
    label, ok, nxt = hookgate.check(env, run=_failing_run(LOCK_ERR))
    assert label == hookgate.SANDBOX.format(why="error: Could not acquire lock")
    assert "can't check from inside a sandbox" in label and "run `qwk doctor` in your own terminal" in label
    assert "go ahead unchecked" not in label and not ok and "in your own terminal" in nxt


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="a read-only HOME needs POSIX modes, not root")
def test_an_unwritable_home_is_read_as_a_sandbox_too(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    home.chmod(0o500)
    try:
        env = {"PATH": str(_fake_uv(tmp_path)), "HOME": str(home)}
        label, ok, _ = hookgate.check(env, run=_failing_run("error: failed to create directory\n"))
    finally:
        home.chmod(0o700)
    assert "can't check from inside a sandbox" in label and "go ahead unchecked" not in label and not ok


@pytest.mark.skipif(os.name != "posix", reason="python3 is symlinked into a bin folder")
def test_a_codex_lab_is_checked_on_the_codex_path_and_reports_ok_when_h2_runs(tmp_path):
    lab = make_lab(tmp_path / "lab")
    (lab / ".codex").mkdir()
    (lab / ".codex" / "hooks.json").write_text("{}", encoding="utf-8")
    bindir = tmp_path / "py"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    env = {"PATH": str(bindir), "HOME": str(tmp_path)}  # no uv at all: the Codex path never needs it
    assert hookgate.check(env, lab=lab) == (hookgate.CODEX_OK, True, "")
    items = doctor.checklist(tmp_path, lab, env, None, claude_version=lambda: None)
    [item] = [i for i in items if i[0].startswith("MCP guards")]
    assert item == (hookgate.CODEX_OK, True, "")
    assert f"[ok] {hookgate.CODEX_OK}" in doctor.render(items)[1]


# A Codex deny is exit 0 with the JSON decision. Doctor reads the JSON
# decision, never the exit code; a guard that can't start still reads as "MCP calls go ahead unchecked".
DENY = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                               "permissionDecisionReason": "Blocked: 'doctor_probe' is not a field describe_data takes."}}


def _codex_lab(tmp_path: Path) -> Path:
    lab = make_lab(tmp_path / "lab")
    (lab / ".codex").mkdir()
    (lab / ".codex" / "hooks.json").write_text("{}", encoding="utf-8")
    return lab


def _py3_env(tmp_path: Path) -> dict:
    bindir = tmp_path / "py"
    bindir.mkdir(exist_ok=True)
    if not (bindir / "python3").exists():
        (bindir / "python3").symlink_to(sys.executable)
    return {"PATH": str(bindir), "HOME": str(tmp_path)}


def _answer(rc: int, stdout: str, stderr: str = ""):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, rc, stdout, stderr)
    return run


@pytest.mark.skipif(os.name != "posix", reason="python3 is symlinked into a bin folder")
def test_r7_codex_exit_0_with_the_deny_json_reads_as_the_guard_runs(tmp_path):
    lab, env = _codex_lab(tmp_path), _py3_env(tmp_path)
    assert hookgate.check(env, run=_answer(0, json.dumps(DENY) + "\n"), lab=lab) == (hookgate.CODEX_OK, True, "")
    # the exit code decides nothing: the same deny on exit 2 (Codex's older form) is still a guard that decided
    assert hookgate.check(env, run=_answer(2, json.dumps(DENY)), lab=lab) == (hookgate.CODEX_OK, True, "")
    # and exit 0 with no deny decision in the JSON is not a guard that decided, whatever words the output holds
    for out in ('h2: "deny" handler missing', json.dumps({"hookSpecificOutput": {"permissionDecision": "ask"}}), ""):
        label, ok, _ = hookgate.check(env, run=_answer(0, out), lab=lab)
        assert not ok and label != hookgate.CODEX_OK, out


@pytest.mark.skipif(os.name != "posix", reason="python3 is symlinked into a bin folder")
@pytest.mark.parametrize("case", ["no python3", "no hookrun.py", "exit 1, no JSON"])
def test_r7_a_codex_guard_that_cannot_start_still_reads_as_go_ahead_unchecked(tmp_path, monkeypatch, case):
    lab, env = _codex_lab(tmp_path), _py3_env(tmp_path)
    run = subprocess.run
    if case == "no python3":
        env["PATH"] = str(tmp_path / "empty")
    elif case == "no hookrun.py":
        monkeypatch.setattr(hookgate, "HOOKRUN", tmp_path / "gone" / "hookrun.py")
    else:
        run = _answer(1, "", "Traceback (most recent call last):\n")
    label, ok, nxt = hookgate.check(env, run=run, lab=lab)
    assert label.startswith("MCP guards: Codex's h2 guard doesn't run here (") and not ok, label
    assert label.endswith("so MCP calls go ahead unchecked") and nxt == hookgate.INSTALL_CODEX
