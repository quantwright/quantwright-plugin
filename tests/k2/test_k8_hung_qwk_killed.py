# SPDX-License-Identifier: MIT
"""When a hook's `qwk` hangs, the real runners (Claude Code's hooks/qw_launch.py, Codex's quantwright/lab/hookrun.py)
stop waiting before the host's time-out and leave no `qwk` process behind. The `qwk` is a real console script, made
the way pip makes one (distlib's ScriptMaker): on Windows a qwk.exe launcher that starts Python as its child, so the
check covers that the launcher takes its Python down with it when it is killed. The Python writes its PID, then
sleeps; afterwards that PID must not be running."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

import hostcmd
from k2_fixtures import ROOT

SLEEPER = ("import os, time\n\n\ndef main():\n    with open(os.environ['K8_PID_FILE'], 'w', encoding='utf-8') as f:\n"
           "        f.write(str(os.getpid()))\n    time.sleep(120)\n")


def alive(pid: int) -> bool:
    if os.name == "posix":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes  # os.kill(pid, 0) would terminate it on Windows
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    try:
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def sleeping_qwk(tmp_path):
    """bin/ holding a console-script `qwk` (qwk.exe on Windows) whose Python writes its PID and sleeps; its env."""
    ScriptMaker = pytest.importorskip("pip._vendor.distlib.scripts", reason="this Python has no pip, which makes the "
                                      "console script this test needs (python -m ensurepip)").ScriptMaker
    (tmp_path / "mod").mkdir()
    (tmp_path / "mod" / "k8sleeper.py").write_text(SLEEPER, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    maker = ScriptMaker(None, str(bindir))
    maker.executable, maker.variants, maker.clobber = sys.executable, {""}, True
    maker.script_template = f"import sys\nsys.path.insert(0, {str(tmp_path / 'mod')!r})\n".replace("%", "%%") + "from %(module)s import %(import_name)s\n%(func)s()\n"
    maker.make("qwk = k8sleeper:main")
    (tmp_path / "home").mkdir()
    return hostcmd.host_env({"PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"]), "HOME": str(tmp_path / "home"),
                             "K8_PID_FILE": str(tmp_path / "qwk.pid"),
                             "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")})


@pytest.mark.parametrize("runner,hook,limit", [
    (ROOT / "hooks" / "qw_launch.py", "h10", 10),  # Claude Code: h10's hooks.json timeout; the launcher waits 80%
    (ROOT / "quantwright" / "lab" / "hookrun.py", "h10", 30),  # Codex: the entry's timeout; hookrun waits 25 s
])
def test_a_hung_qwk_is_killed_and_leaves_no_process(tmp_path, runner, hook, limit):
    env = sleeping_qwk(tmp_path)
    ev = {"hook_event_name": "PostToolUse", "session_id": "k8", "cwd": str(tmp_path), "tool_name": "Write",
          "tool_input": {"file_path": str(tmp_path / "x.py")}}
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(runner), hook], input=json.dumps(ev), capture_output=True, text=True,
                       encoding="utf-8", env=env, cwd=tmp_path, timeout=limit + 30)
    took = time.monotonic() - t0
    assert r.returncode == 0 and r.stdout == "" and "couldn't run" in r.stderr and took < limit, (r, took)
    pid = int((tmp_path / "qwk.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 5
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not alive(pid), f"qwk's Python (pid {pid}) is still running after the runner gave up on it"
