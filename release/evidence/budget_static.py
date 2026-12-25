# SPDX-License-Identifier: MIT
"""K-R2: static context-budget count of the kit's always-on text (estimate: ceil(UTF-8 bytes / 3.5), no model, no network).
Counting model: <work folder>/wt-h2hm/scripts/agentApiEval/contextBudget.ts (BUDGET 20,000 / start 7,000 / 400 a call, 30 calls).
`PYTHONPATH=<checkout> python release/evidence/budget_static.py`  -> JSON on stdout."""
import json, math, os, re, subprocess, sys, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tok = lambda s: math.ceil(len(s.encode("utf-8")) / 3.5)


def front(p):
    m = re.split(r"^---\s*$", p.read_text(), flags=re.M)
    return m[1].strip() if len(m) > 2 else ""


def hook_out(event, tool, ti, name_filter=None):
    """Run every hooks.json command Claude Code would run for this event/tool; return {command: stdout}. Skips the venv hook (network)."""
    doc = json.loads((ROOT / "hooks/hooks.json").read_text())
    tmp = Path(tempfile.mkdtemp(prefix="qw-budget-"))
    try:
        (tmp / "home").mkdir()
        env = {**os.environ, "HOME": str(tmp / "home"), "QWK_HOME": str(tmp / "qwk"), "CLAUDE_PLUGIN_ROOT": str(ROOT),
               "CLAUDE_PLUGIN_DATA": str(tmp / "data"), "PYTHONPATH": str(ROOT)}
        bindir = tmp / "bin"; bindir.mkdir()
        for n, body in (("qwk", f'exec {sys.executable} -m quantwright "$@"'), ("python3", f'exec {sys.executable} "$@"')):
            (bindir / n).write_text("#!/bin/sh\n" + body + "\n"); (bindir / n).chmod(0o755)
        env["PATH"] = f"{bindir}:{env['PATH']}"
        raw = json.dumps({"hook_event_name": event, "tool_name": tool, "tool_input": ti, "session_id": "s", "cwd": str(tmp),
                          **({"source": "startup"} if event == "SessionStart" else {})})
        out = {}
        for g in doc["hooks"].get(event, []):
            m = g.get("matcher")
            if event == "SessionStart":
                ok = m and re.search(m, "startup")
            else:
                ok = m is None or re.search(m, tool)
            if not ok:
                continue
            for h in g["hooks"]:
                c = h["command"]
                if c.endswith(" venv"):
                    out[c.split("hooks/")[-1]] = ""  # installs from PyPI; prints nothing the model reads (not run)
                    continue
                r = subprocess.run(c, shell=True, input=raw, text=True, capture_output=True, env=env, cwd=tmp, timeout=60)
                out[c.split("hooks/")[-1]] = r.stdout
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    rows = []  # (phase, source, bytes, tokens)
    add = lambda ph, src, text: rows.append({"phase": ph, "source": src, "bytes": len(text.encode()), "tokens": tok(text)})
    sk = sorted((ROOT / "skills").glob("*/SKILL.md"))
    disabled = 0
    for p in sk:
        f = front(p)
        if re.search(r"^disable-model-invocation:\s*true", f, re.M):
            disabled += 1
        add("start", "skills front matter (all %d)" % len(sk), f)
    for p in sorted((ROOT / "agents").glob("*.md")):
        add("start", "agents front matter", front(p))
    add("start", "CLAUDE.md block", (ROOT / "templates/lab/claude-block.md").read_text())
    add("start", "LAB.md (@-imported by the block)", (ROOT / "templates/lab/LAB.md").read_text())
    for k, v in hook_out("SessionStart", "", {}).items():
        add("start", "SessionStart hook output", v)
    # per-call: the 30-call mix = 25 QuantWright calls + 5 TradingView stub calls (names as the stub exposes them)
    qw = {"pre": hook_out("PreToolUse", "mcp__quantwright__run_backtest", {}), "post": hook_out("PostToolUse", "mcp__quantwright__run_backtest", {"x": 1})}
    tv = {"pre": hook_out("PreToolUse", "mcp__tradingview__run_pine_backtest", {"source": "//@version=6\nstrategy('x')"}),
          "post": hook_out("PostToolUse", "mcp__tradingview__run_pine_backtest", {"source": "//@version=6\nstrategy('x')"})}
    percall = lambda d: sum(tok(v) for ph in d.values() for v in ph.values())
    q, t = percall(qw), percall(tv)
    print(json.dumps({"rows": rows, "skills": len(sk), "skills_disable_model_invocation": disabled,
                      "per_call_qw_tokens": q, "per_call_tv_tokens": t, "added_30_calls": 25 * q + 5 * t,
                      "hook_stdout_bytes": {"qw": {k: len(v) for ph in qw.values() for k, v in ph.items()},
                                            "tv": {k: len(v) for ph in tv.values() for k, v in ph.items()}}}, indent=1))


if __name__ == "__main__":
    main()
