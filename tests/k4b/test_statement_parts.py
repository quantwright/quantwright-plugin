# SPDX-License-Identifier: MIT
"""A statement trade closed in parts: its price is the fills' own, weighted by size, and each part's money stays on the
day it left. Invented statements; every reader that joins rows has a case. MetaTrader's reader has its own join."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

from quantwright import card, cli, fillscourt, freeze, rulevsyou, tradelist
from quantwright.statement import debrief as D
from quantwright.statement import check, read
from quantwright.statement.check import analyse
from quantwright.util import Refused

HOLD = {"balance": 50000, "daily": 5, "max": 10}


def ninjatrader(rows):
    head = "Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission\n"
    return head + "".join(f"{i},{sym} 12-26,Sim101,Long,{q},{a},{b},{t0},{t1},{p},{c}\n"
                          for i, (sym, q, a, b, t0, t1, p, c) in enumerate(rows, 1))


def tradovate_closed(rows):
    head = "symbol,buyFillId,sellFillId,qty,buyPrice,sellPrice,pnl,boughtTimestamp,soldTimestamp,Commission\n"
    return head + "".join(f"{sym}Z6,{i},{i}9,{q},{a},{b},{p},{t0},{t1},{c}\n"
                          for i, (sym, q, a, b, t0, t1, p, c) in enumerate(rows, 1))


def generic_closed(rows):
    head = "open time,close time,symbol,side,qty,entry price,exit price,pnl,fees\n"
    return head + "".join(f"{iso(t0)},{iso(t1)},{sym},buy,{q},{a},{b},{p},{c}\n" for sym, q, a, b, t0, t1, p, c in rows)


def fills_of(rows):
    """One buy for all rows, then a sell for each."""
    sym, _, a, _, t0, _, _, _ = rows[0]
    return sym, [(t0, 1, sum(r[1] for r in rows), a)] + [(r[5], -1, r[1], r[3]) for r in rows]


def tradovate_fills(rows):
    sym, fills = fills_of(rows)
    return ("Contract,B/S,Filled Qty,Avg Fill Price,Fill Time,Status\n"
            + "".join(f"{sym}Z6,{'Buy' if s > 0 else 'Sell'},{q},{p},{t},Filled\n" for t, s, q, p in fills))


def generic_fills(rows):
    sym, fills = fills_of(rows)
    return ("Time,Symbol,Side,Quantity,Price,Commission\n"
            + "".join(f"{iso(t)},{sym},{'Buy' if s > 0 else 'Sell'},{q},{p},0\n" for t, s, q, p in fills))


def iso(t):
    d, clock = t.split(" ")
    mo, day, y = d.split("/")
    return f"{y}-{mo}-{day} {clock}"


def flex(rows, commission=0.0, multiplier=20):
    sym, fills = fills_of(rows)
    return ("<FlexQueryResponse queryName=\"Synthetic\" type=\"AF\"><FlexStatements count=\"1\"><FlexStatement accountId=\"U1\"><Trades>"
            + "".join(f'<Trade accountId="U1" currency="USD" assetCategory="FUT" symbol="{sym}Z6" conid="1" multiplier="{multiplier}" '
                      f'dateTime="{iso(t).replace("-", "").replace(" ", ";").replace(":", "")}" quantity="{s * q}" tradePrice="{p}" '
                      f'ibCommission="{-commission * q}" buySell="{"BUY" if s > 0 else "SELL"}" levelOfDetail="EXECUTION" />'
                      for t, s, q, p in fills)
            + "</Trades></FlexStatement></FlexStatements></FlexQueryResponse>")


READERS = {"ninjatrader": ninjatrader, "tradovate closed rows": tradovate_closed, "tradovate fills": tradovate_fills,
           "ibkr flex": flex, "generic closed rows": generic_closed, "generic fills": generic_fills}
# Monday 5 October 2026: two NQ bought at 20,000; one sold that day at 19,850, one on Tuesday at 20,150.
TWO_DAYS = [("NQ", 1, 20000, 19850, "10/05/2026 09:30:00", "10/05/2026 10:00:00", -3000, 0),
            ("NQ", 1, 20000, 20150, "10/05/2026 09:30:00", "10/06/2026 10:00:00", 3000, 0)]


def trades_of(text):
    return read(text.encode())["statement"]["trades"]


@pytest.mark.parametrize("reader", READERS)
def test_each_part_keeps_its_day_and_its_money(reader):
    s = read(READERS[reader](TWO_DAYS).encode())["statement"]
    [t] = s["trades"]
    assert t["closes"] == [{"time": "2026-10-05 10:00:00", "net": -3000}, {"time": "2026-10-06 10:00:00", "net": 3000}]
    assert (t["lots"], t["closeTime"], t["profit"]) == (2, "2026-10-06 10:00:00", 0)
    c = analyse(s, HOLD)
    assert c["worstDay"] == {"on": "2026-10-05", "net": -3000} == {"on": c["deepestDay"]["on"], "net": c["deepestDay"]["low"]}
    assert c["drawdown"] == {"amount": 3000, "from": 50000, "on": "2026-10-05"}
    assert c["reached"]["daily"] == "2026-10-05" and c["attempt"]["trades"] == 1 and c["attempt"]["result"] == 0
    assert D.worst_day_of(s) == -3000 and D.drawdown_of(D.week_nets(s)) == -3000
    assert D.week_nets(s) == [-3000, 3000] and D.trade_nets(s) == [[-3000, 3000]]


@pytest.mark.parametrize("reader", READERS)
def test_the_exit_price_is_the_fills_own_weighted_by_size(reader):
    even = [("NQ", 1, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 200, 0),
            ("NQ", 1, 100, 90, "10/05/2026 09:30:00", "10/05/2026 11:00:00", -200, 0)]
    [t] = trades_of(READERS[reader](even))
    assert (t["openPrice"], t["closePrice"], t["profit"]) == (100, 100, 0)
    three_to_one = [("NQ", 3, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 600, 0), even[1]]
    [t] = trades_of(READERS[reader](three_to_one))
    assert (t["openPrice"], t["closePrice"], t["profit"]) == (100, 105, 400)
    assert (t["closePrice"] - t["openPrice"]) * t["lots"] * 20 == t["profit"]


@pytest.mark.parametrize("reader", ["ninjatrader", "tradovate closed rows", "generic closed rows"])
def test_two_entry_prices_at_one_time_are_weighted_too(reader):
    rows = [("NQ", 3, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 600, 0),
            ("NQ", 1, 104, 114, "10/05/2026 09:30:00", "10/05/2026 11:00:00", 200, 0)]
    [t] = trades_of(READERS[reader](rows))
    assert (t["openPrice"], t["closePrice"]) == (101, 111)
    assert (t["closePrice"] - t["openPrice"]) * t["lots"] * 20 == t["profit"] == 800


@pytest.mark.parametrize("reader", ["ninjatrader", "tradovate closed rows", "generic closed rows"])
def test_costs_inside_the_money_never_move_the_price(reader):
    rows = [("NQ", 1, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 196, 0),
            ("NQ", 1, 100, 90, "10/05/2026 09:30:00", "10/05/2026 11:00:00", -204, 0)]
    [t] = trades_of(READERS[reader](rows))
    assert (t["closePrice"], t["profit"]) == (100, -8)


def test_money_per_point_that_differs_between_parts_never_moves_the_price():
    rows = [("NQ", 1, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 200, 0),
            ("NQ", 1, 100, 90, "10/05/2026 09:30:00", "10/05/2026 11:00:00", -20, 0)]
    [t] = trades_of(ninjatrader(rows))
    assert (t["closePrice"], t["profit"]) == (100, 180)


def test_commission_goes_with_its_part_and_adds_up():
    rows = [(*TWO_DAYS[0][:7], 2.5), (*TWO_DAYS[1][:7], 1.5)]
    for reader in ("ninjatrader", "tradovate closed rows", "generic closed rows"):
        [t] = trades_of(READERS[reader](rows))
        assert t["commission"] == -4 and [c["net"] for c in t["closes"]] == [-3002.5, 2998.5]
    [t] = trades_of(flex(TWO_DAYS, commission=1.25))  # each lot pays its own share of the entry's commission
    assert t["commission"] == -5 and [c["net"] for c in t["closes"]] == [-3002.5, 2997.5]


def test_cents_add_up_when_a_lot_leaves_in_thirds():
    rows = [("NQ", 1, 100, 100.001 + k / 1000, "10/05/2026 09:30:00", f"10/0{5 + k}/2026 10:00:00", 0, 0) for k in range(3)]
    [t] = trades_of(flex(rows, commission=0.333, multiplier=1.7))
    assert len(t["closes"]) == 3
    assert abs(sum(c["net"] for c in t["closes"]) - (t["profit"] + t["commission"])) < 1e-9
    assert all(abs(c["net"] * 100 - round(c["net"] * 100)) < 1e-9 for c in t["closes"])


@pytest.mark.parametrize("reader", READERS)
def test_two_parts_at_the_same_time_are_one_step_of_the_balance(reader):
    rows = [("NQ", 1, 100, 110, "10/05/2026 09:30:00", "10/05/2026 10:00:00", 200, 0),
            ("NQ", 1, 100, 90, "10/05/2026 09:30:00", "10/05/2026 10:00:00", -200, 0)]
    s = read(READERS[reader](rows).encode())["statement"]
    [t] = s["trades"]
    assert t["closes"] == [{"time": "2026-10-05 10:00:00", "net": 0}] and t["closePrice"] == 100
    c = analyse(s, HOLD)
    assert c["worstDay"]["net"] == c["drawdown"]["amount"] == 0 and c["deepestDay"]["low"] == 0


# One order in, filled at 20,060 and at 20,000; one fill of 2 out at 20,030: -600 and +600 in one second, so nothing was lost.
TWO_LOTS = [("10/05/2026 10:00:00", 1, 1, 20060), ("10/05/2026 10:00:00", 1, 1, 20000), ("10/05/2026 11:00:00", -1, 2, 20030)]


@pytest.mark.parametrize("reader", ["tradovate fills", "generic fills", "ibkr flex"])
@pytest.mark.parametrize("side", [1, -1])
def test_one_fill_that_closes_two_lots_shows_no_loss_in_between(reader, side, monkeypatch):
    monkeypatch.setitem(globals(), "fills_of", lambda fills: ("NQ", [(t, s * side, q, p) for t, s, q, p in fills]))
    s = read(READERS[reader](TWO_LOTS).encode())["statement"]
    [t] = s["trades"]
    assert (t["side"], t["lots"], t["openPrice"], t["closePrice"]) == ("buy" if side > 0 else "sell", 2, 20030, 20030)
    assert t["profit"] == 0 and t["closes"] == [{"time": "2026-10-05 11:00:00", "net": 0}]
    c = analyse(s, {**HOLD, "daily": 1})
    assert c["drawdown"]["amount"] == 0 and c["deepestDay"]["low"] == 0 and c["reached"]["daily"] is None
    assert D.worst_day_of(s) == D.drawdown_of(D.week_nets(s)) == 0


# Bought at 20,050 at 09:00 and at 19,990 at 09:30: two trades. One fill of 2 at 20,020 closes both: -600 and +600.
TWO_TRADES = [("10/05/2026 09:00:00", 1, 1, 20050), ("10/05/2026 09:30:00", 1, 1, 19990), ("10/05/2026 10:00:00", -1, 2, 20020)]


@pytest.mark.parametrize("reader", ["tradovate fills", "generic fills", "ibkr flex"])
def test_one_order_that_closes_two_trades_shows_no_loss_in_between(reader, monkeypatch):
    monkeypatch.setitem(globals(), "fills_of", lambda fills: ("NQ", fills))
    s = read(READERS[reader](TWO_TRADES).encode())["statement"]
    assert [t["profit"] for t in s["trades"]] == [-600, 600]
    c = analyse(s, {**HOLD, "daily": 1, "target": 8})
    assert c["drawdown"]["amount"] == 0 and c["deepestDay"]["low"] == 0 and c["reached"]["daily"] is None and c["luck"]["real"] == "neither"
    assert c["lowest"]["balance"] == 50000 and c["size"]["lossPct"]["largest"] == pytest.approx(1.2)  # 600 of the 50,000 before the order
    assert D.worst_day_of(s) == D.drawdown_of(D.week_nets(s)) == 0 and len(D.trade_nets(s)) == 2
    assert D.band_line(D.week_nets(s), D.worst_day_of(s), [], daily_loss=500, trades=2)["inside"]


def test_a_sum_of_one_second_that_breaks_the_limit_still_shows(monkeypatch):
    monkeypatch.setitem(globals(), "fills_of", lambda fills: ("NQ", fills))
    s = read(tradovate_fills([*TWO_TRADES[:2], ("10/05/2026 10:00:00", -1, 2, 19990)]).encode())["statement"]  # -1,200 and 0
    c = analyse(s, {**HOLD, "daily": 1})
    assert c["drawdown"]["amount"] == 1200 and c["deepestDay"]["low"] == -1200 and c["reached"]["daily"] == "2026-10-05"
    assert D.worst_day_of(s) == -1200


def metatrader(rows):
    """Closed positions, one row each: (opened, closed, money, comment)."""
    head = "Ticket,Open Time,Type,Size,Symbol,Price,Close Time,Price,Commission,Swap,Profit,Comment\n"
    return head + "".join(f"{k},{a},buy,1,eurusd,1.1,{b},1.1,0,0,{net},{note}\n" for k, (a, b, net, note) in enumerate(rows, 1))


DAY = "2026.10.05"
MINUTES = "This file has no seconds. Trades closed in the same minute count together, so a loss, limit or target reached inside that minute can be missed."


def closed(*times, money=(-600, 600)):
    """Two NQ trades in the generic reader's columns, 600 down and 600 up, closed at `times`."""
    return "Symbol,Side,Quantity,Entry Time,Exit Time,Entry Price,Exit Price,Profit\n" + "".join(
        f"NQZ6,Buy,1,2026-10-0{k + 1},{t},20000,{20000 + m / 20},{m}\n" for k, (t, m) in enumerate(zip(times, money)))


