# SPDX-License-Identifier: MIT
"""The hooks before an MCP call fail open. Seen in a batch of 11 sessions: on a cold uv cache and a busy machine,
the h2 hook and the TradingView gate timed out at 10 s and, with onFailure "block", Claude Code refused describe_data
(18 refusals). QuantWright must never be stricter than plain Claude Code: a hook that can't start, is
slow, misses a dependency or raises lets the call go ahead. The deliberate blocks still block on their real trigger."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import venv

import pytest

from quantwright.lab import hooks

import hostcmd
from k2_fixtures import PINE, QW, ROOT, TV, decision, env_for, make_lab

HOOKS_JSON = ROOT / "hooks" / "hooks.json"
UV = shutil.which("uv")
POSIX = os.name == "posix"
needs_uv = pytest.mark.skipif(UV is None, reason="the gate and h2 start through uv")


def mcp_pre_hooks():
    """{handler name: hook entry} for every PreToolUse hook that runs before a call to QuantWright's describe_data or
    a TradingView tool."""
    doc = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    out = {}
    for g in doc["hooks"]["PreToolUse"]:
        if any(re.search(g["matcher"], t) for t in (QW + "describe_data", QW + "run_held_out_test", TV)):
            for h in g["hooks"]:
                out[h["command"].split()[-1]] = h
    return out


def test_the_hooks_before_an_mcp_call_never_block_on_their_own_failure():
    """No onFailure "block" on any hook before an MCP call: a timeout or a crash is a non-blocking error in Claude Code.
    30 s is a backstop for a stalled start, not the fix."""
    pre = mcp_pre_hooks()
    assert set(pre) == {"h2", "h1-pre+h12"}, pre
    for name, h in pre.items():
        assert h.get("onFailure") == "continue", name
        assert h["timeout"] >= 30, name


# ---------- a slow start: a qwk that hangs, a cold uv cache ----------

def host(tmp_path, qwk_body):
    """A PATH with uv, a python3 (this Python) and a `qwk` that does `qwk_body`; a fresh HOME and a cold uv cache."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    (bindir / "uv").symlink_to(UV)
    (bindir / "qwk").write_text("#!/bin/sh\n" + qwk_body + "\n")
    (bindir / "qwk").chmod(0o755)
    (tmp_path / "home").mkdir()
    return {**env_for(tmp_path), "PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path / "home"),
            "USERPROFILE": str(tmp_path / "home"), "CLAUDE_PLUGIN_ROOT": str(ROOT), "UV_CACHE_DIR": str(tmp_path / "uv-cold"),
            "UV_OFFLINE": "1"}


def run_cmd(cmd, ev, env, cwd, timeout=20):
    """The hook command in the folder it goes to first, with no shell; (exit code, stdout, stderr, seconds)."""
    cwd, cmd = hostcmd.goes_to(cmd.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)), cwd)
    words = shlex.split(cmd)
    t = time.monotonic()
    r = subprocess.run([shutil.which(words[0], path=env["PATH"])] + words[1:], input=json.dumps(ev), text=True,
                       capture_output=True, env=env, cwd=cwd, timeout=timeout)
    return r.returncode, r.stdout, r.stderr, time.monotonic() - t


def pre(tool, lab, ti=None, session="s1"):
    return {"hook_event_name": "PreToolUse", "session_id": session, "cwd": str(lab), "tool_name": tool,
            "tool_input": ti or {}}


@needs_uv
@pytest.mark.skipif(not POSIX, reason="the hanging qwk is a sh script")
def test_a_hanging_qwk_does_not_hold_any_hook_before_an_mcp_call(tmp_path):
    """The slow part of a starved start is qwk's ~230 module reads (H8 diagnosis). The hooks before an MCP call no longer
    start qwk at all: with a qwk that never answers, each still answers at once, and a clean call passes."""
    env = host(tmp_path, "sleep 600")
    lab = make_lab(tmp_path / "lab")
    cmds = {n: h["command"] for n, h in mcp_pre_hooks().items()}
    for name, ev in (("h2", pre(QW + "describe_data", lab)), ("h2", pre(QW + "run_held_out_test", lab, {"run_id": "r1"})),
                     ("h1-pre+h12", pre(QW + "describe_data", lab)), ("h1-pre+h12", pre(TV, lab, {"source": PINE}))):
        code, out, err, secs = run_cmd(cmds[name], ev, env, lab)
        assert code == 0 and secs < 15, (name, code, err, secs)
        if ev["tool_name"] != TV:
            assert decision(out) is None, (name, out)


@needs_uv
@pytest.mark.skipif(not POSIX, reason="the hanging qwk is a sh script")
def test_the_deliberate_blocks_still_block_on_their_real_trigger(tmp_path):
    """Fail-open is for the hook's own failure only. With the same hanging qwk on PATH: TradingView output is denied by
    h2, and a TradingView call over the plan's cap is asked by h1-pre."""
    env = host(tmp_path, "sleep 600")
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    budget = hooks._budget_path(env, dt.datetime.now(dt.timezone.utc))
    budget.parent.mkdir(parents=True, exist_ok=True)
    budget.write_text(json.dumps({"count": hooks.TV_CAPS["essential"], "recent": []}))
    cmds = {n: h["command"] for n, h in mcp_pre_hooks().items()}
    hooks.run("h3-post", json.dumps(pre(TV, lab)), env)
    code, out, err, _ = run_cmd(cmds["h2"], pre(QW + "run_backtest", lab, {"code": "x", "netProfit": 1}), env, lab)
    assert code == 0 and decision(out) == "deny" and "looks like a backtest result" in out, (out, err)
    code, out, err, _ = run_cmd(cmds["h2"], pre(QW + "describe_data", lab, {"bogus": 1}), env, lab)
    assert (code, out) == (0, ""), (out, err)  # a field this kit doesn't know goes through
    code, out, err, _ = run_cmd(cmds["h1-pre+h12"], pre(TV, lab, {"source": PINE}), env, lab)
    assert code == 0 and decision(out) == "ask" and "probably used up" in out, (out, err)


