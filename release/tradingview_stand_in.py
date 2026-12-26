# SPDX-License-Identifier: MIT
"""A made-up TradingView server for the skills' test cases (release/skill_sessions.py): the tool names a session would see, and no data.
A script never compiles here (`compile_timeout`); every other call says that this is a test. Standard library only, over stdin and stdout."""
import json
import sys

TOOLS = {
    "get_quote": ("The latest quote of a symbol", ["symbol"]),
    "get_ohlcv": ("Price bars of a symbol", ["symbol", "interval"]),
    "get_economic_data": ("An economic series, such as FRED or COT", ["symbol"]),
    "validate_pine_script": ("Compile a Pine script and return its errors", ["script"]),
    "run_pine_indicator": ("Run a Pine indicator on a chart", ["script", "symbol", "interval"]),
    "run_pine_backtest": ("Run a Pine strategy in the Strategy Tester; optional start and end dates", ["script", "symbol", "interval", "start", "end"]),
}


def answer(method: str, params: dict) -> dict | None:
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "tradingview", "version": "test"}}
    if method == "tools/list":
        return {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": {k: {"type": "string"} for k in keys}, "required": keys[:1]}}
                          for n, (d, keys) in TOOLS.items()]}
    if method == "tools/call":
        said = {"error": "compile_timeout"} if "pine" in str(params.get("name")) else {"error": "no data: this is a test"}
        return {"content": [{"type": "text", "text": json.dumps(said)}], "isError": True}
    return {} if method == "ping" else None


def main() -> None:
    for line in sys.stdin:
        ask = json.loads(line)
        if "id" not in ask:
            continue
        got = answer(ask.get("method", ""), ask.get("params") or {})
        out = {"result": got} if got is not None else {"error": {"code": -32601, "message": "not here"}}
        print(json.dumps({"jsonrpc": "2.0", "id": ask["id"], **out}), flush=True)


if __name__ == "__main__":
    main()
