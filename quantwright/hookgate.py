# SPDX-License-Identifier: MIT
"""Whether the kit's hooks can start on this computer, for `qwk doctor`.

Every hook starts in the kit's folder, and so do the checks here. hooks/hooks.json starts the TradingView gate and `h2` as `uv run -q --no-project --no-config --no-python-downloads -p 3
--directory <the plugin's folder> python -S -E ...`. Both fail open: when they can't start, each MCP call goes ahead unchecked:
- no `uv` on PATH: the hook can't start;
- `uv` but no Python 3 it can run: uv fails with its message.
The other hooks start with `python3`; where that doesn't run (on Windows it is often the Microsoft Store's stub), they
do nothing. Claude Code says none of this plainly, so doctor does.

A lab with `.codex/hooks.json` is checked on Codex's own path, `python3 -I hookrun.py h2 --codex`, which never uses uv.
Doctor says MCP calls go ahead unchecked only when it ran the guard's own launcher and that failed; when the probe itself
is stopped by a sandbox (uv can't take its cache, "Operation not permitted", a home it can't write), it says it can't check from
there.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from .lab.hookrun import ROOT, find, own_env

RUNNER = ["uv", "run", "-q", "--no-project", "--no-config", "--no-python-downloads", "-p", "3", "--directory",
          str(Path(__file__).resolve().parent), "python", "-S", "-E"]

OK = "MCP guards: the gate and h2 start (uv found a Python)"
NO_UV = "MCP guards: the gate and h2 can't start (`uv` is not on PATH), so MCP calls go ahead unchecked"
NO_PYTHON = "MCP guards: the gate and h2 can't start ({why}), so MCP calls go ahead unchecked"
SANDBOX = "MCP guards: can't check from inside a sandbox ({why}); run `qwk doctor` in your own terminal"
OWN_TERMINAL = "Run `qwk doctor` in your own terminal, outside the agent's sandbox."
CODEX_OK = "MCP guards: Codex's h2 guard runs (python3 -I hookrun.py h2 --codex)"
CODEX_NO = "MCP guards: Codex's h2 guard doesn't run here ({why}), so MCP calls go ahead unchecked"
INSTALL_CODEX = "Install Python 3.11 or later so that `python3` runs it, then start a new Codex session."
SANDBOX_SIGNS = ("Could not acquire", "Operation not permitted", "Read-only file system")
HOOKRUN = Path(__file__).resolve().parent / "lab" / "hookrun.py"
PROBE = {"hook_event_name": "PreToolUse", "session_id": "qwk-doctor", "tool_name": "mcp__quantwright__describe_data",
         "tool_input": {"doctor_probe": "Net Profit: 12.5%"}}  # a report figure as TradingView writes it: h2 answers deny when it runs (hooks.PROBE_SESSION)
INSTALL_UV = "Install uv (one command, https://docs.astral.sh/uv/), then start a new Claude Code session."
INSTALL_PYTHON = "Run `uv python install 3.12` (or install Python 3), then start a new Claude Code session."
PY3_OK = "Other hooks: `python3` runs"
PY3_NO = ("Other hooks: `python3` doesn't run here ({why}), so the hooks that start with it (h3-pre, inbox, h10, h13b "
          "and the rest) do nothing")
WINDOWS_PY3 = ("Windows: the other hooks need a working python3 (python.org or the Store's Python app); Git Bash alone "
               "does not provide one.")  # these exact words, here and in both READMEs
INSTALL_PY3 = "Install Python 3 so that `python3` runs. " + WINDOWS_PY3


def _env(env):
    return own_env({**os.environ, **(env or {})})


def _first_line(r):
    return next((l.strip() for l in (r.stderr or "").splitlines() if l.strip()), f"exit {r.returncode}")


def _sandboxed(r, run_env) -> bool:
    """Whether a failed probe was stopped by a sandbox around doctor, not by the hook's launcher."""
    if any(s in (r.stderr or "") for s in SANDBOX_SIGNS):
        return True
    home = run_env.get("HOME")
    return bool(home) and os.path.isdir(home) and not os.access(home, os.W_OK | os.X_OK)


def _denied(stdout: str) -> bool:
    """Whether the hook's JSON answer is a deny (PreToolUse) or a block (PostToolUse). The exit code decides nothing:
    a Codex deny is exit 0 with this JSON."""
    try:
        answer = json.loads(stdout or "")
    except ValueError:
        return False
    if not isinstance(answer, dict):
        return False
    pre = answer.get("hookSpecificOutput")
    return (isinstance(pre, dict) and pre.get("permissionDecision") == "deny") or answer.get("decision") == "block"


def codex_check(lab: Path, run_env: dict, run=subprocess.run) -> tuple[str, bool, str]:
    """(item, ok, next step) for a Codex lab: the h2 guard as its `.codex/hooks.json` starts it."""
    exe = find("python3", run_env.get("PATH"))
    if not exe:
        return CODEX_NO.format(why="`python3` is not on PATH"), False, INSTALL_CODEX
    probe = json.dumps({**PROBE, "cwd": str(lab)})
    try:
        r = run([exe, "-I", str(HOOKRUN), "h2", "--codex"], input=probe, capture_output=True, text=True, timeout=60,
                env=run_env, cwd=ROOT)
    except (OSError, subprocess.SubprocessError) as e:
        return CODEX_NO.format(why=type(e).__name__), False, INSTALL_CODEX
    if _denied(r.stdout):
        return CODEX_OK, True, ""
    if _sandboxed(r, run_env):
        return SANDBOX.format(why=_first_line(r)), False, OWN_TERMINAL
    return CODEX_NO.format(why=_first_line(r)), False, INSTALL_CODEX


def check(env: dict | None = None, run=subprocess.run, lab=None) -> tuple[str, bool, str]:
    """(item, ok, next step) for the guards before an MCP call: Codex's path in a lab with `.codex/hooks.json`, else
    the uv-started hooks."""
    run_env = _env(env)
    if lab is not None and (Path(lab) / ".codex" / "hooks.json").is_file():
        return codex_check(Path(lab), run_env, run)
    exe = find("uv", run_env.get("PATH"))
    if not exe:
        return NO_UV, False, INSTALL_UV
    try:
        r = run([exe] + RUNNER[1:] + ["-c", "pass"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, env=run_env, cwd=ROOT)
    except (OSError, subprocess.SubprocessError) as e:
        return NO_PYTHON.format(why=type(e).__name__), False, INSTALL_PYTHON
    if r.returncode != 0:
        if _sandboxed(r, run_env):
            return SANDBOX.format(why=_first_line(r)), False, OWN_TERMINAL
        return NO_PYTHON.format(why=_first_line(r)), False, INSTALL_PYTHON
    return OK, True, ""


def python3_check(env: dict | None = None, run=subprocess.run) -> tuple[str, bool, str]:
    """(item, ok, next step) for the hooks that start with `python3`."""
    run_env = _env(env)
    exe = find("python3", run_env.get("PATH"))
    if not exe:
        return PY3_NO.format(why="not on PATH"), False, INSTALL_PY3
    try:
        r = run([exe, "-I", "-c", "pass"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                env=run_env, cwd=ROOT)
    except (OSError, subprocess.SubprocessError) as e:
        return PY3_NO.format(why=type(e).__name__), False, INSTALL_PY3
    if r.returncode != 0:
        return PY3_NO.format(why=_first_line(r)), False, INSTALL_PY3
    return PY3_OK, True, ""