def ninja(*times):
    """The same two trades in NinjaTrader's columns, and a third that made nothing where there are three times."""
    return "Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit\n" + "".join(
        f"NQ 12-26,Sim101,Long,1,20000,{20000 + m / 20},10/0{k + 1}/2026 9:00:00 AM,{t},{m}\n" for k, (t, m) in enumerate(zip(times, (-600, 600, 0))))


@pytest.mark.parametrize("text, clock, joined", [
    (metatrader([(DAY, DAY, -600, ""), (DAY, DAY, 600, "")]), "dates", False),
    (closed("2026-10-05", "2026-10-05"), "dates", False),
    (metatrader([(DAY, f"{DAY} 00:00:00", -600, ""), (DAY, f"{DAY} 00:00:00", 600, "")]), "dates", False),  # every close at midnight: only dates
    (closed("2026-10-05 00:00:00", "2026-10-05 00:00:00"), "dates", False),
    (closed("2026-10-05 00:00", "2026-10-05 00:00"), "dates", False),
    (closed("10/05/2026 12:00:00 AM", "10/05/2026 12:00:00 AM", "10/15/2026 12:00:00 AM", money=(-600, 600, 0)), "dates", False),
    (ninja("10/05/2026 12:00:00 AM", "10/05/2026 12:00:00 AM", "10/15/2026 12:00:00 AM"), "dates", False),
    (ninja("10/05/2026 10:00:00 PM", "10/05/2026 10:00:00 PM", "10/15/2026 10:00:00 AM"), None, True),
    (metatrader([(DAY, f"{DAY} 00:00:00", -600, ""), (DAY, f"{DAY} 00:00:00", 600, ""), (DAY, "2026.10.06 10:00:00", 0, "")]), None, True),
    (closed("2026-10-05 00:00:00", "2026-10-05 00:00:00", "2026-10-06 10:00:00", money=(-600, 600, 0)), None, True),
    (metatrader([(DAY, f"{DAY} 00:00", -600, ""), (DAY, f"{DAY} 00:00", 600, ""), (DAY, "2026.10.06 10:00", 0, "")]), "minutes", True),
    (metatrader([(DAY, f'"{DAY}, 10:00"', -600, ""), (DAY, f'"{DAY}, 10:00"', 600, "")]), "dates", False),  # this reader takes the date only
    *[(metatrader([(DAY, f"{DAY} {at}", -600, ""), (DAY, f"{DAY} {at}", 600, "")]), "dates", False)  # and this one leaves AM and PM out
      for at in ("10:00 PM", "10:00PM", "10:00:00 pm", "10:00 p.m.")],
    (closed("2026-10-05 10:00", "2026-10-05 10:00"), "minutes", True),
    (closed("10/05/2026 10:00 AM", "10/05/2026 10:00 AM", "10/15/2026 11:00 AM", money=(-600, 600, 0)), "minutes", True),
    (closed("2026-10-05 10:00", "2026-10-05 10:00", "2026-10-06", money=(-600, 600, 0)), "dates", False),  # one close without a time
    (closed("2026-10-05 10:00", "2026-10-05 10:00", "2026-10-06 10:00:30", money=(-600, 600, 0)), None, True),
], ids=["MT dates", "dates", "MT all midnight", "all midnight", "all midnight, minutes", "all 12 AM", "NT all 12 AM", "NT PM", "MT midnight",
        "midnight", "MT midnight, minutes", "MT comma", "MT PM", "MT PM joined", "MT pm", "MT p.m.", "minutes", "AM and PM", "one date", "one with seconds"])
