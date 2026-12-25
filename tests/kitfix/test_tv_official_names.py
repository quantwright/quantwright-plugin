# SPDX-License-Identifier: MIT
"""TradingView's official MCP server (tradingview.com/mcp/docs, read 11 Dec 2026): the TradingView hooks see its Pine tools
under every name Claude gives the server. TradingView's own Claude Code line names it `mcp-tradingview`; a claude.ai
connector is `mcp__<uuid>__...` in the desktop app and `mcp__claude_ai_<name>__...` in the CLI. Essential and legacy
plans have 10 calls a day."""
import pytest

from quantwright.lab import hooks
from quantwright.lab.common import TV_CAPS

UUID = "mcp__6f1c2a7e-0b1d-4c3e-9a55-2d8e4f6a7b90__"


@pytest.mark.parametrize("prefix", ["mcp__mcp-tradingview__", "mcp__tradingview__", "mcp__claude_ai_TradingView__", UUID])
@pytest.mark.parametrize("tool", ["run_pine_backtest", "validate_pine_script", "create_pine_script"])
def test_tradingview_pine_tools_are_seen_under_every_server_name(prefix, tool):
    assert hooks.is_tv_tool(prefix + tool, {})


def test_a_connector_named_by_the_user_still_counts_when_the_lab_names_another_server():
    assert hooks.is_tv_tool(UUID + "run_pine_backtest", {"tv_server": "mcp-tradingview"})
    assert hooks.is_tv_tool("mcp__mcp-tradingview__get_ohlcv", {"tv_server": "mcp-tradingview"})


@pytest.mark.parametrize("name", [UUID + "run_backtest", UUID + "get_ohlcv", "mcp__claude_ai_QuantWright__describe_data",
                                  "mcp__pinets__run_pine_backtest", "mcp__quantwright__run_pine_backtest"])
def test_other_servers_and_generic_tool_names_are_left_alone(name):
    assert not hooks.is_tv_tool(name, {})


def test_legacy_plans_have_the_essential_cap():
    assert TV_CAPS["legacy"] == TV_CAPS["essential"] == 10


def _lab(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
    from k2_fixtures import make_lab
    return make_lab(tmp_path / "lab", tv_server=None)


def test_a_connector_only_user_gets_the_same_ask_rule(tmp_path):
    import json
    from quantwright.lab import guard
    from quantwright.lab.common import read_lab
    lab = _lab(tmp_path)
    assert guard.install(lab, home=tmp_path) == (0, guard.NO_TV)
    assert "--server claude_ai_TradingView" in guard.NO_TV
    code, text = guard.install(lab, server="claude_ai_TradingView", home=tmp_path, training_off="yes")
    assert code == 0 and "Claude Code asks " + guard.ASKS in text
    assert json.loads((lab / ".claude" / "settings.json").read_text())["permissions"]["ask"] == guard.rules_for("claude_ai_TradingView")
    cfg = read_lab(lab)
    assert cfg["tv_server"] == "claude_ai_TradingView"
    assert hooks.is_tv_tool("mcp__claude_ai_TradingView__run_pine_backtest", cfg)
    assert hooks.is_tv_tool("mcp__claude_ai_TradingView__get_ohlcv", cfg)


def test_a_connector_name_that_is_not_tradingview_is_still_refused(tmp_path):
    from quantwright.lab import guard
    lab = _lab(tmp_path)
    assert guard.install(lab, server="claude_ai_QuantWright", home=tmp_path)[0] == 1
    assert not (lab / ".claude" / "settings.json").exists()
