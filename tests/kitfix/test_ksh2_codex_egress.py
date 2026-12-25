# SPDX-License-Identifier: MIT
"""Codex hook matchers and the Pine-egress release check key on QuantWright's own tool names, whatever the MCP server
is called (claude.ai connector: `mcp__<uuid>__...` or `mcp__claude_ai_QuantWright__...`)."""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from release import check_pine_egress as cpe  # noqa: E402

TPL = json.loads((ROOT / "templates" / "codex" / "lab-hooks.json").read_text())
UUID = "mcp__3936dc34-b86c-43e4-aeee-80b71143210d__run_backtest"
CLAUDE_AI = "mcp__claude_ai_QuantWright__run_backtest"
OTHER = "mcp__github__create_issue"


def _matchers(event, command):
    return [g["matcher"] for g in TPL["hooks"][event] if any(h["command"].startswith(command) for h in g["hooks"])]


@pytest.mark.parametrize("event,command", [("PreToolUse", 'cd "QW_KIT"; python3 -I "QW_HOOKRUN" h2 '), ("PostToolUse", 'cd "QW_KIT"; python3 -I "QW_HOOKRUN" h6 ')])
@pytest.mark.parametrize("name,hit", [(UUID, True), (CLAUDE_AI, True), (OTHER, False)])
def test_codex_matcher(event, command, name, hit):
    [m] = _matchers(event, command)
    assert bool(re.search(m, name)) is hit


@pytest.mark.parametrize("name,hit", [(UUID, True), (CLAUDE_AI, True), (OTHER, False)])
def test_egress_requests(tmp_path, name, hit):
    t = tmp_path / "turn-1.jsonl"
    t.write_text(json.dumps({"message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": name, "input": {"code": "x"}}]}}) + "\n")
    assert bool(cpe.requests(t, ("quantwright.com",))) is hit