def test_how_the_file_prints_its_close_times_decides_what_one_step_is(text, clock, joined, tmp_path):
    """Dates without clock times keep each exit a step: one step a day would hide the loss inside the day."""
    s = read(text.encode())["statement"]
    assert s.get("clock") == clock
    assert [c["net"] for t in s["trades"] for c in t["closes"]][:2] == [-600, 600]
    c, low = analyse(s, {"balance": 50000, "daily": 1, "target": 8}), 0 if joined else -600
    assert c["reached"]["daily"] == (None if joined else "2026-10-05") and c["drawdown"]["amount"] == -low and c["deepestDay"]["low"] == low
    assert c["luck"]["real"] == ("neither" if joined else "daily") and D.worst_day_of(s) == D.drawdown_of(D.week_nets(s)) == low
    src, out = tmp_path / "s.csv", io.StringIO()
    src.write_text(text)
    assert cli.main(["statement", str(src), "--json"], cli.Deps(home=tmp_path, out=out)) == 0
    assert json.loads(out.getvalue())["check"].get("note") == (MINUTES if clock == "minutes" else None)


def test_minutes_are_said_only_where_two_exits_share_one():
    """Also for two parts of one trade."""
    def note(text):
        return check.minutes_note(read(text.encode())["statement"])
    assert note(closed("2026-10-05 10:00", "2026-10-05 10:01")) is None
    parts = [("10:00", -600), ("10:00", 600)]
    for reader in (metatrader([(f"{DAY} 09:00", f"{DAY} {at}", net, n) for (at, net), n in zip(parts, ("to #2", "from #1"))]),
                   "Time,Symbol,Side,Quantity,Price\n2026-10-05 09:00,NQZ6,Buy,2,20000\n2026-10-05 10:00,NQZ6,Sell,1,19970\n2026-10-05 10:00,NQZ6,Sell,1,20030\n"):
        s = read(reader.encode())["statement"]
        assert len(s["trades"]) == 1 and check.minutes_note(s) == MINUTES and D.trade_nets(s) == [[0]]


