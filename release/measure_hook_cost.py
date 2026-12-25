# SPDX-License-Identifier: MIT
"""What the bundled hooks cost per tool call. `python3 release/measure_hook_cost.py [N] [--vs-sh OLD_GATE.sh]`.

For each simulated tool call it picks the hooks.json entries Claude Code would run (event + matcher), runs each command
the way Claude Code does (through a shell, the gate or hooks/qw_launch.py, a counting `qwk` on PATH) N times, and prints
hook commands launched, Python starts (gate or launcher, counted by a shim), `qwk` launches (the handlers) and the
median and p90 milliseconds per call.

`--vs-sh OLD_GATE.sh` times a call to another MCP server through the old shell gate (`sh OLD_GATE.sh`) and through
hooks.json's gate, N times each, taking turns so both see the same machine load, with no shims on PATH.
Nothing is sent anywhere; the counting qwk runs this checkout's own source.
"""
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CALLS = [  # (label, event, tool name, tool input)
    ("other MCP server, before", "PreToolUse", "mcp__github__list_issues", {}),
    ("other MCP server, after", "PostToolUse", "mcp__github__list_issues", {}),
    ("TradingView, before", "PreToolUse", "mcp__tradingview__run_pine_backtest", {"source": "//@version=6\nstrategy('x')"}),
    ("TradingView, after", "PostToolUse", "mcp__tradingview__run_pine_backtest", {"source": "//@version=6\nstrategy('x')"}),
    ("QuantWright, before", "PreToolUse", "mcp__quantwright__describe_data", {}),
    ("QuantWright, after", "PostToolUse", "mcp__quantwright__describe_data", {}),
    ("Bash, before", "PreToolUse", "Bash", {"command": "ls"}),
    ("Read, before", "PreToolUse", "Read", {"file_path": "x.py"}),
]


def selected(doc, event, tool):
    for g in doc["hooks"].get(event, []):
        m = g.get("matcher")
        if m is None or re.search(m, tool):
            for h in g["hooks"]:
                yield h["command"]


def stats(ms):
    """(median, p90) of a list of milliseconds."""
    return statistics.median(ms), statistics.quantiles(ms, n=10, method="inclusive")[-1] if len(ms) > 1 else ms[0]


def vs_sh(n, old_gate, env, cwd):
    """The old shell gate and hooks.json's gate on a call to another MCP server, in turns."""
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    new = next(selected(doc, "PreToolUse", "mcp__github__list_issues"))
    name = new.split()[-1]
    old = f'sh "{old_gate}" {name}'
    raw = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "mcp__github__list_issues", "tool_input": {},
                      "session_id": "s", "cwd": str(cwd)})
    times = {old: [], new: []}
    for _ in range(n):
        for c in (old, new):
            t0 = time.perf_counter()
            r = subprocess.run(c, shell=True, input=raw, text=True, capture_output=True, env=env, cwd=cwd)
            times[c].append((time.perf_counter() - t0) * 1000)
            assert r.returncode == 0 and r.stdout == "", (c, r.returncode, r.stdout, r.stderr)
    print(f"other MCP server, gate only, {n} runs each, in turns; load {os.getloadavg()[0]:.2f}")
    print(f"{'gate':10} {'median ms':>10} {'p90 ms':>8}")
    for label, c in (("sh", old), ("python", new)):
        med, p90 = stats(times[c])
        print(f"{label:10} {med:>10.1f} {p90:>8.1f}")


def main(n, old_gate=None):
    if old_gate:
        tmp = Path(tempfile.mkdtemp(prefix="qw-hookcost-"))
        try:
            vs_sh(n, Path(old_gate).resolve(), {**os.environ, "CLAUDE_PLUGIN_ROOT": str(ROOT)}, tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    tmp = Path(tempfile.mkdtemp(prefix="qw-hookcost-"))
    try:
        bindir = tmp / "bin"
        bindir.mkdir()
        log = tmp / "qwk-launches.log"
        shim = bindir / "qwk"
        shim.write_text(f'#!/bin/sh\necho qwk >> "{log}"\nPYTHONPATH="{ROOT}" exec {sys.executable} -m quantwright "$@"\n')
        shim.chmod(0o755)
        # counts every `python3 ...` a hook command starts (the gate or the launcher). It runs the base interpreter, not
        # a venv's: `uv run` puts its interpreter's folder first on PATH, and a venv's own qwk there would go uncounted.
        pyshim = bindir / "python3"
        pyshim.write_text(f'#!/bin/sh\necho py >> "{log}"\nexec {os.path.realpath(sys.executable)} "$@"\n')
        pyshim.chmod(0o755)
        (tmp / "home").mkdir()
        env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(tmp / "home"),
               "QWK_HOME": str(tmp / "qwk"), "CLAUDE_PLUGIN_ROOT": str(ROOT), "CLAUDE_PLUGIN_DATA": str(tmp / "data")}
        print(f"{'call':28} {'hook commands':>13} {'python starts':>14} {'qwk launches':>13} {'median ms':>10} {'p90 ms':>8}")
        for label, event, tool, ti in CALLS:
            cmds = list(selected(doc, event, tool))
            raw = json.dumps({"hook_event_name": event, "tool_name": tool, "tool_input": ti, "session_id": "s",
                              "cwd": str(tmp)})
            log.write_text("")
            ms = []
            for _ in range(n):
                t0 = time.perf_counter()
                for c in cmds:
                    subprocess.run(c, shell=True, input=raw, text=True, capture_output=True, env=env, cwd=tmp)
                ms.append((time.perf_counter() - t0) * 1000)
            starts = log.read_text().split()
            med, p90 = stats(ms)
            print(f"{label:28} {len(cmds):>13} {starts.count('py') // n:>14} {starts.count('qwk') // n:>13} "
                  f"{med:>10.0f} {p90:>8.0f}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    old = None
    if "--vs-sh" in args:
        i = args.index("--vs-sh")
        old = args[i + 1]
        del args[i:i + 2]
    main(int(args[0]) if args else 10, old)
