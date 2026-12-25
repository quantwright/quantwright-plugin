# SPDX-License-Identifier: MIT
"""Every kit hook fails open on its own failure. On Codex every entry of the lab's `.codex/hooks.json` runs
through quantwright/lab/hookrun.py, so a `qwk` whose exit 2 is its own error (an argparse-style error) blocks nothing,
and a hung `qwk` ends with one line on stderr and exit 0 before the entry's own timeout. On Claude Code the launcher
stops waiting for `qwk` before the hook's hooks.json timeout, the same way. The real decisions still block."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from quantwright.lab.codex import render_lab_hooks

import hostcmd
from k2_fixtures import ROOT, make_lab

POSIX = os.name == "posix"
# (sh body, its Windows twin for hostcmd.fake_qwk): on Windows the commands start with no shell (tests/k2/hostcmd.py)
ARGPARSE_QWK = ('echo "usage: qwk [-h] cmd ..." >&2; echo "qwk: error: argument cmd: invalid choice: \'hook\'" >&2; exit 2',
                hostcmd.py_fail(["usage: qwk [-h] cmd ...", "qwk: error: argument cmd: invalid choice: 'hook'"], 2))
HUNG_QWK = ("exec sleep 120", hostcmd.HANG)
REAL_QWK = (f'PYTHONPATH="{ROOT}" exec "{sys.executable}" -c "import sys; from quantwright.cli import main; sys.exit(main())" "$@"',
            hostcmd.REAL_QWK_PY)
TOOLS = ("mcp__tradingview__run_pine_backtest", "mcp__quantwright__describe_data", "apply_patch", "Bash")


def codex_entries():
    """(event, a tool name or source its matcher takes, hook entry) for every entry the lab install writes."""
    doc = render_lab_hooks("tradingview")
    for event, groups in doc["hooks"].items():
        for g in groups:
            m = g.get("matcher")
            pool = ("startup", "clear", "fork") if event == "SessionStart" else TOOLS
            target = next(t for t in pool if not m or re.search(m, t)) if m else ""
            for h in g["hooks"]:
                yield event, target, h


def env_with(tmp_path, qwk_body):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if POSIX and not (bindir / "python3").exists():  # on Windows hostcmd starts `python3` as this interpreter
        (bindir / "python3").symlink_to(sys.executable)
    hostcmd.fake_qwk(bindir, *qwk_body)
    (tmp_path / "home").mkdir(exist_ok=True)
    return {"PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path / "home"),
            "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}


def event(event_name, target, lab, **kw):
    ev = {"hook_event_name": event_name, "session_id": "s1", "cwd": str(lab), "permission_mode": "default"}
    if event_name == "SessionStart":
        ev["source"] = target
    elif event_name != "Stop":
        ev.update(tool_name=target, tool_input={"command": "ls"} if target in ("Bash", "apply_patch") else {})
    ev.update(kw)
    return ev


def sh(cmd, ev, env, cwd, timeout):
    t0 = time.monotonic()
    try:
        r = hostcmd.run(cmd, ev, env, cwd, timeout)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{cmd} ran past its entry's {timeout} s timeout")
    return r.returncode, r.stdout, r.stderr, time.monotonic() - t0


def one_line(code, out, err):
    return code == 0 and out.strip() == "" and len(err.strip().splitlines()) == 1


# ---------- Codex ----------

def test_every_codex_entry_runs_through_hookrun_with_a_qwk_budget_inside_its_timeout():
    from quantwright.lab import hookrun
    entries = list(codex_entries())
    assert len(entries) >= 9
    for event_name, _, h in entries:
        assert h["command"].startswith('cd "') and '"; python3 -I "' in h["command"] and "quantwright/lab/hookrun.py" in h["command"], h
        assert "qwk hook" not in h["command"] and "exit 2" not in h["command"] and "onFailure" not in h, h
        assert hookrun.QWK_TIMEOUT < h["timeout"], (event_name, h)
    import importlib.util
    spec = importlib.util.spec_from_file_location("qw_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    lockbox = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lockbox)
    for groups in lockbox.render_codex_hooks(ROOT, "tradingview")["hooks"].values():
        for h in (h for g in groups for h in g["hooks"]):
            assert "hookrun.py" in h["command"] and hookrun.QWK_TIMEOUT < h["timeout"], h


def test_a_qwk_that_exits_2_on_its_own_error_blocks_no_codex_entry(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    env = env_with(tmp_path, ARGPARSE_QWK)
    for event_name, target, h in codex_entries():
        code, out, err, _ = sh(h["command"], event(event_name, target, lab), env, lab, h["timeout"])
        assert code == 0 and '"deny"' not in out and '"block"' not in out, (h["command"], code, out, err)
        if "qwk" in err:  # the entries that reach qwk (the two MCP guards answer from the kit's own files)
            assert one_line(code, out, err) and "couldn't run (qwk exit 2)" in err, (h["command"], out, err)


def test_a_hung_qwk_ends_with_one_line_before_the_codex_entry_timeout(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    env = env_with(tmp_path, HUNG_QWK)
    [h] = [h for e, t, h in codex_entries() if e == "SessionStart" and t == "startup"]
    code, out, err, took = sh(h["command"], event("SessionStart", "startup", lab), env, lab, h["timeout"])
    assert one_line(code, out, err) and "couldn't run" in err and took < h["timeout"], (code, out, err, took)


def test_the_real_codex_denies_still_block_through_the_runner(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    env = env_with(tmp_path, REAL_QWK)
    [pre] = [h for e, t, h in codex_entries() if e == "PreToolUse" and t == "apply_patch"]
    [stop] = [h for e, t, h in codex_entries() if e == "Stop"]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ka"))
    from test_ka6_hooks import _dataset
    raw = _dataset({"QWK_HOME": env["QWK_HOME"]}, "db", "databento", "vendor rows")
    inbox = event("PreToolUse", "Bash", lab, tool_input={"command": f"cat {raw}"})
    code, out, err, _ = sh(pre["command"], inbox, env, lab, pre["timeout"])
    assert code == 0 and '"deny"' in out, (code, out, err)
    from quantwright.lab import graph
    graph.append(lab, "run", {"result": {"run_id": "run_7", "sharpe": 1.24}})
    code, out, err, _ = sh(stop["command"], event("Stop", "", lab, last_assistant_message="Sharpe 2.1 [observed: run_7]"),
                           env, lab, stop["timeout"])
    assert code == 0 and '"block"' in out and "match run run_7" in out, (code, out, err)


# ---------- Claude Code ----------

def test_a_hung_qwk_ends_with_one_line_before_the_claude_code_hook_timeout(tmp_path):
    """From a plugin copy with no package beside the launcher (so only the hung `qwk` is there to run)."""
    plugin = tmp_path / "plugin" / "hooks"
    plugin.mkdir(parents=True)
    for name in ("qw_launch.py", "hooks.json"):
        (plugin / name).write_text((ROOT / "hooks" / name).read_text(encoding="utf-8"), encoding="utf-8")
    doc = json.loads((plugin / "hooks.json").read_text(encoding="utf-8"))
    [h] = [h for g in doc["hooks"]["PostToolUse"] for h in g["hooks"] if h["command"].endswith(" h10")]
    env = env_with(tmp_path, HUNG_QWK)
    cmd = f'"{Path(sys.executable).as_posix()}" "{(plugin / "qw_launch.py").as_posix()}" h10'
    code, out, err, took = sh(cmd, event("PostToolUse", "Write", tmp_path), env, tmp_path, h["timeout"])
    assert one_line(code, out, err) and "couldn't run" in err and took < h["timeout"], (code, out, err, took)