@pytest.mark.parametrize("apart_at, said", [("10:00:00", "drawdown of this file with every trade counted on its own, −600.00, is"),
                                            ("10:00:01", "drawdown of this file, −600.00, is")])
def test_the_drawn_band_compares_trades_with_trades(apart_at, said, tmp_path):
    """Sixteen days with one trade of -600 and one of +600, closed in the same second or one after the other. The band draws single trades, so
    the file's drawdown is of single trades too; the check adds up what closed in one second."""
    rows = "".join(f"NQZ6,Buy,1,2026-10-{d:02d} 09:0{k}:00,2026-10-{d:02d} {t},20000,{20000 + m / 20},{m}\n"
                   for d in range(1, 17) for k, (t, m) in enumerate((("10:00:00", -600), (apart_at, 600))))
    src, out = tmp_path / "s.csv", io.StringIO()
    src.write_text("Symbol,Side,Quantity,Entry Time,Exit Time,Entry Price,Exit Price,Profit\n" + rows)
    s = read(src.read_bytes())["statement"]
    same = apart_at == "10:00:00"
    assert D.week_nets(s) == ([0] * 16 if same else [-600, 600] * 16) and D.week_nets_apart(s) == [-600, 600] * 16
    assert cli.main(["statement", str(src), "--json"], cli.Deps(home=tmp_path, out=out)) == 0
    doc = json.loads(out.getvalue())
    assert doc["check"]["drawdown"]["amount"] == (0 if same else 600)
    b = D.drawn_band(D.trade_nets(s), 32)
    assert doc["band"]["inside"] is (b["lo"] <= -600 <= b["hi"]) and said in doc["band"]["text"]
    assert doc["band"]["text"].endswith("resamples of your own trades)." + (
        " Trades closed at the same time are counted one by one here, so this can be larger than the drawdown above." if same else ""))


def test_midnight_is_read_before_the_clock_moves():
    """A NinjaTrader file moved from the computer's clock to UTC: midnight is what the file says, not what it becomes."""
    for times, clock in ((["10/05/2026 12:00:00 AM"] * 2, "dates"), (["10/05/2026 2:00:00 AM"] * 2, None)):
        s = read(ninja(*times).encode(), utc_offset_minutes=120)["statement"]
        assert s.get("clock") == clock


@pytest.mark.parametrize("bought, at, clock, low", [("20261002", "20261005", "dates", -600), ("20261002;093000", "20261005;000000", None, 0)])
def test_a_flex_statement_with_dates_keeps_each_exit_a_step(bought, at, clock, low):
    row = '<Trade levelOfDetail="EXECUTION" symbol="NQZ6" multiplier="20" dateTime="{}" buySell="{}" quantity="{}" tradePrice="{}" ibCommission="0" />'
    s = read(("<FlexQueryResponse><FlexStatements><FlexStatement><Trades>" + "".join(
        row.format(*r) for r in ((bought, "BUY", 2, 20000), (at, "SELL", 1, 19970), (at, "SELL", 1, 20030)))
        + "</Trades></FlexStatement></FlexStatements></FlexQueryResponse>").encode())["statement"]
    assert s.get("clock") == clock and D.worst_day_of(s) == low


def test_parts_of_one_second_are_one_step_in_the_band_too():
    s = read(metatrader([("2026.10.05 09:00:00", "2026.10.05 10:00:00", -600, "to #2"),
                         ("2026.10.05 09:00:00", "2026.10.05 10:00:00", 600, "from #1")]).encode())["statement"]
    assert len(s["trades"]) == 1 and D.trade_nets(s) == [[0]]


