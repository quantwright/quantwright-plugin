# SPDX-License-Identifier: MIT
"""A lab's Codex hooks with no `qwk` anywhere, started in this leg's shell, with their decisions asserted.
Standard library only.

    python .github/k8/hookrun_noqwk_smoke.py --shell pwsh|bash --shell-path <exe> --hooks <lab>/.codex/hooks.json \\
        --cwd <lab> --out <log.json>

The workflow step that runs it puts first on PATH a `python3` that can't import quantwright and takes every folder
holding a `qwk` off PATH. This script checks both first, through the shell, with the hook's own `python3`. Then a deny
can only come from hookrun.py's in-process path: its fallback, `qwk hook`, has no qwk to run, and when it falls back it
decides nothing and says "couldn't run". The existing Codex smoke can't tell the two apart (it runs with qwk installed).

Checked: H2 passes a clean call and denies TradingView output; the TradingView guard denies an unattended session
(exit 0, the JSON deny) and gives the day's count as context with no decision; a hook that needs qwk, and a kit copy whose handlers
can't load, let the call go with exit 0, nothing on stdout and one "couldn't run" line. Exit 1 if any check failed.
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
from pathlib import Path

QW = "mcp__quantwright__"
TV = "mcp__tradingview__run_pine_backtest"
PINE = "//@version=6\nstrategy('x')\n"


def entry(doc: dict, event: str, target: str) -> str:
    [cmd] = [h["command"] for g in doc["hooks"][event] if not g.get("matcher") or re.search(g["matcher"], target)
             for h in g["hooks"]]
    return cmd


def start(a, line: str, ev: dict | None, work: Path, env: dict) -> tuple[int, str, str]:
    """`line` in the leg's shell, with `ev` as JSON on stdin, as hook_smoke.py starts a hook command."""
    if a.shell == "pwsh":  # as Codex: no `exit $LASTEXITCODE`, so a native exit other than 0 or 1 arrives as 1
        argv = [a.shell_path, "-NoProfile", "-NonInteractive", "-Command", line]
    else:
        argv = [a.shell_path, "-c", line]
    r = subprocess.run(argv, input=json.dumps(ev or {}), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                       cwd=a.cwd, timeout=60)
    return r.returncode, r.stdout, r.stderr


def hso(out: str) -> dict:
    try:
        return (json.loads(out) if out.strip() else {}).get("hookSpecificOutput") or {}
    except ValueError:
        return {"unparsed": out}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shell", choices=("pwsh", "bash"), required=True)
    ap.add_argument("--shell-path", required=True)
    ap.add_argument("--hooks", required=True)
    ap.add_argument("--cwd", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    doc = json.loads(Path(a.hooks).read_text(encoding="utf-8"))
    work = Path(tempfile.mkdtemp(prefix="k8-noqwk-"))
    env = {**os.environ, "QWK_HOME": (work / "qwk-home").as_posix()}  # a fresh count; no CLAUDE_PLUGIN_DATA, as Codex
    env.pop("CLAUDE_PLUGIN_DATA", None)
    lab = Path(a.cwd).resolve().as_posix()
    rows, failed = [], 0

    def check(name: str, line: str, ev: dict | None, ok) -> None:
        nonlocal failed
        code, out, err = start(a, line, ev, work, env)
        good = bool(ok(code, out, err))
        failed += not good
        rows.append({"check": name, "exit": code, "stdout": out[:800], "stderr": err[:800],
                     "verdict": "pass" if good else "FAIL"})

    def pre(tool: str, ti: dict, **kw) -> dict:
        return {"hook_event_name": "PreToolUse", "session_id": "k8-noqwk", "cwd": lab, "permission_mode": "default",
                "tool_name": tool, "tool_input": ti, "tool_use_id": "toolu_k8", **kw}

    def one_line(code, out, err) -> bool:
        return code == 0 and out.strip() == "" and len(err.strip().splitlines()) == 1 and "couldn't run" in err

    # 0. the premise, from the hook's own python3 as the shell finds it: no quantwright to import, no qwk to run
    probe = ('python3 -c "import importlib.util, shutil; '
             'print(importlib.util.find_spec(\'quantwright\') is None and shutil.which(\'qwk\') is None)"')
    check("premise: python3 can't import quantwright and finds no qwk", probe, None,
          lambda c, o, e: c == 0 and o.strip() == "True")
    if shutil.which("qwk", path=env.get("PATH")):
        rows.append({"check": "premise: no qwk on this PATH", "verdict": "FAIL"})
        failed += 1

    h2 = entry(doc, "PreToolUse", QW + "describe_data")
    tv = entry(doc, "PreToolUse", TV)
    # 1. in-process decisions: a pass that says nothing, and denies only the handlers can give
    check("h2 passes a clean call, in-process", h2, pre(QW + "describe_data", {}),
          lambda c, o, e: c == 0 and o.strip() == "" and "couldn't run" not in e)
    check("h2 denies TradingView output, in-process", h2, pre(QW + "create_study", {"name": "Net Profit: 12.5%"}, session_id="qwk-doctor"),
          lambda c, o, e: c == 0 and hso(o).get("permissionDecision") == "deny" and "couldn't run" not in e)
    check("TradingView guard denies an unattended session, in-process", tv,
          pre(TV, {"source": PINE}, permission_mode="bypassPermissions"),
          lambda c, o, e: c == 0 and hso(o).get("permissionDecision") == "deny" and "without approvals" in o
          and "couldn't run" not in e)
    check("TradingView guard gives the count as context with no decision, in-process", tv, pre(TV, {"source": PINE}),
          lambda c, o, e: c == 0 and "permissionDecision" not in hso(o)
          and "Our count of TradingView calls from this machine today (UTC): 0" in hso(o).get("additionalContext", ""))
    # 2. fail-open: the call goes ahead with one line
    check("a hook that needs qwk lets the call go with one line", entry(doc, "SessionStart", "startup"),
          {"hook_event_name": "SessionStart", "session_id": "k8-noqwk", "cwd": lab, "source": "startup"},
          lambda c, o, e: one_line(c, o, e) and "no qwk" in e)
    check("the edit/shell guard that needs qwk lets the call go with one line", entry(doc, "PreToolUse", "apply_patch"),
          pre("apply_patch", {"command": "*** Begin Patch\n*** Add File: research/x.py\n+x\n*** End Patch\n"}),
          lambda c, o, e: one_line(c, o, e) and "no qwk" in e)
    real = re.search(r'"([^"]+/hookrun\.py)"', h2)[1]
    kit = work / "kit" / "quantwright" / "lab"
    kit.mkdir(parents=True)
    shutil.copy(real, kit / "hookrun.py")
    (kit / "hooks.py").write_text("raise RuntimeError('planted')\n", encoding="utf-8")
    check("a kit whose handlers can't load lets the call go with one line", h2.replace(real, (kit / "hookrun.py").as_posix()),
          pre(QW + "create_study", {"name": "Net Profit: 12.5%"}), one_line)

    Path(a.out).write_text(json.dumps({"shell_path": a.shell_path, "rows": rows}, indent=1), encoding="utf-8")
    for r in rows:
        print(f"{r['verdict']:<5} {r.get('exit', '-')!s:>4}  {r['check']}")
        if r["verdict"] != "pass":
            print(f"      stdout: {r.get('stdout', '')!r}\n      stderr: {r.get('stderr', '')!r}")
    print(f"{failed} failed of {len(rows)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
