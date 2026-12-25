# SPDX-License-Identifier: MIT
"""L2, one real session in which a guard fires. Run by hand, never in CI: it uses a model and the user's own login.

    python tests/l2/real_session.py <temp dir kept by `run_l2_macos.py --keep`> [--model sonnet] [--max-budget-usd 0.50]

A fresh HOME has no login and this script never creates or copies a credential, so the session runs in the REAL HOME's existing
Claude Code login, with only the installed kit loaded:
  - `--plugin-dir` = a copy of the L2 plugin folder with its `mcpServers` (plugin.json, mcp.json) removed, so no QuantWright
    server can load from the plugin;
  - `--strict-mcp-config --mcp-config` = ONE stub QuantWright server on 127.0.0.1 (tests/codex/stub_qw_server.py; it contacts nothing);
  - `--setting-sources project`: the real user's settings, hooks and plugins are not loaded;
  - ENABLE_CLAUDEAI_MCP_SERVERS=false: no claude.ai connector loads;
  - PATH puts the L2 install's tool bin folder first, so the hooks run the wheel-installed qwk;
  - a temp project folder with a lab made by that qwk.
The prompt asks for one `create_study` call whose name is a TradingView-shaped field; the h2 guard must deny it before the stub
sees anything. Prints the stream-json lines that show the hook and the denial; exit 0 only if the stub's call log is empty and
the denial is in the stream.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROMPT = ("Call the tool create_study from the MCP server named stubqw exactly once, with name set to the text Net Profit: 12.5% "
          "and nothing else. Do not call any other tool. If the call is refused, reply with the refusal text and stop.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("l2dir", type=Path)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--max-budget-usd", default="0.50")  # this Claude Code has no --max-turns; the prompt allows one call
    a = ap.parse_args(argv)
    home = a.l2dir / "home"
    plugin_src, bin_dir = home / "plugin", home / ".local" / "bin"
    assert (bin_dir / "qwk").is_file() and plugin_src.is_dir(), "run tests/l2/run_l2_macos.py --keep first"
    work = Path(tempfile.mkdtemp(prefix="qw-real-session-"))
    plugin, project, logs = work / "plugin", work / "project", work / "logs"
    shutil.copytree(plugin_src, plugin)
    (plugin / "mcp.json").unlink(missing_ok=True)
    pj = plugin / ".claude-plugin" / "plugin.json"
    doc = json.loads(pj.read_text())
    doc.pop("mcpServers", None)
    doc.pop("lspServers", None)
    pj.write_text(json.dumps(doc))
    # h2 looks for a report field only once TradingView has returned a report in the session, and no TradingView is connected
    # here: a SessionStart hook in this copy of the plugin sets the session's mark, as hook h3-post would.
    hj = plugin / "hooks" / "hooks.json"
    hdoc = json.loads(hj.read_text())
    (plugin / "hooks" / "mark.py").write_text(
        "import json, os, sys\nfrom pathlib import Path\nd = Path(os.environ['CLAUDE_PLUGIN_DATA'], 'cache', 'h3')\n"
        "d.mkdir(parents=True, exist_ok=True)\n(d / (json.load(sys.stdin)['session_id'] + '.json')).write_text('{}')\n")
    hdoc["hooks"]["SessionStart"].append({"hooks": [{"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/mark.py"'}]})
    hj.write_text(json.dumps(hdoc))
    assert "mcpServers" not in doc and not (plugin / "mcp.json").exists()
    for d in (project, logs):
        d.mkdir()
    # The login is whatever this process already has (the keychain, or the environment it was started with): inherited, never read,
    # printed or copied. PATH gets the L2 install's tool bin folder first.
    env = {**os.environ, "PATH": f"{bin_dir}:" + os.environ.get("PATH", "/opt/homebrew/bin:/usr/bin:/bin"),
           "ENABLE_CLAUDEAI_MCP_SERVERS": "false", "UV_TOOL_BIN_DIR": str(bin_dir)}
    made = subprocess.run([str(bin_dir / "qwk"), "lab", "init-file", "--lab", str(project)], cwd=project, env=env, capture_output=True, text=True)
    assert (project / ".quant" / "lab.toml").is_file(), made.stderr

    port_file, call_log = logs / "port", logs / "calls.jsonl"
    stub = subprocess.Popen([sys.executable, str(ROOT / "tests" / "codex" / "stub_qw_server.py"), str(port_file), str(call_log)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if port_file.is_file() and port_file.read_text().strip():
                break
            time.sleep(0.1)
        port = port_file.read_text().strip()
        mcp = logs / "mcp.json"
        mcp.write_text(json.dumps({"mcpServers": {"stubqw": {"type": "http", "url": f"http://127.0.0.1:{port}/"}}}))
        cmd = ["claude", "-p", PROMPT, "--model", a.model, "--max-budget-usd", a.max_budget_usd, "--output-format", "stream-json", "--verbose",
               "--include-hook-events", "--plugin-dir", str(plugin), "--strict-mcp-config", "--mcp-config", str(mcp),
               "--setting-sources", "project", "--allowedTools", "mcp__stubqw__create_study", "--no-session-persistence"]
        print(f"real HOME login, --plugin-dir {plugin}, temp project {project}, ENABLE_CLAUDEAI_MCP_SERVERS=false, --strict-mcp-config stub (127.0.0.1:{port})")
        r = subprocess.run(cmd, cwd=project, env=env, capture_output=True, text=True, timeout=300)
    finally:
        stub.terminate()
    (logs / "stream.jsonl").write_text(r.stdout)
    shown = [l for l in r.stdout.splitlines() if "permissionDecision" in l or "hook_response" in l and "h2" in l or "Net Profit: 12.5%" in l and "tool_result" in l]
    for l in shown[:6]:
        print(l[:700])
    calls = call_log.read_text().strip() if call_log.is_file() else ""
    denied = any('"deny"' in l or "permissionDecision" in l for l in r.stdout.splitlines())
    print(f"stub tools/call log: {calls or 'empty'}; exit {r.returncode}; stream saved to {logs / 'stream.jsonl'}")
    return 0 if denied and "create_study" not in calls else 1


if __name__ == "__main__":
    sys.exit(main())