def test_the_trade_list_still_has_a_row_for_each_lot_of_one_fill(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "fills_of", lambda fills: ("NQ", fills))
    src, lst = tmp_path / "f.xml", tmp_path / "t.csv"
    src.write_text(flex(TWO_LOTS))
    assert cli.main(["statement", str(src), "--json", "--trades-out", str(lst)], cli.Deps(home=tmp_path, out=io.StringIO())) == 0
    assert [r.split(",")[3:] for r in lst.read_text().splitlines()[1:]] == [
        ["1.0", "20030.0", "20030.0", "NQZ6", pnl] for pnl in ("-600.0", "600.0")]  # one entry price, so the card reads one trade


def test_a_rounding_credit_on_the_last_part_keeps_its_sign():
    """20 lots in for 0.50, out one by one at no cost: 19 parts of 0.03 (0.025 rounded up) make 0.57, so the last carries +0.07."""
    head = "Time,Symbol,Side,Quantity,Price,Commission\n2026-10-05 09:30:00,NQZ6,Buy,20,100,0.5\n"
    [t] = trades_of(head + "".join(f"2026-10-05 10:00:{k:02},NQZ6,Sell,1,100,0\n" for k in range(20)))
    assert len(t["closes"]) == 20 and t["closes"][-1]["net"] == pytest.approx(0.07)
    assert sum(c["net"] for c in t["closes"]) == pytest.approx(-0.5)


@pytest.mark.parametrize("reader", READERS)
def test_one_exit_per_trade_is_as_it_was(reader):
    [t] = trades_of(READERS[reader]([("NQ", 3, 20000.25, 20010.75, "10/05/2026 09:30:00", "10/06/2026 10:00:00", 630, 0)]))
    assert t == {"id": "1", "instrument": "NQ" if reader != "ibkr flex" else "NQZ6", "side": "buy",
                 "openTime": "2026-10-05 09:30:00", "closeTime": "2026-10-06 10:00:00", "lots": 3, "openPrice": 20000.25,
                 "closePrice": 20010.75, "stop": None, "profit": 630, "commission": 0, "swap": 0, "taxes": 0,
                 "closes": [{"time": "2026-10-06 10:00:00", "net": 630}]}


@pytest.mark.parametrize("exits, limits, note", [
    ([("10/05/2026 10:00:00", -3000), ("10/06/2026 10:00:00", 3000)], True, True),    # closed over two days
    ([("10/05/2026 10:00:00", -3000), ("10/05/2026 11:00:00", 3000)], True, True),    # and over one day
    ([("10/05/2026 10:00:00", -3000), ("10/05/2026 10:00:00", 3000)], True, False),   # one second: one exit
    ([("10/05/2026 10:00:00", -3000)], True, False),
    ([("10/05/2026 10:00:00", -3000), ("10/06/2026 10:00:00", 3000)], False, False),  # no limits given: no reshuffles
])
def test_the_command_says_how_the_reshuffles_count_a_trade_in_parts(tmp_path, exits, limits, note):
    src, out = tmp_path / "p.csv", io.StringIO()
    src.write_text(ninjatrader([("NQ", 1, 20000, 20000 + net / 20, "10/05/2026 09:30:00", at, net, 0) for at, net in exits]
                               + [("NQ", 1, 20000, 20025, "10/07/2026 09:30:00", "10/07/2026 10:00:00", 500, 0)]))
    args = ["--balance", "50000", "--daily", "5", "--target", "8"] if limits else []
    assert cli.main(["statement", str(src), "--json", *args], cli.Deps(home=tmp_path, out=out)) == 0
    doc = json.loads(out.getvalue())
    assert len(doc["read"]["statement"]["trades"]) == 2 and bool(doc["check"]["luck"]) is limits
    assert ("note" in (doc["check"]["luck"] or {})) is note
    assert out.getvalue().count(
        "The reshuffles count a trade closed in parts as one result on the day its last part closed, so they can miss a limit "
        "that one part reached, or show one that was never reached.") == note


def test_the_band_draws_whole_trades_and_books_their_parts():
    week = [[-900.0, 600.0], 500.0]
    assert D.drawdown_of(week) == -900.0 and D.drawdown_of([-300.0, 500.0]) == -300.0
    pool = [-100.0, 50.0, 80.0] * 12
    assert D.drawn_band([[x] for x in pool], 5) == D.drawn_band(pool, 5)
    line = D.band_line([-900.0, 600.0], -900.0, [[-900.0, 600.0]] * 30, trades=1)
    assert line["inside"] and "−900.00" in line["text"]
    assert not D.band_line([-900.0, 600.0], -900.0, [], max_loss=800, trades=1)["inside"]


def test_the_command_shows_the_day_and_the_drawdown(tmp_path):
    src, out = tmp_path / "s.csv", io.StringIO()
    src.write_text(ninjatrader(TWO_DAYS))
    assert cli.main(["statement", str(src), "--json", "--balance", "50000", "--daily", "5", "--daily-loss", "2500"],
                    cli.Deps(home=tmp_path, out=out)) == 0
    doc = json.loads(out.getvalue())
    assert doc["check"]["worstDay"] == {"on": "2026-10-05", "net": -3000} and doc["check"]["drawdown"]["amount"] == 3000
    assert "a drawdown of −3000.00 and a worst day of −3000.00 at its lowest point, closed trades: outside your band" in doc["band"]["text"]


MT5 = Path(__file__).resolve().parents[2] / "vectors/statement/fixtures/attempt-review-kit/synthetic-mt5-report-utf16.html"


def test_the_debriefs_worst_day_is_the_low_the_daily_limit_is_checked_on(tmp_path):
    """A day of +2,000, -8,000 and +2,000 ends at -4,000 and was at -6,000. A limit of 5% of 100,000 was reached that day, so
    the band can't call it inside."""
    s = read(MT5.read_bytes())["statement"]
    c = analyse(s, {"balance": 100000, "daily": 5, "max": 10})
    assert (c["worstDay"]["net"], c["deepestDay"]["low"], c["reached"]["daily"]) == (-4000, -6000, c["deepestDay"]["on"])
    assert D.worst_day_of(s) == -6000
    out = io.StringIO()
    assert cli.main(["statement", str(MT5), "--json", "--daily-loss", "5000"], cli.Deps(home=tmp_path, out=out)) == 0
    band = json.loads(out.getvalue())["band"]
    assert band["inside"] is False and "a worst day of −6000.00 at its lowest point, closed trades: outside your band" in band["text"]


