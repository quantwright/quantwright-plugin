# SPDX-License-Identifier: MIT
"""The figures check knows the run's own figure from its long and its short side's: the same name stands in all three places of a
server's answer. Answers with a figure for each side, and with a side's figure withheld."""
from __future__ import annotations

import json
import time

import pytest

from ka_fixtures import lab as make_lab
from quantwright.lab import figures, hooks, ingest

SUMMARY = {"gross_return": 0.31, "costs": 0.1, "expectancy": 0.004, "payoff": 1.4}
BOTH = {**SUMMARY, "long": {"trades": 40, "win_rate": 0.55, "expectancy": 0.006}, "short": {"trades": 31, "win_rate": 0.45, "expectancy": 0.002}}
WHY = {"win_rate_withheld": "too_few_trades", "expectancy_withheld": "too_few_trades"}
WITHHELD = {**SUMMARY, "long": {"trades": 66, "win_rate": None, "expectancy": None, **WHY},
            "short": {"trades": 5, "win_rate": None, "expectancy": None, **WHY}}


@pytest.fixture
def stop(tmp_path):
    """stop(summary, reply): what the check says of the reply, once the answer went through the log as the hook writes it."""
    n = iter(range(99))

    def said(summary, reply):
        root = make_lab(tmp_path / str(next(n)))
        ingest.ingest(root, "mcp__quantwright__run_backtest", {
            "status": "complete", "run_id": "run_7", "metrics": {"win_rate": 0.507, "sharpe": 1.1}, "summary": summary, "window": {"from": "2020-01-02", "n": 1200}})
        out = hooks.run("h13b", json.dumps({"cwd": str(root), "last_assistant_message": reply.replace("[]", "[observed: run_7]")}), {})[1]
        doc = json.loads(out) if out else {}
        return doc.get("reason") or doc.get("systemMessage") or ""
    return said


@pytest.mark.parametrize("reply", [
    "Expectancy 0.4% [] a trade.", "Expectancy 0.004 []", "Long expectancy 0.6% [], short expectancy 0.2% [].", "Long side expectancy 0.6% []",
    "Expectancy on the short side 0.2% []", "Expectancy for long trades 0.6% []", "Short win rate 45% []",
    "Long: win rate 55% [], expectancy 0.6% [].\nShort: win rate 45% [], expectancy 0.2% [].", "Expectancy 0.2% [] on the short side.",
    "The short side:\n\n- expectancy 0.2% []", "The long side is ahead: 0.6% against 0.2%. Overall expectancy is weaker.\nExpectancy 0.4% []"])
def test_a_right_figure_passes_whichever_side_it_is_of(stop, reply):
    assert stop(BOTH, reply) == ""


@pytest.mark.parametrize("reply", [
    "Long win rate 55% [], expectancy 0.6% [].", "Expectancy 0.2% [] a trade on short trades.", "Expectancy 0.6% [] (long side)",
    "Expectancy of the shorts 0.2% []", "Longs: expectancy 0.6% [].", "| Long | expectancy 0.6% [] |", "**Short side**\nExpectancy 0.2% []",
    "## Short trades\n\nThey are weaker.\n\n- trades: 31\n- expectancy 0.2% []", "- Short side:\n  - trades: 31\n  - expectancy 0.2% []",
    "Overall expectancy is weak.\nOn the long side expectancy 0.6% []", "Expectancy 0.6% [] (long)",
    "- **Long side** (40 trades)\n  - Trades: 40\n  - Expectancy 0.6% []\n- **Short side** (31 trades)\n  - Expectancy 0.2% []",
    "1. **Long trades**\n   - Expectancy 0.6% []\n2. **Short trades**\n   - Expectancy 0.2% []", "**Longs** (40 trades)\n- Expectancy 0.6% []",
    "1. Longs\n   - expectancy 0.6% []\n2. Shorts\n   - expectancy 0.2% []"])
def test_a_figure_whose_sentence_or_heading_speaks_of_a_side_is_that_sides(stop, reply):
    assert stop(BOTH, reply) == ""


@pytest.mark.parametrize("reply", [
    "In short, expectancy 0.2% [].", "Expectancy 0.6% [] a trade. It will not work in the long run.", "Expectancy 0.6% [] over all trades, long and short.",
    "Long expectancy 0.6% []. For the whole run, expectancy 0.6% [].",
    "As long as costs hold: expectancy 0.6% [].", "It is a short-term rule, expectancy 0.2% [].", "A long-only rule!\nExpectancy 0.6% []", "It no longer loses, expectancy 0.6% []",
    "Not a long test, expectancy 0.6% []", "In the long run, expectancy 0.6% []", "Long story short: expectancy 0.2% []", "Long and short trades: expectancy 0.6% []",
    "Long/short trades, expectancy 0.2% []", "The long side does the work!\nExpectancy 0.6% []", "Expectancy 0.6% []; the long side does the work.",
    "Expectancy 0.2% [], and the short side is weak.", "The long side does well, and for the whole run, expectancy 0.6% []", "The long side and all the rest together: expectancy 0.6% []",
    "Long win rate 55% [], expectancy 0.6% [] for the whole run", "The long and the short side:\n\n- expectancy 0.6% []", "## Long run\n\nExpectancy 0.6% []",
    "- **Long side** (40 trades)\n- Expectancy 0.6% []", "- **Long side** (40 trades)\n  - trades: 40\n- **Whole run** (71 trades)\n  - Expectancy 0.6% []",
    "**Long side**\n\n- **Whole run** (71 trades)\n  - Expectancy 0.6% []", "- **Long and short** (71 trades)\n  - Expectancy 0.6% []",
    "- **Long run** (12 years)\n  - Expectancy 0.6% []", "- **Long side** (40 long, 31 short)\n  - Expectancy 0.6% []", "Expectancy 0.6% [] (long and short)",
    "## Long side\n\nIt wins.\n\n## All trades\n\nExpectancy 0.6% []", "The short trades were few.\nExpectancy 0.2% []"])
