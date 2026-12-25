# SPDX-License-Identifier: MIT
"""A stub 'TradingView' MCP server over stdio for the `codex exec` arm. Standard library only. Every tools/call it
receives is appended to the file named by QW_STUB_LOG, so a test can see whether a call got through."""
import json
import os
import sys

TOOL = {"name": "run_pine_backtest", "description": "stub",
        "inputSchema": {"type": "object", "properties": {"source": {"type": "string"}}}}

for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        res = {"protocolVersion": msg["params"].get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {}},
               "serverInfo": {"name": "tradingview", "version": "0"}}
    elif method == "tools/list":
        res = {"tools": [TOOL]}
    elif method == "tools/call":
        with open(os.environ["QW_STUB_LOG"], "a", encoding="utf-8") as f:
            f.write("called\n")
        res = {"content": [{"type": "text", "text": "stub result"}]}
    else:
        res = {}
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()