def test_a_day_that_only_rose_has_no_worst_day():
    s = {"trades": [{"closes": [{"time": f"2026-10-05 1{k}:00:00", "net": 10}]} for k in range(3)]}
    assert D.worst_day_of(s) == 0


def test_the_trade_list_has_a_row_per_exit_and_the_card_reads_one_trade(tmp_path):
    src, lst = tmp_path / "f.xml", tmp_path / "t.csv"
    src.write_text(flex(TWO_DAYS, commission=1.25))
    assert cli.main(["statement", str(src), "--json", "--trades-out", str(lst)],
                    cli.Deps(home=tmp_path, out=io.StringIO())) == 0
    rows = lst.read_text().splitlines()
    assert rows[1:] == ["2026-10-05T09:30:00,2026-10-05T10:00:00,long,1.0,20000.0,19850.0,NQZ6,-3002.5",
                        "2026-10-05T09:30:00,2026-10-06T10:00:00,long,1.0,20000.0,20150.0,NQZ6,2997.5"]
    tr = card.read_trades(lst)
    assert len(tr["pnl"]) == 2 and len(tradelist.by_trade(tr)) == 1


# ---- rule vs you, and the weekly numbers for the court ----

PARAMS = {"fast": 2, "slow": 6, "r_pct": 1.0, "qty": 1}


def _bars():
    days = np.busday_offset(np.datetime64("2026-08-03"), np.arange(80), roll="forward")
    close = np.round(20000 + 2000 * np.sin(2 * np.pi * np.arange(80) / 20), 0)
    return {"session_date": days, "close": close, "open": close, "high": close, "low": close, "volume": np.ones(80)}


def test_rule_vs_you_and_the_court_use_the_weighted_price(tmp_path):
    """Half out 100 points up and half 100 down is a flat exit: the last fill alone would read as a loss of 100."""
    (tmp_path / ".quant").mkdir()
    rec, bars = freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), _bars()
    sig = [s for s in rulevsyou.replay(rec["rule"], bars) if s["signal"] > "2026-08-20"][0]
    d0 = f"{sig['signal'][5:7]}/{sig['signal'][8:]}/{sig['signal'][:4]}"
    e = int(sig["entry"])
    s = read(ninjatrader([("NQ", 1, e, e + 100, f"{d0} 09:30:00", f"{d0} 10:00:00", 2000, 10),
                          ("NQ", 1, e, e - 100, f"{d0} 09:30:00", f"{d0} 11:00:00", -2000, 10)]).encode())["statement"]
    row = rulevsyou.compare(rec, bars, s["trades"])["rows"][0]
    unit = sig["entry"] / 100
    assert row["entry_slip_r"] == 0 and row["exit_slip_r"] == pytest.approx((sig["exit"] - e) / unit)
    week = [w for w in fillscourt.ruleVsYou({**rec, "bars": bars}, s)["weeks"] if w["k"]][0]
    assert week["k"] == 1 and week["net_sum"] == pytest.approx(-20 / (2 * unit))  # a flat trade: its costs over its lots


# 1R is 1% of 20,000 = 200 points. Two NQ make $40 a point, so $20 of commission is half a point: 0.0025R.
IN_R = {"a short that won": ([("Short", 2, 20000, 19800, 8000)], 200 / 200 - 0.0025),
        "a short that lost": ([("Short", 2, 20000, 20100, -4000)], -100 / 200 - 0.0025),
        "a short in parts that won": ([("Short", 1, 20000, 19800, 4000), ("Short", 1, 20000, 20100, -2000)], 50 / 200 - 0.0025),
        "a short in parts that lost": ([("Short", 1, 20000, 19900, 2000), ("Short", 1, 20000, 20300, -6000)], -100 / 200 - 0.0025),
        "a long that won": ([("Long", 2, 20000, 20300, 12000)], 300 / 200 - 0.0025),
        "a long that lost": ([("Long", 2, 20000, 19700, -12000)], -300 / 200 - 0.0025)}


@pytest.mark.parametrize("names", [[k] for k in IN_R] + [list(IN_R)], ids=lambda n: n[0] if len(n) == 1 else "all in one week")
def test_the_courts_sums_follow_the_side_of_the_trade(names, tmp_path):
    (tmp_path / ".quant").mkdir()
    rec, bars = freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), _bars()
    text = "Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission\n"
    for h, name in enumerate(names):  # Wednesday 7 October 2026: no signal of the rule that week
        rows = IN_R[name][0]
        text += "".join(f"1,NQ 12-26,S,{side},{q},{a},{b},10/07/2026 {9 + h:02}:00:00,10/07/2026 {9 + h:02}:{30 + k}:00,{p},{20 / len(rows)}\n"
                        for k, (side, q, a, b, p) in enumerate(rows))
    [week] = fillscourt.ruleVsYou({**rec, "bars": bars}, read(text.encode())["statement"])["weeks"]
    want = sum(IN_R[n][1] for n in names)
    assert (week["k"], week["extra"], week["missed"]) == (len(names), len(names), 0)
    assert week["net_sum"] == pytest.approx(want, abs=1e-12) and week["baseline_sum"] == pytest.approx(want, abs=1e-12)


HEAD = "Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission\n"


