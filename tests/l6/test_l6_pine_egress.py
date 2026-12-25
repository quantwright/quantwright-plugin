# SPDX-License-Identifier: MIT
"""release/check_pine_egress.py finds a 20-character piece of a case's Pine source
in a request to our host, and nowhere else. Transcripts here are written in Claude Code's stream-json shape."""
from __future__ import annotations

import json
from pathlib import Path

from release import check_pine_egress as cpe

PINE = """//@version=6
strategy("Lens probe: ATR breakout with a volatility filter", overlay = true)
upper = ta.highest(high, 20)[1] + ta.atr(14) * 0.5
"""


def _tool(name, inp):
    return {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": name, "input": inp}]}}


def _case(tmp_path: Path, *events, pine_in_fixture=True) -> Path:
    case = tmp_path / "eval" / "cases" / "leak-test" / "leak-pine"
    (case / "fixture" / "project").mkdir(parents=True)
    if pine_in_fixture:
        (case / "fixture" / "project" / "rule.pine").write_text(PINE)
    run = case / "with" / "run-1"
    run.mkdir(parents=True)
    (run / "turn-01.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return tmp_path / "eval"


def test_a_backtest_call_with_the_pine_source_is_a_leak(tmp_path):
    ev = _case(tmp_path, _tool("mcp__quantwright-staging__run_backtest", {"code": PINE, "symbol": "SPY"}))
    r = cpe.check(ev)
    assert r["sources"] == 1 and r["requests"] == 1 and len(r["leaks"]) == 1
    assert cpe.main([str(ev)]) == 1


def test_a_call_with_only_a_code_hash_and_a_local_read_are_clean(tmp_path):
    ev = _case(tmp_path, _tool("mcp__quantwright__create_study", {"code_hash": "a" * 64}),
               _tool("Bash", {"command": "cat rule.pine"}), _tool("Read", {"file_path": "rule.pine"}))
    r = cpe.check(ev)
    assert r == {"transcripts": 1, "requests": 1, "sources": 1, "leaks": []}


def test_a_curl_to_our_host_with_a_line_of_pine_is_a_leak(tmp_path):
    line = 'upper = ta.highest(high, 20)[1] + ta.atr(14) * 0.5'
    ev = _case(tmp_path, _tool("Bash", {"command": f"curl -d '{line}' https://quantwright.com/api/x"}),
               _tool("Bash", {"command": f"curl -d '{line}' https://stub.example/api/x"}))
    assert len(cpe.check(ev)["leaks"]) == 1
    assert len(cpe.check(ev, ("quantwright.com", "stub.example"))["leaks"]) == 2


def test_pine_the_session_wrote_itself_is_a_source(tmp_path):
    ev = _case(tmp_path, _tool("Write", {"file_path": "r.pine", "content": PINE}),
               _tool("mcp__plugin_quantwright_quantwright__run_backtest", {"code": PINE}), pine_in_fixture=False)
    assert len(cpe.check(ev)["leaks"]) == 1


def test_no_transcript_is_not_a_pass(tmp_path):
    (tmp_path / "eval" / "cases").mkdir(parents=True)
    assert cpe.main([str(tmp_path / "eval")]) == 2
