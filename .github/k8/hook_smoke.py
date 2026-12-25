# SPDX-License-Identifier: MIT
"""Windows hook smoke: start every hooks/hooks.json command the way Claude Code would on this leg's shell, with one
plausible event on stdin, and record exit code, time and output. Standard library only.

    python .github/k8/hook_smoke.py --shell pwsh|bash --shell-path <exe> --out <log.json>
    python .github/k8/hook_smoke.py ... --hooks <lab>/.codex/hooks.json --cwd <lab>   # the lab's Codex hooks

With --hooks and --cwd it starts the hooks of another file (a lab's `.codex/hooks.json`, written by
`qwk lab codex-hook install`) with that lab as the project folder.

A command passes when it exits 0 inside its hooks.json timeout, prints nothing, plain text, or one JSON object, and did
not fail open (its own "needs `qwk`" or "couldn't run" line): on this host the kit is installed, so every handler must run.
The `venv` hook is skipped (it installs from PyPI). A `python3 ...` hook on a host with no `python3` is recorded as
the README's known limit ("the other hooks need a working python3"), not as a failure. Exit 1 if any command failed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = {  # one tool per kind; the first whose name the matcher finds is used
    "mcp__plugin_quantwright_quantwright__describe_data": {},
    "mcp__plugin_quantwright_quantwright__run_held_out_test": {},
    "mcp__tradingview__run_pine_backtest": {"source": "//@version=6\nstrategy('x')\n"},
    "apply_patch": {"command": "*** Begin Patch\n*** Add File: notes2.txt\n+x\n*** End Patch\n"},
    "Write": {"file_path": "notes.txt", "content": "x"},
    "Read": {"file_path": "notes.txt"},
    "Bash": {"command": "echo hi"},
    "PowerShell": {"command": "Write-Output hi"},
    "ExitPlanMode": {},
}


def event(name: str, matcher: str, cwd: str) -> dict:
    ev = {"hook_event_name": name, "session_id": "k8-smoke", "cwd": cwd, "permission_mode": "default"}
    if name == "SessionStart":
        src = next((s for s in ("startup", "resume", "clear", "compact") if re.search(matcher or ".", s)), "startup")
        return {**ev, "source": src}
    if name == "Stop":
        return {**ev, "stop_hook_active": False, "last_assistant_message": "ok", "background_tasks": [],
                "session_crons": []}
    tool = next(t for t in TOOLS if re.search(matcher, t))
    ti = {k: (str(Path(cwd) / v) if k == "file_path" else v) for k, v in TOOLS[tool].items()}
    ev = {**ev, "tool_name": tool, "tool_input": ti, "tool_use_id": "toolu_k8"}
    if name == "PostToolUse":
        ev["tool_response"] = {"plan": "k8 smoke plan"} if tool == "ExitPlanMode" else {"ok": True}
    if name == "PostToolUseFailure":
        ev["error"] = "k8 smoke failure"
    return ev


FAILED_OPEN = re.compile(r"guard needs `qwk`|couldn't run|can't run")


def output_ok(out: str) -> bool:
    s = out.strip()
    if not s.startswith("{"):
        return True  # nothing, or plain text
    try:
        return isinstance(json.loads(s), dict)
    except ValueError:
        return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shell", choices=("pwsh", "bash"), required=True)
    ap.add_argument("--shell-path", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--hooks", default=str(ROOT / "hooks" / "hooks.json"))
    ap.add_argument("--cwd", help="the project folder (default: a new empty one)")
    a = ap.parse_args(argv)
    doc = json.loads(Path(a.hooks).read_text(encoding="utf-8"))
    work = Path(tempfile.mkdtemp(prefix="k8-smoke-"))
    cwd, data = (Path(a.cwd).resolve() if a.cwd else work / "project"), work / "plugin-data"
    cwd.mkdir(exist_ok=True)
    data.mkdir()
    (cwd / "notes.txt").write_text("x\n", encoding="utf-8")
    env = {**os.environ, "CLAUDE_PLUGIN_ROOT": ROOT.as_posix(), "CLAUDE_PLUGIN_DATA": data.as_posix(),
           "CLAUDE_PROJECT_DIR": cwd.as_posix(), "UV_OFFLINE": "1"}
    py3 = shutil.which("python3")
    rows, failed = [], 0
    for name, groups in doc["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                cmd = h["command"]
                hook = re.search(r'\.py"\s+(\S+)', cmd)[1]  # the hook names after the script's path
                row = {"event": name, "matcher": g.get("matcher", ""), "hook": hook, "shell": a.shell,
                       "timeout_s": h.get("timeout", 600)}
                if hook == "venv":
                    rows.append({**row, "verdict": "skipped: installs from PyPI"})
                    continue
                if "; python3 " in cmd and not py3:
                    rows.append({**row, "verdict": "known limit: no python3 on PATH (README, Windows line)"})
                    continue
                line = cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix())
                if a.shell == "pwsh":
                    argv2 = [a.shell_path, "-NoProfile", "-NonInteractive", "-Command", line]
                else:
                    argv2 = [a.shell_path, "-c", line]
                t0 = time.monotonic()
                try:
                    r = subprocess.run(argv2, input=json.dumps(event(name, g.get("matcher", ""), cwd.as_posix())),
                                       capture_output=True, text=True, env=env, cwd=cwd,
                                       timeout=row["timeout_s"])
                    rc, out, err = r.returncode, r.stdout, r.stderr
                except subprocess.TimeoutExpired:
                    rc, out, err = None, "", "timed out"
                secs = round(time.monotonic() - t0, 2)
                ok = rc == 0 and output_ok(out) and not FAILED_OPEN.search(out + err)
                failed += not ok
                rows.append({**row, "exit": rc, "seconds": secs, "stdout": out[:600], "stderr": err[:600],
                             "verdict": "pass" if ok else "FAIL"})
    Path(a.out).write_text(json.dumps({"python3": py3, "shell_path": a.shell_path, "rows": rows}, indent=1),
                           encoding="utf-8")
    for r in rows:
        print(f"{r['verdict']:<8} {r['event']:<18} {r['hook']:<55} {r.get('exit', '-')!s:>4} {r.get('seconds', '-')}")
    print(f"{failed} failed of {len(rows)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
