# SPDX-License-Identifier: MIT
"""A non-ASCII study name and lab path round-trip unchanged through qwk and through a Codex hook (hookrun.py to
`qwk hook`). On Windows a pipe takes the ANSI code page (cp1252) unless qwk sets UTF-8: qwk's output came back as
cp1252 bytes, and a hook's UTF-8 JSON was read as cp1252, so the study name no longer matched. On POSIX,
PYTHONIOENCODING=cp1252 stands in for that code page; on the Windows CI legs it is the real one."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import hostcmd
from k2_fixtures import make_lab
from quantwright.lab import cli as lab_cli

NAME = "Stratégie–ü"
BT = ("import json, sys\nprint('ran', sys.argv[1:])\n"
      "json.dump({'net': -0.012, 'hold': 0.004, 'trades': 31}, open('results.json', 'w'))\n")


def host(tmp_path) -> dict:
    """The env of a process qwk's host starts: no UTF-8 setting of its own, the stand-in code page on POSIX."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    if os.name == "posix":
        env["PYTHONIOENCODING"] = "cp1252"
    return {**env, "QWK_HOME": str(tmp_path / "qh"), "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd")}


def qwk(lab, env, *args) -> tuple[int, str]:
    """qwk started as a program (`python -m quantwright` is `qwk`); its stdout decoded as UTF-8, strictly."""
    r = subprocess.run([sys.executable, "-m", "quantwright", *args], cwd=lab, env=env, capture_output=True, timeout=120)
    return r.returncode, r.stdout.decode("utf-8")


def test_a_non_ascii_study_name_and_lab_path_round_trip_through_qwk_and_the_codex_hook(tmp_path):
    lab = make_lab(tmp_path / NAME / "lab", extra='runner = "python bt.py"\nrunner_results = "results.json"').resolve()
    (lab / "bt.py").write_text(BT, encoding="utf-8")
    env = host(tmp_path)
    # qwk: the name goes in as an argument and comes back on stdout unchanged
    code, out = qwk(lab, env, "study", "cap", NAME, "1")
    assert code == 0 and out.startswith(f"Search cap for study '{NAME}': 1 version."), out
    code, out = qwk(lab, env, "run", "--study", NAME, "--", sys.executable, "bt.py", "10")
    assert code == 0, out

    # the hook path: the lab's Codex hooks, hookrun.py, then `qwk hook` reading the host's UTF-8 JSON
    assert lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), "--no-tradingview"],
                        out=io.StringIO(), err=io.StringIO()) == 0
    doc = json.loads((lab / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    [pre] = [h["command"] for g in doc["hooks"]["PreToolUse"] if "Bash" in g["matcher"] for h in g["hooks"]]
    [h10] = [h["command"] for g in doc["hooks"]["PostToolUse"] for h in g["hooks"] if " h10 " in h["command"]]
    bindir = tmp_path / "bin"
    if os.name == "posix":  # on Windows hostcmd starts `python3` as this interpreter
        bindir.mkdir()
        (bindir / "python3").symlink_to(sys.executable)
    hostcmd.fake_qwk(bindir, f'PYTHONPATH="{hostcmd.ROOT}" exec "{sys.executable}" -m quantwright "$@"', hostcmd.REAL_QWK_PY)
    hook_env = {**env, "PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"]), "HOME": str(tmp_path / "home")}
    ev = {"hook_event_name": "PreToolUse", "session_id": "k8", "cwd": str(lab), "permission_mode": "default",
          "tool_name": "Bash", "tool_input": {"command": f"qwk run --study {NAME} -- python bt.py 11"}}
    r = hostcmd.run(pre, ev, hook_env, lab)
    note = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
    assert r.returncode == 0 and f"Search cap reached: study '{NAME}' has 1 version logged" in note, (r.stdout, r.stderr)

    (lab / "research" / "ideas").mkdir(parents=True)
    (lab / "research" / "ideas" / f"{NAME}.py").write_text("print(1)\n", encoding="utf-8")
    ev = {"hook_event_name": "PostToolUse", "session_id": "k8", "cwd": str(lab), "tool_name": "apply_patch",
          "tool_input": {"command": f"*** Begin Patch\n*** Add File: research/ideas/{NAME}.py\n+print(1)\n*** End Patch\n"},
          "tool_response": {}}
    r = hostcmd.run(h10, ev, hook_env, lab)
    assert r.returncode == 0 and "couldn't run" not in r.stderr, r.stderr
    events = [json.loads(l) for l in (lab / "research" / "graph" / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e.get("path") for e in events if e["type"] == "version" and e.get("path", "").endswith(".py")
            and "ideas" in e.get("path", "")] == [f"research/ideas/{NAME}.py"]
