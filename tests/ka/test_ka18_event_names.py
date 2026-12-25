# SPDX-License-Identifier: MIT
"""Legal, 22 Dec 07:02: an event calendar may name its event in the row, in the column header, or in the name of the table,
variable or field that holds it, and that name covers only that table. It works both ways: what passes before the session asks
TradingView for economic data is what h2 stops after. h3 gives a note for economic rows, once per session."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import QW, call, context, decision, reason  # noqa: E402
from ordinary_strategies import all_of_them  # noqa: E402
from test_ka6_hooks import AT, NOW, ROWS, env, lab, returned, run  # noqa: E402,F401

from quantwright.lab import hooks  # noqa: E402

V = {"2024-01-11": 3.4, "2024-02-13": 3.1, "2024-03-12": 3.2}
KEYED = json.dumps(V)
LINES = "".join(f'    "{d}": {v},\n' for d, v in V.items())
CSV = "".join(f"{d},{v}\n" for d, v in V.items())
PRICES = {d: 470.5 + i for i, d in enumerate(V)}

CALENDARS = {  # text a strategy or a note holds
    "a variable, one line": f"CPI = {KEYED}",
    "a variable, a line each": "FOMC_RATES = {\n" + LINES + "}\n",
    "an annotated variable": "cpi_yoy: dict[str, float] = {\n" + LINES + "}\n",
    "a call": f"cpi = pd.Series({KEYED})",
    "a string": "cpi = pd.read_csv(io.StringIO('''date,value\n" + CSV + "'''))",
    "a list": "EARNINGS = [\n" + "".join(f'    ("{d}", {v}),\n' for d, v in V.items()) + "]\n",
    "whole numbers": 'FOMC = {"2024-01-31": 5, "2024-03-20": 5, "2024-05-01": 5}',
    "a key": '{"SPY": ["x"], "CPI": ' + KEYED + "}",
    "an item": f'events["CPI"] = {KEYED}',
    "a plain word between": 'FOMC = {"actual": ' + KEYED + "}",
    "the column header": "date,eps_actual,eps_estimate\n2024-02-01,2.18,2.10\n2024-05-02,1.53,1.50\n2024-08-01,1.40,1.35\n",
    "a header with a ticker": "date,ticker,eps\n2024-02-01,AAPL,2.18\n2024-05-02,AAPL,1.53\n2024-08-01,AAPL,1.40\n",
    "an event column": "date,event,actual\n2024-01-26,Michigan,79.0\n2024-02-23,Michigan,76.9\n2024-03-28,Michigan,79.4\n",
    "a table's title": "## CPI\n| Date | Value |\n|---|---|\n" + "".join(f"| {d} | {v} |\n" for d, v in V.items()),
    "yaml": "cpi:\n" + "".join(f"  {d}: {v}\n" for d, v in V.items()),
    "a price index": f"CONSUMER_PRICE_INDEX = {KEYED}",
    "a named object": '{"name": "CPI", "data": ' + json.dumps([[d, v] for d, v in V.items()]) + "}",
    "the event before the date": json.dumps([{"event": "CPI", "date": d, "actual": v} for d, v in V.items()]),
}
OBJECTS = {
    "a field": {"cpi": V}, "a field deeper": {"params": {"FOMC": {"rows": [{"date": d, "rate": v} for d, v in V.items()]}}},
    "columns": {"cpi": {"date": list(V), "value": list(V.values())}},
    "a name beside it": {"params": {"name": "CPI", "data": [[d, v] for d, v in V.items()]}},
    "text in a named field": {"cpi": CSV},
}
SPY = f"SPY = {json.dumps(PRICES)}"
NEVER = {  # prices and trades, however near an event's name stands
    "the next table": f"CPI = {KEYED}\n{SPY}", "the same line": f"CPI = {KEYED}; {SPY}",
    "the next key": '{"CPI": ' + KEYED + ', "SPY": ' + json.dumps(PRICES) + "}",
    "the key before": '{"SPY": ' + json.dumps(PRICES) + ', "CPI": ' + KEYED + "}",
    "a table inside": 'FOMC = {"SPY": ' + json.dumps(PRICES) + "}",
    "a close inside": 'FOMC = {"close": ' + json.dumps(PRICES) + "}",
    "a close on event days": f"spy_close_on_fomc = {json.dumps(PRICES)}",
    "after a blank line": "date,cpi\n" + CSV + "\n" + "".join(f"{d},{v}\n" for d, v in PRICES.items()),
    "after a titled table": "## CPI\n" + CSV + "\n## SPY\n" + "".join(f"{d},{v}\n" for d, v in PRICES.items()),
    "a price column beside it": "date,spy,cpi\n" + "".join(f"{d},{p},3.4\n" for d, p in PRICES.items()),
    "a price header": "date,cpi,price\n" + "".join(f"{d},3.4,{p}\n" for d, p in PRICES.items()),
    "bars in a variable": "FOMC = '''\n" + ROWS + "'''",
    "a sentence above": "Seen before FOMC, on SPY\n" + "".join(f"{d},{v}\n" for d, v in PRICES.items()),
    "a comment above code": "# trade the FOMC days\nrows = " + json.dumps(PRICES),
    "named under a heading": f"# CPI study\n{SPY}",
    "minutes": f"minutes = {json.dumps(PRICES)}",
    "entries": f"cpi_entries = {json.dumps(PRICES)}",
}


def h2(lab, env, session="s1", **ti):
    return run("h2", call(QW + "run_backtest", lab, ti, session=session), env)[1]


@pytest.mark.parametrize("name", sorted(CALENDARS))
def test_a_named_calendar_passes_and_stops_once_the_session_asked_for_one(lab, env, name):
    returned("run_pine_backtest", lab, env)
    assert h2(lab, env, code=CALENDARS[name]) == "", reason(h2(lab, env, code=CALENDARS[name]))
    run("h3-post", call(AT + "get_economic_calendar", lab, {}, session="e"), env)
    out = h2(lab, env, "e", code=CALENDARS[name])
    assert decision(out) == "deny" and "send it from a new session" in reason(out)


@pytest.mark.parametrize("name", sorted(OBJECTS))
def test_a_named_field_passes_and_stops_the_same_way(lab, env, name):
    returned("run_pine_backtest", lab, env)
    assert h2(lab, env, **OBJECTS[name]) == ""
    run("h3-post", call(AT + "get_economic_calendar", lab, {}, session="e"), env)
    assert decision(h2(lab, env, "e", **OBJECTS[name])) == "deny"


@pytest.mark.parametrize("name", sorted(NEVER))
def test_the_name_covers_only_its_own_table_and_never_prices_or_trades(lab, env, name):
    returned("get_ohlcv", lab, env)
    out = h2(lab, env, code=NEVER[name])
    assert decision(out) == "deny"


def test_fields_of_prices_beside_a_calendar_stop(lab, env):
    returned("get_ohlcv", lab, env)
    for ti in ({"params": {"cpi": V, "spy": PRICES}}, {"cpi": {"close": PRICES}}, {"params": {"name": "SPY", "data": PRICES}},
               {"rows": [f"{d},{v}" for d, v in PRICES.items()]}):
        assert decision(h2(lab, env, **ti)) == "deny", ti


# ---------- the mark a call's input sets ----------

@pytest.mark.parametrize("tool,ti", [
    ("get_ohlcv", {"symbol": "FRED:CPIAUCSL"}), ("get_ohlcv", {"symbols": ["NASDAQ:AAPL", "ECONOMICS:USCPI"]}),
    ("run_pine_indicator", {"source": 'x = request.economic("US", "CPI")'}),
    ("mcp-tv-run-pine-backtest", {"code": "e = request.earnings(syminfo.tickerid, earnings.actual)"}),
])
def test_a_call_that_asks_for_releases_by_another_way_sets_the_economic_mark(lab, env, tool, ti):
    code = CALENDARS["a variable, one line"]
    run("h3-post", call(AT + tool, lab, {"symbol": "NASDAQ:AAPL", "source": "plot(close)"}, session="other"), env)
    assert h2(lab, env, "other", code=code) == ""
    run("h3-post", call(AT + tool, lab, ti), env)
    assert decision(h2(lab, env, code=code)) == "deny"


# ---------- h3: a note, once ----------

NOTE = ("Note: these look like economic releases. If they came from TradingView, leave them out: its terms (§27.3) bar building a "
        "dataset or archive from what its connector returns. If they came from another source, such as BLS or FRED, carry on.")


def write(lab, env, text, rel="notes/x.md", session="s1", **kw):
    return run("h3-pre", call("Write", lab, {"file_path": str(lab / rel), "content": text}, session=session), env, **kw)[1]


def test_h3_notes_economic_rows_once_per_session_and_stops_none(lab, env):
    returned("get_economic_calendar", lab, env)
    returned("get_ohlcv", lab, env)
    assert write(lab, env, CALENDARS["yaml"], "src/x.md") == ""  # not a folder h3 looks at
    out = write(lab, env, CALENDARS["the column header"])
    assert decision(out) is None and context(out) == NOTE
    for rel in ("notes/y.md", "research/z.md"):
        assert write(lab, env, CALENDARS["a variable, one line"], rel) == ""
    returned_2 = call(AT + "get_economic_calendar", lab, {}, session="s2")
    run("h3-post", returned_2, env)
    assert context(write(lab, env, CALENDARS["yaml"], session="s2")) == NOTE  # another session has its own


def test_h3_still_stops_prices(lab, env):
    returned("get_economic_data", lab, env)
    for text in (ROWS, CALENDARS["yaml"] + "\n" + ROWS, NEVER["bars in a variable"]):
        out = write(lab, env, text)
        assert decision(out) == "deny" and "go in data/" in reason(out), text[:40]


def test_the_note_is_no_mark_for_a_fork(lab, env):
    returned("get_economic_calendar", lab, env)
    write(lab, env, CALENDARS["yaml"])
    run("h3-fork", json.dumps({"cwd": str(lab), "source": "fork", "session_id": "f"}), env)
    assert h2(lab, env, "f", code="net_profit = 1500") == ""  # no session holds a report's mark
    assert decision(h2(lab, env, "f", code=CALENDARS["yaml"])) == "deny"


def test_a_fork_takes_no_mark_older_than_thirty_days(lab, env):
    fork = json.dumps({"cwd": str(lab), "source": "fork", "session_id": "f"})
    old = NOW - dt.timedelta(days=31)
    hooks.run("h3-post", call(AT + "run_pine_backtest", lab, {}), env, old)
    hooks.run("h3-fork", fork, env, NOW)
    assert h2(lab, env, "f", code="net_profit = 1500") == ""
    assert decision(h2(lab, env, code="net_profit = 1500")) == "deny"  # the old session, resumed, keeps its own
    hooks.run("h3-post", call(AT + "run_pine_backtest", lab, {}, session="s2"), env, NOW - dt.timedelta(days=29))
    hooks.run("h3-fork", fork, env, NOW)
    assert decision(h2(lab, env, "f", code="net_profit = 1500")) == "deny"


def test_ordinary_strategies_and_sentences_pass_with_every_mark_set(lab, env):
    for tool in ("get_economic_data", "run_pine_backtest", "get_economic_calendar"):
        returned(tool, lab, env)
    for code in all_of_them():
        assert h2(lab, env, code=code) == "" and write(lab, env, code, "research/ideas/a.py") == "", code


def test_a_large_file_is_read_in_time(lab, env):
    import time
    returned("get_ohlcv", lab, env)
    rows = [[f"20{y:02d}-{m:02d}-{d:02d}", 3.4] for y in range(10, 25) for m in range(1, 13) for d in range(1, 29)]
    text = json.dumps([{"name": "CPI", "date": d, "actual": v} for d, v in rows])
    t0 = time.process_time()
    h2(lab, env, code=text)
    h2(lab, env, code="CPI = {\n" + "".join(f'"{d}": {v},\n' for d, v in rows) + "}")
    assert time.process_time() - t0 < 4