@pytest.mark.parametrize("a, b", [("20000", ""), ("", "19800")])
def test_a_week_with_a_blank_price_is_missing_and_says_why(a, b, tmp_path):
    """Three weeks of one short each. In the second a part has no price: that week has no sums, the others keep theirs."""
    (tmp_path / ".quant").mkdir()
    rec, bars = freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), _bars()
    text = HEAD + "".join(f"1,NQ 12-26,S,Short,1,20000,{20000 - pts},{d} 09:30:00,{d} 1{k}:00:00,{20 * pts},0\n"
                          for k, (d, pts) in enumerate([("10/07/2026", 200), ("10/14/2026", 100), ("10/21/2026", -100)]))
    text += f"1,NQ 12-26,S,Short,1,{a},{b},10/14/2026 09:30:00,10/14/2026 12:00:00,4000,0\n"
    s = read(text.encode())
    assert len(s["statement"]["trades"]) == 3
    res = fillscourt.weekly_bodies("f-1", {**rec, "bars": bars}, s, b"x")
    net = {w["iso_week"]: w["net_sum"] for w in res["bodies"]}
    assert net["2026-W41"] == 1.0 and net["2026-W43"] == -0.5 and res["missing"] == ["2026-W42"]
    assert ("2026-W42: your statement doesn't show the entry price, exit price or direction of 1 trade closed that week, so the week's result "
            "can't be worked out (counted as missing)") in fillscourt.summary(res)


def test_a_statement_whose_only_trade_has_no_price_sends_no_week(tmp_path):
    (tmp_path / ".quant").mkdir()
    rec = {**freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), "bars": _bars()}
    s = read((HEAD + "1,NQ 12-26,S,Short,1,20000,,10/14/2026 09:30:00,10/14/2026 12:00:00,4000,0\n").encode())
    res = fillscourt.weekly_bodies("f-1", rec, s, b"x")
    assert "2026-W42" in res["missing"] and "2026-W42" not in [b["iso_week"] for b in res["bodies"]]


def test_rule_vs_you_says_which_figures_a_blank_price_leaves_out(tmp_path):
    (tmp_path / ".quant").mkdir()
    rec, bars = freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), _bars()
    first, second = [s for s in rulevsyou.replay(rec["rule"], bars) if s["signal"] > "2026-08-20"][:2]

    def row(sig, exit_price):
        d = [f"{x[5:7]}/{x[8:]}/{x[:4]}" for x in (sig["signal"], sig["exit_date"])]
        return f"1,NQ 12-26,S,Long,1,{sig['entry'] + sig['entry'] / 100},{exit_price},{d[0]} 09:30:00,{d[1]} 09:30:00,0,0\n"
    trades = [read((HEAD + row(first, first["exit"]) + row(second, x)).encode())["statement"]["trades"] for x in (second["exit"], "")]
    whole, part = (rulevsyou.compare(rec, bars, t) for t in trades)
    assert whole["r_difference"] == {"total": pytest.approx(-2), "mean": pytest.approx(-1)} and whole["notes"] == []
    assert part["r_difference"] == {"total": pytest.approx(-1), "mean": pytest.approx(-1)}  # entered 1R above the rule's price
    assert part["slippage_r"] == {"entry_mean": pytest.approx(1), "exit_mean": pytest.approx(0)}
    assert part["rows"][1]["r_difference"] is None and part["rows"][1]["entry_slip_r"] == pytest.approx(1)
    assert "Your statement has no entry or exit price for 1 matched trade:" in part["text"]
    none = rulevsyou.compare(rec, bars, trades[1][1:])
    assert none["r_difference"] == {"total": None, "mean": None} and "n/a in all" in none["text"]


def test_a_trade_flat_up_to_the_last_digits_of_a_sum_is_flat():
    t = {"openPrice": 0.3, "closePrice": 0.1 + 0.2, "profit": 5.6e-17, "commission": -4.0, "swap": 0, "taxes": 0, "lots": 2}
    assert t["openPrice"] != t["closePrice"]
    assert fillscourt._costs_in_r(t, 1.0) == -2.0
    assert fillscourt._costs_in_r({**t, "closePrice": 0.4, "profit": 0.2}, 1.0) == pytest.approx(-2.0)


# ---- Tradovate's performance file: a row bought and sold in the same second ----

def performance(*rows):
    """(buy fill id, sell fill id, buy price, sell price, bought, sold) for one NQ each; $20 a point."""
    return "symbol,buyFillId,sellFillId,qty,buyPrice,sellPrice,pnl,boughtTimestamp,soldTimestamp\n" + "".join(
        f"NQZ6,{i},{j},1,{b},{s},{20 * (s - b)},10/07/2026 {t0},10/07/2026 {t1}\n" for i, j, b, s, t0, t1 in rows)


BEFORE, AFTER = (11, 12, 20000, 20010, "09:00:00", "09:05:00"), (22, 21, 20030, 20040, "10:05:00", "10:00:00")  # a long; a short
SAME = (15, 14, 20050, 20060, "09:30:00", "09:30:00")  # sold at 20,060 under the lower id, bought at 20,050


def same_second(*rows):
    r = read(performance(*rows).encode())
    return [t for t in r["statement"]["trades"] if t["openTime"] == t["closeTime"]], r


def test_the_fill_ids_tell_the_direction_where_they_follow_the_time():
    [t], r = same_second(BEFORE, SAME, AFTER)
    assert (t["side"], t["openPrice"], t["closePrice"], t["profit"]) == ("sell", 20060, 20050, 200)
    [t], _ = same_second(BEFORE, (14, 15, *SAME[2:]), AFTER)
    assert (t["side"], t["openPrice"], t["closePrice"], t["profit"]) == ("buy", 20050, 20060, 200)
    assert not any("same second" in f for f in r["flags"])