def test_a_sides_figure_does_not_pass_as_the_runs(stop, reply):
    said = stop(BOTH, reply)
    side = "long" if "0.6%" in reply else "short"
    assert "doesn't match run run_7 (0.004)." in said and f'If it is the {side} side\'s, write "{side} expectancy".' in said


@pytest.mark.parametrize("reply", ["Long-only expectancy 0.6% []", "Short-term expectancy 0.2% []", "The long side does the work. Expectancy 0.6% []"])
def test_a_figure_under_another_name_is_not_checked(stop, reply):
    assert stop(BOTH, reply).startswith("Not checked against a record: ")


@pytest.mark.parametrize("reply,says", [
    ("Expectancy 0.9% []", "Expectancy 0.9% doesn't match run run_7 (0.004)."),
    ("Expectancy 0.2% []", "Expectancy 0.2% doesn't match run run_7 (0.004)."),  # the short side's, given as the run's
    ("Long expectancy 0.2% []", "Long expectancy 0.2% doesn't match run run_7 (0.006)."),
    ("Expectancy on the short side 0.4% []", "(0.002)"),
    ("Short win rate 55% []", "(0.45)"),
    ("Short side: expectancy 0.9% []", "expectancy 0.9% doesn't match run run_7 (0.004, short 0.002)."),
    ("- **Long side** (40 trades)\n  - Expectancy 0.2% []", "Expectancy 0.2% doesn't match run run_7 (0.004, long 0.006)."),
    ("1. **Short trades**\n   - Expectancy 0.6% []", "(0.004, short 0.002)"), ("Expectancy 0.2% [] (long)", "(0.004, long 0.006)"),
    ("Payoff 2.4 []", "(1.4)")])
def test_a_wrong_figure_is_named_with_what_it_was_compared_with(stop, reply, says):
    assert says in stop(BOTH, reply)


def test_a_withheld_side_is_not_checked_and_the_runs_own_figure_still_is(stop):
    assert stop(WITHHELD, "Expectancy 0.4% [], with a thin short side.") == ""
    assert "(0.004)" in stop(WITHHELD, "Expectancy 0.6% []")
    for reply in ("Short expectancy 0.2% []", "Short side: expectancy 0.2% []", "Long win rate 55% []"):
        assert stop(WITHHELD, reply).startswith("Not checked against a record: "), reply


@pytest.mark.parametrize("summary", [BOTH, {**BOTH, "short": WITHHELD["short"]}, WITHHELD, SUMMARY])
def test_a_side_never_stands_for_a_figure_of_the_run_the_log_does_not_hold(stop, summary):
    """The run's own win rate isn't in the log, so it isn't checked: a side's says nothing of it."""
    assert stop(summary, "Win rate 50.7% []") == "Not checked against a record: Win rate 50.7%."


def test_the_same_name_in_two_parts_of_an_answer_is_no_mismatch(stop):
    rec: dict = {}
    figures._leaves({"card": {"sharpe": 1.2}, "early": {"sharpe": 1.5, "sortino": 2.0}, "late": {"sharpe": 0.9, "sortino": 1.0, "calmar": 0.7},
                     "folds": [{"sharpe": 9.0}]}, rec)

    def check(text):
        return figures.check(text.replace("[]", "[observed: r]"), {"r": rec})[:2]
    assert check("Sharpe 1.2 []") == check("Late sharpe 0.9 []") == check("Sortino 2.0 []") == check("Calmar 0.7 []") == ([], [])
    assert check("Sharpe 9.9 []")[0] == ["Sharpe 9.9 doesn't match run r (1.2)."] and check("Calmar 0.9 []")[0]
    assert check("Sortino 1.5 []") == ([], ["Sortino 1.5"])  # two parts, two figures: neither is the run's


def test_a_run_logged_twice_keeps_both_answers(stop):
    rec: dict = {}
    for v in (1.24, 1.31):
        figures._leaves({"summary": {"sortino": v}}, rec)
    assert not any(figures.check(f"Sortino {v} [observed: r]", {"r": rec})[0] for v in (1.24, 1.31))
    assert figures.check("Sortino 1.5 [observed: r]", {"r": rec})[0] == ["Sortino 1.5 doesn't match run r (1.31)."]


@pytest.mark.parametrize("line", ["- **long" + " " * 20000 + "(x", "**" * 20000, "- long (" + "a " * 20000, " " * 20000 + "x"])
def test_an_odd_line_above_a_figure_takes_no_time(line):
    at = time.perf_counter()
    assert figures.check(line + "\n  - Expectancy 0.2% [observed: r]", {"r": {"expectancy": [0.004]}})[0]
    assert time.perf_counter() - at < 5
