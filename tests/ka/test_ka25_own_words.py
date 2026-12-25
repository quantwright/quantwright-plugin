# SPDX-License-Identifier: MIT
"""Legal, 22 Dec, on ordinary dated rows in a file: a word in every row, a variable or a column in capitals names the figures, and they get
one note instead of a stop. Prices, returns, names that say nothing and names of markets still stop, and so does everything in a call to
our server. And a series copied as two lists stops like any other copy."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import call, context, decision, reason  # noqa: E402
from ordinary_texts import CLOSES, D, RETURNS, RUNS, _csv, _md  # noqa: E402
from test_ka22_names import REPORTS, send, write  # noqa: E402
from test_ka6_hooks import AT, env, lab, returned, run  # noqa: E402,F401

from quantwright.lab import hooks  # noqa: E402

HOURS = [6.5, 7.5, 7.0, 6.0, 8.0, 7.5, 6.5, 7.0]
LOAD = [71.2, 64.8, 80.1, 77.3, 69.9, 72.4, 75.0, 68.8]


def lines(word, values=CLOSES):
    return "".join(f"{d} {word} {v}\n" for d, v in zip(D, values))


NOTED = {
    "slept": lines("slept", HOURS), "slept, with a unit": "".join(f"- {d}: slept {h} h\n" for d, h in zip(D, HOURS)), "cpu": lines("cpu", LOAD), "CPU": lines("CPU", LOAD),
    "cpu in a dict": "cpu = " + json.dumps(dict(zip(D, LOAD))), "CPU in a dict": "CPU = " + json.dumps(dict(zip(D, LOAD))),
    "slept in yaml": "slept:\n" + "".join(f"  {d}: {h}\n" for d, h in zip(D, HOURS)), "json rows": json.dumps([{"date": d, "cpu": v} for d, v in zip(D, LOAD)]),
    "date,CPU": _csv(["date", "CPU"], zip(D, LOAD)), "date,AUM": _md(["Date", "AUM"], [(d, 10500 + i) for i, d in enumerate(D)]),
    "a small company": lines("palantir", [17.1, 16.6, 16.0, 15.9, 16.7, 16.6, 16.9, 16.6]), "two lists": f"days = {json.dumps(D)}\nslept = {HOURS}\n",
}
STOPPED = {
    "apple": lines("apple"), "Apple": lines("Apple"), "bitcoin in a dict": "bitcoin = " + json.dumps(dict(zip(D, CLOSES))), "gold in yaml": "gold:\n" + "".join(f"  {d}: {c}\n" for d, c in zip(D, CLOSES)),
    "AAPL": lines("AAPL"), "date,Apple": _csv(["date", "Apple"], zip(D, CLOSES)), "date,Bitcoin": _md(["Date", "Bitcoin"], zip(D, CLOSES)), "date,EURUSD": _csv(["date", "EURUSD"], zip(D, CLOSES)),
    "date,crude oil": _csv(["date", "Crude oil"], zip(D, CLOSES)), "date,S&P 500": _csv(["date", "S&P 500"], zip(D, CLOSES)), "date,NAS100": _csv(["date", "NAS100"], zip(D, CLOSES)),
    "bars under a word": "sleep = {\n" + "".join(f'  "{d}": [{c - 1:.2f}, {c + 1.2:.2f}, {c - 2.1:.2f}, {c}],\n' for d, c in zip(D, CLOSES)) + "}\n",
    "a bare map": json.dumps(dict(zip(D, CLOSES))), "levels": "levels = " + json.dumps(dict(zip(D, CLOSES))), "data": "data = " + json.dumps(dict(zip(D, CLOSES))),
    "a heading is no name": "## Seen on the chart\n" + "".join(f"{d} {c}\n" for d, c in zip(D, CLOSES)), "closed at": lines("closed at"),
    "rsi": lines("rsi", LOAD), "balance": lines("balance"), "apple closes": lines("apple close"), "return": lines("return", RETURNS),
}
LISTS = {
    "dates and closes": f"dates = {json.dumps(D)}\ncloses = {CLOSES}\n", "on several lines": "dates = [\n" + "".join(f'    "{d}",\n' for d in D) + "]\nvalues = [\n" + "".join(f"    {c},\n" for c in CLOSES) + "]\n",
    "closes first": f"closes = {CLOSES}\nidx = pd.to_datetime({json.dumps(D)})\n", "a frame": f"df = pd.DataFrame({{'date': {D}, 'close': {CLOSES}}})\n",
    "a series": f"spy = pd.Series({CLOSES}, index=pd.to_datetime({D}))\n", "tuples": f"x = {tuple(D)}\ny = {tuple(CLOSES)}\n", "arrays": f"t = np.array({D})\npx = np.array({CLOSES})\n",
    "returns": f"dates = {D}\nreturns = {RETURNS}\n", "seconds": f"t = {[1704153600 + 86400 * i for i in range(8)]}\nv = {CLOSES}\n", "yaml": f"dates: {json.dumps(D)}\nclose: {CLOSES}\n",
}
FINE = {
    "folds": f"starts = {['2015-01-01', '2017-01-01', '2019-01-01']}\nsharpes = [1.2, 0.7, 1.0]\n", "fees": f"from_date = {['2020-01-01', '2022-01-01', '2024-01-01']}\nfee = [0.1, 0.08, 0.05]\n",
    "other lengths": f"holidays = {D}\nlookbacks = [10.5, 20.5, 50.5]\n", "whole numbers": f"dates = {D[:3]}\nseeds = [1, 2, 3]\n",
    "slept, now and then": "2026-01-05 slept 7.5\n2026-01-19 slept 6.5\n2026-03-11 slept 8.0\n2026-07-02 slept 7.0\n",
}


@pytest.mark.parametrize("name", sorted(NOTED))
def test_figures_with_a_word_of_their_own_get_one_note_in_a_file(lab, env, name):
    returned("get_ohlcv", lab, env)
    out = write(lab, env, NOTED[name])
    assert decision(out) is None and context(out) == hooks.H3_SUMMARY and write(lab, env, NOTED[name]) == ""
    assert decision(send(lab, env, NOTED[name])) == "deny"  # a call passes the data on: nothing changes there


@pytest.mark.parametrize("name", sorted(STOPPED | LISTS))
def test_prices_names_of_markets_and_copied_lists_still_stop(lab, env, name):
    text = (STOPPED | LISTS)[name]
    for tool in ("get_ohlcv", *REPORTS):
        run("h3-post", call(AT + tool, lab, {}, session=tool), env)
        saved = write(lab, env, text, tool)
        assert reason(saved) == hooks.H3_SERIES.format(line=reason(saved).split("`")[1], fork=""), tool
        assert decision(send(lab, env, text, tool)) == "deny", tool


@pytest.mark.parametrize("name", sorted(FINE))
def test_lists_and_rows_of_other_things_pass(lab, env, name):
    returned("get_ohlcv", lab, env)
    assert write(lab, env, FINE[name]) == ""


def test_the_note_and_the_reports_note_are_one(lab, env):
    returned("run_pine_backtest", lab, env)
    assert context(write(lab, env, NOTED["slept"])) == hooks.H3_SUMMARY and write(lab, env, "Net Profit: 12.4%") == ""


@pytest.mark.parametrize("asked", [{"symbol": "NYSE:PLTR"}, {"symbols": ["AMEX:SPY", "PLTR"]}, {"request": {"ticker": "PLTR"}}])
def test_a_symbol_the_session_asked_for_is_a_market(lab, env, asked):
    small = {"rows": lines("PLTR"), "header": _csv(["date", "pltr"], zip(D, CLOSES)), "dict": "PLTR = " + json.dumps(dict(zip(D, CLOSES)))}
    run("h3-post", call(AT + "get_ohlcv", lab, asked, session="asked"), env)
    run("h3-post", call(AT + "get_ohlcv", lab, {"symbol": "NASDAQ:AAPL"}, session="asked"), env)  # a later call forgets nothing
    run("h3-post", call(AT + "get_ohlcv", lab, {}, session="not"), env)
    run("h3-fork", json.dumps({"cwd": str(lab), "source": "fork", "session_id": "copy"}), env)
    for name, text in small.items():
        assert decision(write(lab, env, text, "asked")) == decision(write(lab, env, text, "copy")) == "deny", name
        assert decision(write(lab, env, text, "not") or "{}") is None, name


def test_a_run_id_still_opens_the_door_for_what_it_did(lab, env):
    returned("get_ohlcv", lab, env)
    assert write(lab, env, "".join(f"{d} {RUNS[0]} slept {h}\n" for d, h in zip(D, HOURS))) == ""