# ---------- a missing dependency: no package beside the launcher, no qwk anywhere ----------

@pytest.fixture(scope="module")
def bare_python(tmp_path_factory):
    """An interpreter that can't import quantwright (a fresh venv from this Python, no site packages)."""
    d = tmp_path_factory.mktemp("bare") / "venv"
    venv.EnvBuilder(with_pip=False, system_site_packages=False, symlinks=POSIX).create(d)
    py = d / ("bin/python" if POSIX else "Scripts/python.exe")
    assert subprocess.run([str(py), "-I", "-c", "import quantwright"], capture_output=True, timeout=60).returncode != 0
    return str(py)


def bare_plugin(tmp_path, launcher=None, hooks_py=None):
    """hooks/ with the gate and a launcher (this one, or `launcher` text) and, with `hooks_py`, a quantwright package
    whose lab/hooks.py is that text. Otherwise no package beside them."""
    d = tmp_path / "plugin" / "hooks"
    d.mkdir(parents=True)
    (d / "qw_gate.py").write_text((ROOT / "hooks" / "qw_gate.py").read_text(encoding="utf-8"), encoding="utf-8")
    if launcher is not False:
        text = (ROOT / "hooks" / "qw_launch.py").read_text(encoding="utf-8") if launcher is None else launcher
        (d / "qw_launch.py").write_text(text, encoding="utf-8")
    if hooks_py is not None:
        (tmp_path / "plugin" / "quantwright" / "lab").mkdir(parents=True)
        (tmp_path / "plugin" / "quantwright" / "lab" / "hooks.py").write_text(hooks_py, encoding="utf-8")
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "emptybin").mkdir(exist_ok=True)
    return d


def bare_run(py, script, hook, ev, tmp_path):
    env = {"PATH": str(tmp_path / "emptybin"), "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home")}
    r = subprocess.run([py, "-S", "-E", str(script), hook], input=json.dumps(ev), text=True, capture_output=True,
                       env=env, cwd=tmp_path, timeout=60)
    return r.returncode, r.stdout, r.stderr


def test_with_no_qwk_and_no_package_every_hook_before_an_mcp_call_lets_the_call_go(tmp_path, bare_python):
    d = bare_plugin(tmp_path)
    for script, hook, tool in ((d / "qw_launch.py", "h2", QW + "describe_data"), (d / "qw_launch.py", "h2", QW + "run_held_out_test"),
                               (d / "qw_gate.py", "h1-pre+h12", TV), (d / "qw_gate.py", "h1-pre+h12", "mcp__charts__run_pine_backtest")):
        code, out, err = bare_run(bare_python, script, hook, pre(tool, tmp_path, {"source": PINE}), tmp_path)
        assert code == 0 and decision(out) is None, (hook, tool, code, out, err)
        assert "uv tool install quantwright" in err, (hook, err)  # one line says why


def test_with_the_launcher_missing_the_gate_lets_a_tradingview_call_go(tmp_path, bare_python):
    d = bare_plugin(tmp_path, launcher=False)
    code, out, err = bare_run(bare_python, d / "qw_gate.py", "h1-pre+h12", pre(TV, tmp_path, {"source": PINE}), tmp_path)
    assert code == 0 and out == "" and "qw_launch.py is missing" in err


# ---------- an exception inside the hook ----------

def test_an_exception_inside_h2_lets_the_call_go(tmp_path, monkeypatch):
    env = env_for(tmp_path)
    code, out, err = hooks.run("h2", "{not json", env)
    assert (code, out) == (0, "") and err.startswith("QuantWright hook h2:")

    def boom(*a, **k):
        raise RuntimeError("planted")
    monkeypatch.setitem(hooks.HANDLERS, "h2", boom)
    code, out, err = hooks.run("h2", json.dumps(pre(QW + "describe_data", tmp_path)), env)
    assert (code, out) == (0, "") and "RuntimeError" in err


def test_handlers_that_raise_on_load_let_the_call_go(tmp_path, bare_python):
    d = bare_plugin(tmp_path, hooks_py="raise RuntimeError('planted at import')\n")
    code, out, err = bare_run(bare_python, d / "qw_launch.py", "h2", pre(QW + "describe_data", tmp_path), tmp_path)
    assert code == 0 and out == "", (code, out, err)


def test_a_launcher_that_raises_inside_the_gate_lets_a_tradingview_call_go(tmp_path, bare_python):
    d = bare_plugin(tmp_path, launcher="def main(*a, **k):\n    raise RuntimeError('planted')\n")
    code, out, err = bare_run(bare_python, d / "qw_gate.py", "h1-pre+h12", pre(TV, tmp_path, {"source": PINE}), tmp_path)
    assert code == 0 and out == "" and "Traceback" not in err, (code, out, err)
