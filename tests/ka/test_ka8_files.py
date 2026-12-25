# SPDX-License-Identifier: MIT
"""Item 8: a real broker's file at the first try. Windows-1252 files are counted, title lines are named, dates are always
visible, the clock of intraday bars is checked inside `data add`, it says where the data went, and a cTrader history reads.
Every file here is made up."""
from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from quantwright import cli
from quantwright.data import calendars, convert, peek
from quantwright.statement import read

NY = ZoneInfo("America/New_York")


def run(argv, home=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, home=home)), out.getvalue(), err.getvalue()


def german_export(path: Path, zone: str, days: int = 40, start=dt.date(2025, 3, 3), brk: bool = True) -> Path:
    """An index CFD's hourly bars as a German terminal writes them: two title lines, semicolons, decimal commas, the
    broker's own clock, Windows-1252."""
    rows, px = [], 18000.0
    for d in range(days):
        day = start + dt.timedelta(days=d)
        for h in range(24):
            ny = dt.datetime(day.year, day.month, day.day, h, tzinfo=NY)
            shut = day.weekday() == 5 or day.weekday() == 6 and h < (18 if brk else 17) or day.weekday() == 4 and h >= 17 or brk and h == 17
            if shut:
                continue
            px += ((d * 7 + h) % 5) - 2
            off = calendars._off(calendars.zone(zone), ny.astimezone(dt.timezone.utc))
            t = (ny.astimezone(dt.timezone.utc) + off).replace(tzinfo=None)
            rows.append((t, f"{t:%d.%m.%Y %H:%M};{px:.2f};{px + 3:.2f};{px - 3:.2f};{px + 1:.2f};100".replace(".", ",").replace(
                f"{t:%d,%m,%Y}", f"{t:%d.%m.%Y}")))
    rows.sort()
    path.write_bytes(("Kursübersicht DAX40 für März\nZeitraum geöffnet\nDate;Open;High;Low;Close;Volume\n"
                      + "\n".join(r for _, r in rows) + "\n").encode("cp1252"))
    return path


def add(tmp_path, f, tz):
    return run(["data", "add", str(f), "--recipe", "auto", "--answer", "symbol=GER40", "--answer", "venue=OTC", "--answer", f"tz={tz}"],
               tmp_path / "home")


def test_a_windows_1252_file_is_counted(tmp_path):
    f = tmp_path / "raw.csv"
    f.write_bytes("Datum;Schluß\n01.02.2025;1,5\n02.02.2025;1,6\n".encode("cp1252"))
    assert convert.raw_rows(f, 1) == 2
    f.write_bytes(b"\x00\x01\x02\x03binary\n\x00")
    assert convert.raw_rows(f, 1) is None
    probs, _ = convert.reconcile(5, 3, [], None)
    assert "title lines above the header belong in header_rows" in probs[0]


def test_peek_finds_the_header_and_shows_the_dates(tmp_path):
    f = german_export(tmp_path / "GER40_H1.csv", "NY+7")
    code, out, _ = run(["data", "peek", str(f)])
    assert code == 0 and "2 line(s) above the header" in out and "Date: timestamp" in out
    assert "03.03.2025 07:00 | 99999,99" in out and "17998" not in out
    code, out, _ = run(["data", "peek", str(f), "--show-values"])
    assert code == 0 and "03.03.2025 07:00 | 17998,00" in out
    b = tmp_path / "db.csv"
    b.write_text("ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol\n"
                 "1704207000000000000,33,1,1,4800000000000,4801000000000,4799000000000,4800500000000,5,ESH4\n")
    code, out, _ = run(["data", "peek", str(b), "--show-values"])
    assert "Values stay masked: this is Databento data" in out and "4800500000000" not in out
    assert "1704207000000000000 | 99" in out and "close: integer" in out


def test_add_says_where_the_data_went_and_that_the_clock_is_off(tmp_path):
    f = german_export(tmp_path / "GER40_H1.csv", "NY+7")
    code, out, err = add(tmp_path, f, "Europe/Athens")   # Europe's summer-time dates on a clock that keeps New York's
    assert code == 0, err
    path = next(ln.split("saved in ", 1)[1] for ln in out.splitlines() if "saved in " in ln)
    assert Path(path).is_file()
    assert "the file's hours are right, and from the week of 2025-03-10 1 h ahead (2 change(s) in all)" in out and "summer time on other dates" in out
    code, out, _ = add(tmp_path, f, "NY+7")
    assert code == 0 and "clock: fits the New York trading week" in out and "as it is" in out
    code, out, _ = add(tmp_path, f, "UTC")
    assert "the file's hours are 2 h ahead, and from the week of 2025-03-10 3 h ahead" in out
    assert "every price is a whole number" in out   # a note, not a refusal: an index in whole points is no file of cents


@pytest.mark.parametrize("tz,says", [("NY+7", "fits the New York trading week (Sunday 17:00 to Friday 17:00) as it is"), ("UTC", "the file's hours are 3 h ahead (`qwk session-align <file> --venue FX`")])
def test_spot_fx_has_its_own_week(tmp_path, tz, says):
    f = german_export(tmp_path / "EURUSD_H1.csv", "NY+7", brk=False)
    assert says in add(tmp_path, f, tz)[1]


def test_a_market_with_other_hours_gets_no_clock_line():
    from quantwright.sessionalign import week_line
    berlin = np.array([int(dt.datetime(2025, 5, d, h, tzinfo=ZoneInfo("Europe/Berlin")).timestamp()) * 10**9
                       for d in range(5, 10) for h in range(9, 17)])
    assert week_line(berlin) is None


CTRADER = """ID,Symbol,Opening Direction,Opening Time (UTC+2),Closing Time (UTC+2),Entry Price,Closing Price,Closing Quantity,Commission,Swap,Net $
101,EURUSD,Buy,13/03/2026 09:30:12.120,13/03/2026 10:00:01.004,1.08000,1.08500,10000,-0.60,0.00,49.40
102,XAUUSD,Sell,02/03/2026 14:05:00.000,02/03/2026 16:20:00.000,2650.10,2655.10,10,-0.70,-1.20,-51.90
"""


def test_a_ctrader_history_reads_and_its_net_column_is_not_charged_twice():
    r = read(CTRADER.encode())
    trades = r["statement"]["trades"]
    assert r["format"] == "generic_closed" and r["rowsRead"] == 2
    assert [(t["instrument"], t["side"], t["openTime"], t["lots"], t["closes"][0]["net"]) for t in trades] == [
        ("XAUUSD", "sell", "2026-03-02 14:05:00", 10, -51.9), ("EURUSD", "buy", "2026-03-13 09:30:12", 10000, 49.4)]
    assert (trades[0]["openPrice"], trades[0]["closePrice"]) == (2650.1, 2655.1)
    assert any("costs are already in it" in f for f in r["flags"])
