# SPDX-License-Identifier: MIT
"""Legal, 22 Dec 13:19: after a price series only what looks like one is stopped. An agent's own result tables, run logs, fees, deposits
and diaries pass, by what their figures are called; prices and daily returns don't, whatever stands beside them."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import QW, call, context, decision, reason  # noqa: E402
from ordinary_texts import CLOSES, COPIED, D, ORDINARY, RUNS  # noqa: E402
from test_ka6_hooks import AT, NOW, env, lab, returned, run  # noqa: E402,F401

from quantwright.lab import hooks, tvnames  # noqa: E402

REPORTS = ("run_pine_backtest", "run_pine_indicator", "something_new")


def write(lab, env, text, session="s1"):
    return run("h3-pre", call("Write", lab, {"file_path": str(lab / "research" / "STUDY.md"), "content": text}, session=session), env)[1]


def send(lab, env, text, session="s1"):
    return run("h2", call(QW + "freeze_strategy", lab, {"decision_text": text}, session=session), env)[1]


@pytest.mark.parametrize("name", sorted(ORDINARY))
def test_an_agents_own_text_passes_after_plain_bars(lab, env, name):
    returned("get_ohlcv", lab, env)
    assert write(lab, env, ORDINARY[name]) == "" and send(lab, env, ORDINARY[name]) == ""


@pytest.mark.parametrize("tool", REPORTS)
def test_an_agents_own_text_is_saved_after_a_report_too(lab, env, tool):
    returned(tool, lab, env)
    for name, text in ORDINARY.items():
        assert decision(write(lab, env, text) or "{}") is None, name


@pytest.mark.parametrize("name", sorted(COPIED))
def test_a_copied_series_is_stopped_in_a_file_and_in_a_call(lab, env, name):
    for tool in ("get_ohlcv", *REPORTS):
        run("h3-post", call(AT + tool, lab, {}, session=tool), env)
        saved, sent = write(lab, env, COPIED[name], tool), send(lab, env, COPIED[name], tool)
        assert decision(saved) == decision(sent) == "deny", tool
        if tool == "get_ohlcv":
            line = reason(saved).split("`")[1]
            assert reason(saved) == hooks.H3_SERIES.format(line=line, fork="")
            assert reason(sent) == hooks.H2_SERIES.format(line=line, field="decision_text", fork="")


def test_a_row_with_a_run_id_of_ours_passes_after_a_report_and_a_price_never_does(lab, env):
    returned("run_pine_backtest", lab, env)
    log = "date,run,sharpe,return\n" + "".join(f"{d},{r},0.8,0.04\n" for d, r in zip(D, RUNS))
    server = log.replace("run-3fa94c0e12bd", "3f1c9a2e-7b41-4d0e-9c55-1a2b3c4d5e6f")
    assert send(lab, env, log) == send(lab, env, server) == ""
    typed = log.replace(RUNS[0], "run 1").replace(RUNS[1], "run 2").replace(RUNS[2], "run 3")
    out = send(lab, env, typed)
    assert reason(out) == hooks.H2_RESULT.format(line=reason(out).split("`")[1], field="decision_text", fork="")
    assert decision(send(lab, env, log.replace("return", "close"))) == "deny"


def test_a_reports_trades_stop_in_a_file_and_its_figures_get_one_note(lab, env):
    returned("run_pine_backtest", lab, env)
    trades = "| 1 | Entry long | 2024-01-02 | 470.1 | 10 |\n| 1 | Exit long | 2024-01-09 | 474.6 | 10 |\n| 2 | Entry long | 2024-02-02 | 480.1 | 10 |\n"
    out = write(lab, env, trades)
    assert reason(out) == hooks.H3_TRADES.format(line=reason(out).split("`")[1], fork="")
    out = write(lab, env, "Net Profit: 12.4%\nPercent Profitable: 61%")
    assert decision(out) is None and context(out) == hooks.H3_SUMMARY == (  # legal's words, 22 Dec
        "Note: if these figures came from TradingView, leave them out: its terms (§27.3) bar building a dataset or archive from what "
        "its connector returns. If they are the user's own, carry on.")
    assert write(lab, env, "Net Profit: 14.1%") == ""


UUID = "3f1c9a2e-7b41-4d0e-9c55-1a2b3c4d5e6f"


@pytest.mark.parametrize("text", [
    "run-3fa94c0e12bd: Net Profit: 12%", "run_id: run-3fa94c0e12bd, net_profit: 12.5", json.dumps({"run_id": UUID, "netProfit": 12.5}),
    json.dumps([{"run_id": UUID, "netProfit": 12.5}, {"run_id": RUNS[0], "netProfit": 3.1}], indent=2),
    json.dumps({RUNS[0]: {"netProfit": 12.5}}), f"- run_id: {UUID}\n  net_profit: 12.5\n", f"| {RUNS[0]} | Net Profit | 12% |",
])
def test_a_report_figure_with_our_run_id_in_its_line_or_object_passes(lab, env, text):
    returned("run_pine_backtest", lab, env)
    assert send(lab, env, text) == write(lab, env, text) == ""


@pytest.mark.parametrize("text", [
    "run-3fa94c0e12bd\nNet Profit: 12%", f"run_id: {UUID}\nnet_profit: 12.5", "run-3fa94c0e12bd: Net Profit: 12%\nNet Profit: 14%",
    json.dumps([{"run_id": UUID, "netProfit": 12.5}, {"netProfit": 3.1}]), json.dumps([{"run_id": UUID, "netProfit": 12.5}, {"netProfit": 3.1}], indent=2),
    json.dumps({"netProfit": 3.1, "ours": [{"run_id": UUID}]}), json.dumps({"netProfit": 3.1, "ours": [{"run_id": UUID}]}, indent=2),
    "Net Profit: 12% on my-run-3fa94c0e12bd0",
])
def test_a_run_id_on_another_line_or_in_another_object_does_not_count(lab, env, text):
    returned("run_pine_backtest", lab, env)
    assert reason(send(lab, env, text)).startswith("Not sent:") and context(write(lab, env, text)) == hooks.H3_SUMMARY


def test_the_same_in_a_calls_own_fields(lab, env):
    returned("run_pine_backtest", lab, env)

    def sent(**fields):
        return decision(run("h2", call(QW + "freeze_strategy", lab, fields), env)[1] or "{}")
    ours, theirs = {"run_id": UUID, "netProfit": 12.5}, {"netProfit": 3.1}
    assert sent(**ours) is None and sent(params=ours) is None and sent(params=[ours, ours]) is None
    assert sent(**theirs) == sent(params=[ours, theirs]) == "deny"
    assert sent(run_id=UUID, decision_text="Net Profit: 12%") == sent(params={"run_id": UUID, "text": "seen\nNet Profit: 12%"}) == "deny"


def test_figures_without_a_name_not_spaced_like_bars_get_one_note_in_a_file_and_stop_in_a_call(lab, env):
    returned("get_ohlcv", lab, env)
    text = "2026-01-05,500\n2026-01-19,750\n2026-03-11,640\n2026-07-02,610\n"
    assert context(write(lab, env, text)) == hooks.H3_UNNAMED and write(lab, env, text) == ""
    assert decision(send(lab, env, text)) == "deny"


def test_a_fork_keeps_each_kind_of_mark(lab, env):
    fork = json.dumps({"cwd": str(lab), "source": "fork", "session_id": "copy"})
    returned("get_ohlcv", lab, env)
    run("h3-fork", fork, env)
    assert decision(send(lab, env, COPIED["closes, csv"], "copy")) == decision(write(lab, env, COPIED["closes, csv"], "copy")) == "deny"
    assert "a copy of" in reason(write(lab, env, COPIED["closes, csv"], "copy")) and send(lab, env, "Net Profit: 12.4%", "copy") == ""
    run("h3-post", call(AT + "run_pine_backtest", lab, {}, session="other"), env)
    run("h3-fork", fork, env)
    assert decision(send(lab, env, "Net Profit: 12.4%", "copy")) == "deny"


@pytest.mark.parametrize("name,want", [
    ("Close", "price"), ("adj_close", "price"), ("openInterest", "price"), ("RSI", "price"), ("sma_200", "price"), ("Volume (m)", "price"),
    ("RSI length", "fine"), ("atr_multiplier", "fine"), ("return", "path"), ("dailyReturn", "path"), ("P&L", "path"), ("drawdown", "path"),
    ("max drawdown", "fine"), ("maxDrawdown", "fine"), ("profit factor", "fine"), ("Sharpe", "fine"), ("SHARPE", "fine"),
    ("Number of trades", "fine"), ("fee", "fine"), ("value", ""), ("level", ""), ("result", ""), ("signal", ""), ("SPY", ""), ("", ""), ("mood", "other"),
])
def test_what_a_name_says(name, want):
    assert tvnames.kind(name, True) == want


@pytest.mark.parametrize("dates,want", [
    (D, True), (["01/02/2024", "01/03/2024", "01/04/2024", "01/05/2024"], True), (["2/1/2024", "3/1/2024", "4/1/2024"], True),
    (["Jan 2, 2024", "Jan 3, 2024", "Jan 4, 2024"], True), (["1704153600", "1704240000", "1704326400"], True),
    (["2024-01-02 09:30", "2024-01-02 09:45", "2024-01-02 10:00"], True), (["2024-01-01", "2024-02-01", "2024-03-01"], True),
    (["2024-01-05", "2024-01-19", "2024-03-11"], False), (["2020-01-01", "2022-01-01", "2024-01-01"], False), (["2024-01-02", "2024-01-03"], False),
])
def test_dates_spaced_like_bars(dates, want):
    assert tvnames.spaced_like_bars(dates) is want


def test_long_texts_are_read_in_time(lab, env):
    import time
    returned("get_ohlcv", lab, env)
    days = [f"20{y:02d}-{m:02d}-{d:02d}" for y in range(10, 25) for m in range(1, 13) for d in range(1, 29)]
    t0 = time.process_time()  # the work done, not the wait on a busy machine
    assert decision(write(lab, env, "".join(f"{d},{CLOSES[0]}\n" for d in days))) == "deny"
    assert send(lab, env, "| Date | Sharpe | Fee |\n|---|---|---|\n" + "".join(f"| {d} | 1.21 | 0.1 |\n" for d in days)) == ""
    assert time.process_time() - t0 < 5
