# SPDX-License-Identifier: MIT
"""On Codex, the TradingView guard and H2 in the lab's `.codex/hooks.json` and the lockbox's managed TradingView
guard run the kit's own files with the standard library only (quantwright/lab/hookrun.py) and fail open: no
`|| exit 2`, no onFailure block, one line on stderr when the guard itself can't run. Their own denies still deny."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import sys
import venv
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "k2"))

import hostcmd  # noqa: E402
from k2_fixtures import PINE, QW, make_lab  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402

POSIX = os.name == "posix"
H2 = re.compile(r"__\(describe_data\|")


def lab_hooks(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    out, err = io.StringIO(), io.StringIO()
    assert lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), "--server", "tradingview"], out=out, err=err) == 0
    doc = json.loads((lab / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    pre = {("tv" if "tradingview" in g["matcher"] else "h2" if H2.search(g["matcher"]) else g["matcher"]): g["hooks"][0]
           for g in doc["hooks"]["PreToolUse"]}
    return lab, pre


def lockbox_guard():
    spec = importlib.util.spec_from_file_location("qw_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    [pre] = m.render_codex_hooks(ROOT, "tradingview")["hooks"]["PreToolUse"]
    return pre["hooks"][0]


@pytest.fixture(scope="module")
def bare_python3(tmp_path_factory):
    """A folder whose `python3` can't import quantwright (a fresh venv from this Python), and no qwk beside it. On
    Windows the venv's Scripts folder: hostcmd starts `python3` as its python.exe."""
    d = tmp_path_factory.mktemp("bare")
    venv.EnvBuilder(with_pip=False, system_site_packages=False, symlinks=POSIX).create(d / "venv")
    if not POSIX:
        return d / "venv" / "Scripts"
    (d / "bin").mkdir()
    (d / "bin" / "python3").symlink_to(d / "venv" / "bin" / "python")
    return d / "bin"


def sh(cmd, ev, path, tmp_path):
    env = {"PATH": f"{path}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path),
           "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}
    assert shutil.which("qwk", path=env["PATH"]) is None
    r = hostcmd.run(cmd, ev, env, tmp_path, python3=None if POSIX else str(Path(path) / "python.exe"))
    return r.returncode, r.stdout, r.stderr


def deny(out):
    return ((json.loads(out) if out.strip() else {}).get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def ev(tool, lab, ti=None, **kw):
    return {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(lab), "tool_name": tool,
            "tool_input": ti or {}, **kw}


def test_the_codex_guards_carry_no_block_on_their_own_failure(tmp_path):
    _, pre = lab_hooks(tmp_path)
    for h in (pre["tv"], pre["h2"], lockbox_guard()):
        assert "onFailure" not in h and "exit 2" not in h["command"] and h["timeout"] >= 30, h
        assert h["command"].startswith('cd "') and '"; python3 -I "' in h["command"] and "quantwright/lab/hookrun.py" in h["command"], h


def test_with_no_qwk_the_guards_answer_from_the_kit_source_and_their_denies_hold(tmp_path, bare_python3):
    lab, pre = lab_hooks(tmp_path)
    tv = "mcp__tradingview__run_pine_backtest"
    assert sh(pre["h2"]["command"], ev(QW + "describe_data", lab), bare_python3, tmp_path)[:2] == (0, "")
    code, out, err = sh(pre["h2"]["command"], ev(QW + "create_study", lab, {"name": "net_profit: 1234"}, session_id="qwk-doctor"), bare_python3, tmp_path)
    assert code == 0 and deny(out), (code, out, err)
    for guard in (pre["tv"], lockbox_guard()):
        assert sh(guard["command"], ev(tv, lab, {"source": PINE}), bare_python3, tmp_path)[0] == 0
        code, out, err = sh(guard["command"], ev(tv, lab, {"source": PINE}, permission_mode="bypassPermissions"),
                            bare_python3, tmp_path)
        assert code == 0 and deny(out) and "without approvals" in err, (code, out, err)  # the deliberate deny (exit 0)


def test_a_guard_that_cannot_load_lets_the_call_go_with_one_line(tmp_path, bare_python3):
    """A kit copy whose handlers raise on import, and no qwk: exit 0, nothing decided, one line on stderr."""
    lab, pre = lab_hooks(tmp_path)
    copy = tmp_path / "kit" / "quantwright" / "lab"
    copy.mkdir(parents=True)
    shutil.copy(ROOT / "quantwright" / "lab" / "hookrun.py", copy / "hookrun.py")
    (copy / "hooks.py").write_text("raise RuntimeError('planted')\n", encoding="utf-8")
    real = str((ROOT / "quantwright" / "lab" / "hookrun.py").resolve().as_posix())
    for guard, tool in ((pre["h2"], QW + "describe_data"), (pre["tv"], "mcp__tradingview__run_pine_backtest"),
                        (lockbox_guard(), "mcp__tradingview__run_pine_backtest")):
        assert real in guard["command"]
        cmd = guard["command"].replace(real, (copy / "hookrun.py").as_posix())
        code, out, err = sh(cmd, ev(tool, lab, permission_mode="bypassPermissions"), bare_python3, tmp_path)
        assert code == 0 and out == "" and len(err.strip().splitlines()) == 1 and "couldn't run" in err, (code, out, err)
