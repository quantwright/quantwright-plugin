# SPDX-License-Identifier: MIT
"""TradingView's hosted server (https://mcp.tradingview.com/mcp) names its Pine tools
`mcp-tv-run-pine-backtest`, `mcp-tv-validate-pine-script` and so on; its docs (tradingview.com/mcp/docs) give the bare
snake_case names. Every kit matcher reads both, through one normaliser. The hosted names below are the ones a recorded
session holds."""
import json
import sys
from pathlib import Path

import pytest

from quantwright.lab import hooks
from quantwright.lab.common import SERVER_STATE, tv_tool_name

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
from k2_fixtures import PINE, call, decision, env_for, make_lab, reason  # noqa: E402

DOCUMENTED = ["run_pine_backtest", "validate_pine_script", "run_pine_indicator", "create_pine_script",
              "update_pine_script", "search_pine_scripts", "get_pine_script_info", "get_pine_script_source"]
HOSTED = ["mcp-tv-" + t.replace("_", "-") for t in DOCUMENTED]
UUID = "mcp__6f1c2a7e-0b1d-4c3e-9a55-2d8e4f6a7b90__"


@pytest.mark.parametrize("bare,hosted", zip(DOCUMENTED, HOSTED))
def test_one_normaliser_reads_the_bare_and_the_prefixed_forms(bare, hosted):
    assert tv_tool_name(bare) == tv_tool_name(hosted) == tv_tool_name(hosted.replace("-", "_")) == bare


def test_other_tools_keep_their_own_name():
    assert tv_tool_name("mcp-tv-get-ohlcv") == "get_ohlcv"
    assert tv_tool_name("mcp-watchlist-get-watchlist") == "mcp_watchlist_get_watchlist"


@pytest.mark.parametrize("tool", HOSTED)
def test_a_connector_with_the_hosted_names_is_seen(tool):
    assert hooks.is_tv_tool(UUID + tool, {})
    assert not hooks.is_tv_tool(UUID + "mcp-tv-get-ohlcv", {})


def test_h12_fires_on_the_legs_own_call(tmp_path):
    """A recorded call: hosted name, `code`, no dates, the study's hold-out from 2023-01-01 in server.json."""
    lab = make_lab(tmp_path / "lab", tv_server="mcp-tradingview", tv_plan="Essential")
    state = lab / SERVER_STATE
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"research_state": {"hold_out": {"from": "2023-01-01"}}}))
    env = env_for(tmp_path)
    ti = {"symbol": "AMEX:SPY", "timeframe": "1D", "include_trades": 0, "code": PINE}
    out = hooks.run("h12", call("mcp__mcp-tradingview__mcp-tv-run-pine-backtest", lab, ti), env)[1]
    assert decision(out) == "ask" and "from 2023-01-01 on" in reason(out)
    dated = dict(ti, date_from="2010-01-01", date_to="2022-12-31")
    assert hooks.run("h12", call("mcp__mcp-tradingview__mcp-tv-run-pine-backtest", lab, dated), env)[1] == ""
    assert hooks.run("h12", call("mcp__mcp-tradingview__mcp-tv-validate-pine-script", lab, {"code": PINE}), env)[1] == ""
