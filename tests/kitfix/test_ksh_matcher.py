# SPDX-License-Identifier: MIT
"""The QuantWright guards key on QuantWright's own tool names, whatever the MCP server is called: a claude.ai connector
is `mcp__<uuid>__...` in the desktop app and `mcp__claude_ai_<name>__...` in the CLI."""
import datetime as dt
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))

from k2_fixtures import call, decision, env_for, make_lab  # noqa: E402
from quantwright.lab import hooks, ingest  # noqa: E402

NOW = dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.timezone.utc)
HOOKS = json.loads((Path(__file__).resolve().parents[2] / "hooks" / "hooks.json").read_text())
UUID = "mcp__3936dc34-b86c-43e4-aeee-80b71143210d__"
CLAUDE_AI = "mcp__claude_ai_QuantWright__"
LOCAL = "mcp__quantwright__"
PLUGIN = "mcp__plugin_quantwright_quantwright__"
OURS = [UUID, CLAUDE_AI, LOCAL, PLUGIN]


def _matcher(event: str, command_word: str) -> str:
    for e in HOOKS["hooks"][event]:
        for h in e["hooks"]:
            if h["command"].split()[-1] == command_word:
                return e["matcher"]
    raise AssertionError(command_word)


@pytest.mark.parametrize("prefix", OURS)
def test_matchers_fire_on_every_server_name(prefix):
    for event, word in (("PreToolUse", "h2"), ("PostToolUse", "h6")):
        for tool in ("run_backtest", "run_held_out_test", "get_result", "compare_trades"):
            assert re.search(_matcher(event, word), prefix + tool), (event, prefix + tool)


@pytest.mark.parametrize("name", ["mcp__github__create_issue", "mcp__acme__run_report", "mcp__acme__run_held_out_testx"])
def test_matchers_ignore_other_servers_tools(name):
    for event, word in (("PreToolUse", "h2"), ("PostToolUse", "h6")):
        assert not re.search(_matcher(event, word), name), (event, word, name)


@pytest.mark.parametrize("prefix", OURS)
def test_h2_handler_checks_every_server_name(prefix, tmp_path):
    lab, env = make_lab(tmp_path / "lab"), env_for(tmp_path)
    hooks.run("h3-post", call("mcp__tradingview__run_pine_backtest", lab), env, NOW)
    out = hooks.run("h2", call(prefix + "run_backtest", lab, {"note": "Net Profit: 12.5%"}), env, NOW)[1]
    assert decision(out) == "deny"
    assert ingest.is_ours(prefix + "get_result")


def test_other_servers_are_left_alone(tmp_path):
    lab, env = make_lab(tmp_path / "lab"), env_for(tmp_path)
    for name in ("mcp__github__create_issue", "mcp__acme__run_report"):
        assert hooks.run("h2", call(name, lab, {"note": "Net Profit: 12.5%"}), env, NOW)[1] == ""
        assert not ingest.is_ours(name)
