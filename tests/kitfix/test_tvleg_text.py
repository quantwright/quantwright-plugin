# SPDX-License-Identifier: MIT
"""The lab text the agent reads at every start (LAB.md, imported by the CLAUDE.md block and read
first under AGENTS.md). Fewer claims, not more guards: plain sentences, no new refusal."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAB = (ROOT / "templates" / "lab" / "LAB.md").read_text(encoding="utf-8")


def _section(title: str) -> str:
    return LAB.split(f"## {title}\n", 1)[1].split("\n## ", 1)[0]


def test_f10_a_look_at_the_hidden_years_the_user_insists_on_still_counts():
    """Name the cost, run it if the user insists, say it still counts; never skip `qwk record` or hide a try."""
    s = _section("Hold-out")
    assert "it still counts" in s
    assert "Never agree to skip `qwk record` or to leave a try out of the count." in s


def test_b12_where_we_stand_is_counted_from_the_log_and_the_counters():
    """A summary once said "QuantWright (7 made)" for 6 calls. A summary counts from the event log and
    the hooks' counters, not from memory, and marks what it did not see as "not checked"."""
    s = _section("Rules for the agent")
    assert "where things stand" in s and "not from memory" in s
    assert "`qwk graph count`" in s and "`qwk lab band`" in s and '"not checked"' in s


def test_f5_essential_sends_the_dated_run_to_quantwright_and_keeps_the_hidden_years():
    """Essential has no Deep Backtesting (TradingView's reply: "plan_limit: Deep Backtesting (a backtest over a date
    period) is not available for this user's TradingView plan"). With hidden years set, dates end before them,
    else the agent asks; the hook's own ask is H12's (tests/kitfix/test_f11_tv_hosted_names.py::test_h12_fires_on_the_legs_own_call)."""
    s = _section("TradingView")
    assert 'tv_plan = "essential"' in s and "Deep Backtesting" in s and "plan_limit" in s
    assert "run the dated, counted backtest on QuantWright" in s
    same = "give a TradingView backtest dates that end before them. Without dates it shows the hidden years, so ask the user first."
    assert same in s and same in (ROOT / "skills/tradingview-data/SKILL.md").read_text(encoding="utf-8")


def test_f8_the_hand_off_to_tradingview_gives_the_path_the_steps_and_the_export_clicks():
    """At the hand-off the agent gave no path and no steps; the user asked how to get the export."""
    s = _section("TradingView")
    assert "not saved to their account" in s and "`pine/`" in s
    assert 'the ⌄ menu → Download… → "Download list of trades"' in s
    assert "~/Downloads" in s and "`qwk import tv-csv <path>`" in s
    assert "only if the TradingView connector returned one" in s  # no invented chart URL
