# SPDX-License-Identifier: MIT
"""Generic statement CSVs (executions, closed positions): read, told apart by columns, dates never guessed."""
from __future__ import annotations

import pytest

from quantwright.statement import KitError, read

EXEC_ISO = """Time,Symbol,Side,Quantity,Price,Commission
2026-03-02 09:31:00,MNQ,Buy,2,18000.00,1.00
2026-03-02 09:45:00,MNQ,Sell,2,18010.00,1.00
2026-03-03 10:00:00,AAPL,Buy,10,200.00,0
2026-03-03 11:00:00,AAPL,Sell,10,201.50,0
2026-03-04 10:00:00,MNQ,Sell,1,18100.00,0.5
2026-03-04 10:30:00,MNQ,Buy,1,18090.00,0.5
"""
CLOSED_DMY = """Open Time;Close Time;Symbol;Direction;Quantity;Entry Price;Exit Price;P&L;Fees
13/03/2026 09:30;13/03/2026 10:00;EURUSD;Long;10000;1,0800;1,0850;50,00;0,50
02/03/2026 09:30;02/03/2026 11:00;EURUSD;Short;10000;1,0900;1,0950;-50,00;0,50
04.03.2026 12:00;04.03.2026 13:00;GBPUSD;Long;5000;1,2500;1,2520;10,00;0,25
"""
CLOSED_MDY = """open time,close time,symbol,side,qty,entry price,exit price,pnl
03/13/2026 09:30,03/13/2026 10:00,AAPL,buy,10,100,102,20
03/02/2026 09:30,03/02/2026 11:00,AAPL,sell,10,100,103,-30
"""
AMBIG = """Date,Symbol,Side,Quantity,Price
01/02/2026,AAPL,Buy,10,100
03/02/2026,AAPL,Sell,10,102
05/04/2026,AAPL,Buy,5,100
06/04/2026,AAPL,Sell,5,99
"""


def test_executions_iso_comma():
    r = read(EXEC_ISO.encode())
    assert r["format"] == "generic_executions"
    assert (r["rowsRead"], r["rowsTotal"]) == (6, 6)
    t = r["statement"]["trades"]
    assert len(t) == 3
    mnq = [x for x in t if x["instrument"] == "MNQ"]
    assert mnq[0]["profit"] == 40.0 and mnq[0]["side"] == "buy" and mnq[0]["lots"] == 2  # 10 pts * $2 * 2 lots
    assert mnq[0]["commission"] == -2.0 and mnq[1]["side"] == "sell" and mnq[1]["profit"] == 20.0
    aapl = [x for x in t if x["instrument"] == "AAPL"][0]
    assert aapl["profit"] == 15.0 and aapl["openTime"] == "2026-03-03 10:00:00"


def test_closed_semicolon_day_first():
    r = read(CLOSED_DMY.encode())
    assert r["format"] == "generic_closed"
    assert len(r["statement"]["trades"]) == 3
    first = r["statement"]["trades"][0]
    assert first["openTime"] == "2026-03-02 09:30:00" and first["side"] == "sell" and first["profit"] == -50.0
    assert r["statement"]["trades"][1]["openTime"] == "2026-03-04 12:00:00"  # dotted: day first
    assert first["openPrice"] == 1.09 and first["commission"] == -0.5


def test_closed_month_first_with_a_day_over_12():
    r = read(CLOSED_MDY.encode())
    assert [t["openTime"] for t in r["statement"]["trades"]] == ["2026-03-02 09:30:00", "2026-03-13 09:30:00"]


def test_all_ambiguous_dates_stop_and_say_how():
    with pytest.raises(KitError) as e:
        read(AMBIG.encode())
    assert "--date-order" in e.value.text and "dmy" in e.value.text and "mdy" in e.value.text
    assert "day-first" in e.value.text and "month-first" in e.value.text
    r = read(AMBIG.encode(), date_order="dmy")
    assert [t["openTime"] for t in r["statement"]["trades"]][0] == "2026-02-01 00:00:00"
    assert len(r["statement"]["trades"]) == 2
    r = read(AMBIG.encode(), date_order="mdy")
    assert r["statement"]["trades"][0]["openTime"] == "2026-01-02 00:00:00"
    with pytest.raises(KitError) as e:
        read(AMBIG.encode(), date_order="ymd")
    assert "dmy" in e.value.text


def test_missing_required_column_is_named():
    with pytest.raises(KitError) as e:
        read(b"Time,Symbol,Side,Quantity\n2026-03-02 09:31:00,MNQ,Buy,2\n")
    assert "Missing columns: price" in e.value.text
    with pytest.raises(KitError) as e:
        read(b"Open Time,Close Time,Symbol,Side,Quantity,Entry Price\n2026-03-02 09:31,2026-03-02 10:00,AAPL,Buy,2,5\n")
    assert "P&L" in e.value.text


