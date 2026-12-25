# SPDX-License-Identifier: MIT
"""After a TradingView call, H3 once blocked the agent's Edit of the study's
question.md that held the user's own pass/fail rule, so the rule was never saved. H3's reason is TradingView's storage
terms: it keeps TradingView output out of files. The user's own words are always saveable, in any
file; text that holds TradingView's data is still blocked (tests/ka/test_ka6_hooks.py)."""
import sys
from pathlib import Path

import pytest

from quantwright.lab import hooks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
from k2_fixtures import PINE, call, context, decision, env_for, make_lab  # noqa: E402

TV = "mcp__mcp-tradingview__mcp-tv-run-pine-backtest"
RULE = ("## Decision on pass or fail\n- **Pass if:** it makes money after costs over the hidden years and its worst "
        "drawdown stays under 25%\n- **Fail if:** anything else\n")


@pytest.fixture
def lab(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server="mcp-tradingview")
    (lab / "research" / "spy-sma50-long").mkdir(parents=True)
    return lab


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def _after_tv(lab, env):
    hooks.run("h3-post", call(TV, lab, {"code": PINE}), env)


@pytest.mark.parametrize("name", ["question.md", "kill.md", "predictions.md"])
def test_the_users_own_rule_is_saved_after_a_tradingview_call(lab, env, name):
    _after_tv(lab, env)
    p = str(lab / "research" / "spy-sma50-long" / name)
    assert hooks.run("h3-pre", call("Edit", lab, {"file_path": p, "old_string": "x", "new_string": RULE}), env)[1] == ""
    assert hooks.run("h3-pre", call("Write", lab, {"file_path": p, "content": RULE}), env)[1] == ""


def test_tradingview_trades_in_those_files_are_still_blocked_and_its_figures_get_a_note(lab, env):
    _after_tv(lab, env)
    p = str(lab / "research" / "spy-sma50-long" / "question.md")
    trades = "".join(f"{i},Entry long,2024-01-0{i},470.{i},10\n" for i in range(2, 6))
    assert decision(hooks.run("h3-pre", call("Write", lab, {"file_path": p, "content": trades}), env)[1]) == "deny"
    out = hooks.run("h3-pre", call("Write", lab, {"file_path": p, "content": "Net Profit 34%, Percent Profitable 36"}), env)[1]
    assert decision(out) is None and context(out) == hooks.H3_SUMMARY  # legal, 22 Dec: a few figures are no archive


def test_the_users_other_notes_are_saved_too(lab, env):
    _after_tv(lab, env)
    note = {"file_path": str(lab / "research" / "notes" / "x.md"), "content": "a summary: the dips are too early"}
    assert hooks.run("h3-pre", call("Write", lab, note), env)[1] == ""