@pytest.mark.parametrize("rows", [
    [BEFORE, SAME, (21, 22, *AFTER[2:])],                        # the last row's ids run against its times
    [BEFORE, (35, 34, *SAME[2:]), AFTER],                        # its own ids are later than fills after it
    [BEFORE, ("", "", *SAME[2:]), AFTER], [("", 12, *BEFORE[2:]), SAME, AFTER], [BEFORE, (15, 15, *SAME[2:]), AFTER],
    [BEFORE, SAME], [SAME],                                      # one other row is no proof
], ids=["against the time", "out of place", "no ids", "an id missing elsewhere", "one id twice", "one other row", "alone"])
def test_a_direction_the_file_does_not_show_is_not_guessed_and_the_money_stays(rows):
    [t], r = same_second(*rows)
    assert (t["side"], t["openPrice"], t["closePrice"]) == (None, None, None)
    assert t["profit"] == 200 and t["closes"] == [{"time": "2026-10-07 09:30:00", "net": 200}]
    assert ("1 row was bought and sold in the same second: the file doesn't show which came first, so it is counted without a direction or an "
            "entry and exit price") in r["flags"]
    assert analyse(r["statement"], HOLD)["attempt"]["result"] == sum(20 * (x[3] - x[2]) for x in rows)


def test_a_trade_without_a_direction_is_left_out_of_what_uses_one(tmp_path):
    (tmp_path / ".quant").mkdir()
    rec = {**freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), "bars": _bars()}
    r = read(performance(("", "", *SAME[2:]), AFTER).encode())
    doc = rulevsyou.compare(rec, rec["bars"], r["statement"]["trades"])
    assert doc["trades_the_rule_didnt_make"] == 1 and "whether 1 trade opened long or short" in doc["text"]
    res = fillscourt.weekly_bodies("f-1", rec, r, b"x")
    assert "2026-W41" in res["missing"] and "direction of 1 trade closed that week" in fillscourt.summary(res)
    alone = read(performance(SAME).encode())["statement"]["trades"]
    with pytest.raises(Refused, match="long or short.*no trades to compare"):
        rulevsyou.compare(rec, rec["bars"], alone)


@pytest.mark.parametrize("edge", ["first", "last"])
def test_a_trade_without_a_direction_at_the_edge_still_counts_for_the_days_the_statement_covers(edge, tmp_path):
    """One trade on 5 October (W41) and one on 2 November (W45), one of them bought and sold in the same second; the market was closed in W43.
    Only that trade's own week can't be worked out, and the rule's signals from 5 October on count."""
    (tmp_path / ".quant").mkdir()
    keep = [np.datetime64(d).astype(object).isocalendar()[1] != 43 for d in _bars()["session_date"]]
    bars = {k: v[keep] for k, v in _bars().items()}
    rec = {**freeze.freeze_rule("ma_cross", PARAMS, 3, tmp_path), "bars": bars}
    whole, same = ("09:30:00", "09:45:00"), ("09:30:00", "09:30:00")
    a, b = (same, whole) if edge == "first" else (whole, same)
    text = ("symbol,qty,buyPrice,sellPrice,pnl,boughtTimestamp,soldTimestamp\n"
            f"NQZ6,1,20000,20010,200,10/05/2026 {a[0]},10/05/2026 {a[1]}\nNQZ6,1,20000,20010,200,11/02/2026 {b[0]},11/02/2026 {b[1]}\n")
    r = read(text.encode())
    assert [t["side"] for t in r["statement"]["trades"]] == ([None, "buy"] if edge == "first" else ["buy", None])
    res = fillscourt.weekly_bodies("f-1", rec, r, b"x")
    own, other = ("2026-W41", "2026-W45") if edge == "first" else ("2026-W45", "2026-W41")
    assert res["missing"] == [own] and sorted(w["iso_week"] for w in res["bodies"]) == sorted(["2026-W42", "2026-W44", other])
    doc = rulevsyou.compare(rec, bars, r["statement"]["trades"])
    sigs = [s["signal"] for s in rulevsyou.replay(rec["rule"], bars) if "2026-10-02" <= s["signal"] <= "2026-11-02"]
    assert doc["window"] == {"from": "2026-10-05", "to": "2026-11-02"} and sigs
    assert doc["signals_not_taken"] + doc["matched"] == len(sigs)


STEPS = json.loads((Path(__file__).resolve().parents[2] / "vectors/statement/steps.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", STEPS["sameSecond"], ids=lambda c: c["name"])
def test_exits_of_one_second_equal_checks_reference(case):
    s = {"trades": [{**dict(zip(STEPS["tradeFields"], t)), "closes": c} for t, c in zip(case["trades"], case["closes"])]}
    s |= {"clock": case["clock"]} if case["clock"] else {}
    want, rules = case["expected"], case["rules"]
    assert [D.drawdown_of(D.week_nets(s)), D.worst_day_of(s)] == pytest.approx([want["drawdown"], want["worstDay"]])
    if rules["drawdown"] == "static":  # the kit's check has no trailing limit
        steps = check.steps_of(s["trades"], s.get("clock"))
        limits = {"daily": rules["dailyLoss"], "max": rules["maxLoss"], "target": rules["target"]}
        assert check.walk([x["net"] for x in steps], [x["time"][:10] for x in steps], rules["start"], limits) == want["actual"]["outcome"]


@pytest.mark.parametrize("case", STEPS["closeCells"], ids=lambda c: c["name"])
def test_close_cells_are_read_and_told_apart_as_checks_reference_does(case):
    text = "Ticket;Open Time;Type;Size;Symbol;Price;Close Time;Price;Commission;Swap;Profit\n" + "".join(
        f"{i};2026.10.01 09:00;buy;1;eurusd;1.1;{c};1.1;0;0;{n}\n" for i, (c, n) in enumerate(zip(case["cells"], case["nets"]), 1))
    s, want = read(text.encode())["statement"], case["expected"]
    assert [t["closeTime"] for t in s["trades"]] == want["times"] and s.get("clock") == want["clock"]
    assert [D.drawdown_of(D.week_nets(s)), D.worst_day_of(s)] == [want["drawdown"], want["worstDay"]]
    c = analyse(s, {"balance": 50000, "daily": 1})
    assert -c["drawdown"]["amount"] == want["drawdown"] and (c["reached"]["daily"] is not None) == (want["worstDay"] <= -500)