def test_unreadable_rows_are_counted_not_guessed():
    text = EXEC_ISO + "not a time,AAPL,Buy,1,1\n"
    r = read(text.encode())
    assert r["rowsRead"] == 6 and r["rowsTotal"] == 7 and "a time we couldn't read" in r["skippedLine"]


def test_a_file_that_is_neither_still_refuses_as_before():
    with pytest.raises(KitError):
        read(b"a,b,c\n1,2,3\n")


def test_metatrader_style_csv_still_reads_as_metatrader():
    text = "Open Time,Close Time,Symbol,Type,Size,Profit\n2026.03.02 09:30,2026.03.02 10:00,EURUSD,buy,1,10\n"
    r = read(text.encode())
    assert r["format"] is None and len(r["statement"]["trades"]) == 1


def test_a_broker_shaped_file_keeps_its_brokers_error():
    from quantwright.statement import NO_TRADES
    text = ("Contract,B/S,Filled Qty,Avg Fill Price,Fill Time\n"
            "AAPL,Buy,10,200.00,2026-03-03 10:00:00\nAAPL,Sell,10,201.50,2026-03-03 11:00:00\n")
    with pytest.raises(KitError) as e:
        read(text.encode())
    assert e.value.text == NO_TRADES == "This file has no closed trades in it. Nothing was uploaded."


def _exec(symbol, buy=100.0, sell=101.0):
    return (f"Time,Symbol,Side,Quantity,Price\n2026-03-02 09:31:00,{symbol},Buy,1,{buy}\n"
            f"2026-03-02 09:45:00,{symbol},Sell,1,{sell}\n").encode()


def test_futures_with_a_known_root_use_its_point_value():
    assert read(_exec("ESZ6", 5000, 5001))["statement"]["trades"][0]["profit"] == 50.0  # ES: $50 a point


def test_futures_with_an_unknown_root_stop_and_name_the_contract():
    with pytest.raises(KitError) as e:
        read(_exec("XYZH7"))
    assert "XYZH7" in e.value.text and "Point value not known" in e.value.text and "Nothing was read" in e.value.text


def test_plain_tickers_keep_point_value_one():
    assert read(_exec("SPY", 500, 502))["statement"]["trades"][0]["profit"] == 2.0


def test_closed_positions_carry_their_own_pnl_for_any_symbol():
    text = ("Open Time,Close Time,Symbol,Side,Quantity,P&L\n"
            "2026-03-02 09:31,2026-03-02 10:00,XYZH7,Buy,1,123.5\n")
    assert read(text.encode())["statement"]["trades"][0]["profit"] == 123.5


# the flag: one constant names it in the message and in argparse
import io
import json

from quantwright import cli
from quantwright.statement import DATE_ORDER_FLAG


def _qwk(tmp_path, *args, text=AMBIG):
    f = tmp_path / "s.csv"
    f.write_text(text)
    out = io.StringIO()
    code = cli.main(["statement", str(f), "--json", *args], cli.Deps(out=out, err=io.StringIO()))
    return code, json.loads(out.getvalue())


def test_qwk_statement_stops_without_the_flag_and_reads_with_it(tmp_path):
    code, doc = _qwk(tmp_path)
    assert code != 0 and DATE_ORDER_FLAG in doc["error"] and "Can't tell day-first" in doc["error"]
    code, doc = _qwk(tmp_path, DATE_ORDER_FLAG, "dmy")
    assert code == 0 and doc["read"]["rowsRead"] == 4


def test_every_reader_command_takes_the_flag(tmp_path):
    p = cli._parser()
    assert DATE_ORDER_FLAG == "--date-order"
    for cmd in (["statement", "f", "--json"], ["news-window", "f"], ["rule-vs-you", "f", "--freeze", "x", "--bars", "b"]):
        try:
            a = p.parse_args([*cmd, DATE_ORDER_FLAG, "mdy"])
        except SystemExit:
            pytest.fail(f"{cmd[0]} rejects {DATE_ORDER_FLAG}")
        assert a.date_order == "mdy"


def test_qwk_fills_court_stops_without_the_flag_and_reads_with_it(tmp_path, monkeypatch):
    from quantwright import fillscourt
    monkeypatch.setattr(fillscourt, "ruleVsYou", lambda rule, statement: {"weeks": []})
    (tmp_path / "s.csv").write_text(AMBIG)
    (tmp_path / "rule.json").write_text(json.dumps({"freeze_id": "f-1"}))
    base = ["fills", "court", "--freeze-id", "f-1", "--rule", str(tmp_path / "rule.json"),
            "--statement", str(tmp_path / "s.csv")]

    def go(*extra):
        out, err = io.StringIO(), io.StringIO()
        return cli.main([*base, *extra], cli.Deps(out=out, err=err)), out.getvalue() + err.getvalue()
    code, text = go()
    assert code != 0 and "Can't tell day-first" in text and DATE_ORDER_FLAG in text
    code, text = go(DATE_ORDER_FLAG, "dmy")
    assert "Can't tell" not in text and "found no weeks" in text, text  # past the statement read, into the diff
