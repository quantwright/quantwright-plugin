# SPDX-License-Identifier: MIT
"""A trader's own files: one study on a vendor's file and on its converted copy, statements whose profit is already after costs, and price
files whose missing days, holidays, currency and licence are told as they are. Made-up prices only."""
from __future__ import annotations

import csv
import io
import json
import sys

import numpy as np
import pytest

from quantwright import cli, dataaudit
from quantwright.data import calendars as cal
from quantwright.statement import read

RUNNER = """
import csv, json, sys
n, src = int(sys.argv[1]), sys.argv[2]
if src.endswith("csv"):
    bars = [(r["Date"], float(r["Open"]), float(r["Close"])) for r in csv.DictReader(open(src), delimiter=";")]
else:
    import pyarrow.parquet as pq
    bars = [(str(r["session_date"]), r["open"], r["close"]) for r in pq.read_table(src).to_pylist()]
trades, into = [], None
for i in range(n, len(bars) - 1):
    up = bars[i][2] > sum(b[2] for b in bars[i - n:i]) / n
    if up and not into:
        into = bars[i + 1]
    elif into and not up:
        trades.append((into[0], bars[i + 1][0], "long", 10, into[1], bars[i + 1][1]))
        into = None
with open("trades.csv", "w", newline="") as f:
    csv.writer(f).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *trades])
json.dump({"start": bars[0][0], "end": bars[-1][0], "trades": len(trades)}, open("results.json", "w"))
"""


def qwk(argv, home):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main([str(a) for a in argv], cli.Deps(out=out, err=err, home=home, env={}))
    return code, out.getvalue(), err.getvalue()


def price_file(path, days, sep=";"):
    rng = np.random.default_rng(4)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, len(days))))
    start = np.concatenate([[100.0], close[:-1]])
    with open(path, "w", newline="") as f:
        w = csv.writer(f, delimiter=sep)
        w.writerow(["Date", "Open", "High", "Low", "Close", "Volume"])
        for d, o, c in zip(days, start, close):
            w.writerow([d, *(f"{x:.2f}" for x in (o, max(o, c) + 0.1, min(o, c) - 0.1, c)), 1000])
    return path


def added(path, home, *more):
    code, out, err = qwk(["data", "add", path, "--recipe", "auto", "--answer", "symbol=ABC", "--json", *more], home)
    assert code == 0, out + err
    return json.loads(out)


# ---------- one study, first on the vendor's file, then on its converted copy ----------

@pytest.fixture
def study(tmp_path, monkeypatch):
    home, root = tmp_path / "home", tmp_path / "lab"
    monkeypatch.setenv("QWK_HOME", str(home))
    (root / ".quant").mkdir(parents=True)
    (root / ".quant" / "lab.toml").write_text('schema = 1\nrunner_results = "results.json"\n')
    monkeypatch.chdir(root)
    (root / "bt.py").write_text(RUNNER)
    days = np.arange("2019-01-01", "2023-01-01", dtype="datetime64[D]")
    price_file(root / "prices.csv", days[np.is_busday(days)])
    converted = added(root / "prices.csv", home)["path"]

    def run(name, first):
        for n, bars in ((20, first), (30, converted), (40, converted)):
            code, out, err = qwk(["run", "--study", name, "--trades", "trades.csv", "--bars", bars, "--", sys.executable, "bt.py", n, bars], home)
            assert code == 0, out + err
    return home, converted, run


def _figures(home, name, *bars):
    code, out, err = qwk(["card", "--json", "latest", "--study", name, "--capital", 10000, *bars], home)
    assert code == 0, out + err
    c = json.loads(out)
    return c["tries"]["n"], c["versions_read"]["text"], c["metrics"], {k: v for k, v in c["series"]["variants"].items() if k != "labels"}


def test_a_first_run_on_the_vendors_file_gives_the_figures_of_one_on_its_converted_copy(study):
    home, converted, run = study
    run("mixed", "prices.csv")
    run("same", converted)
    for bars in ((), ("--bars", converted)):
        mixed, same = (_figures(home, name, *bars) for name in ("mixed", "same"))
        assert mixed == same and mixed[:2] == (3, "3 of 3 versions read")
    for what in (["validate", "--method", "walk-forward"], ["snooping", "grid", "--json"]):
        a, b = (qwk([*what, "--study", name, "--capital", 10000], home) for name in ("mixed", "same"))
        assert a[0] == b[0] == 0, a[2]
        a, b = ({k: v for k, v in json.loads(x[1]).items() if "label" not in k and "best" not in k and "chosen" not in k} for x in (a, b))
        assert a == b


def test_a_vendors_file_given_as_bars_is_refused_with_the_way_out(study):
    home, _, run = study
    run("mixed", "prices.csv")
    code, _, err = qwk(["card", "--json", "latest", "--study", "mixed", "--capital", 10000, "--bars", "prices.csv"], home)
    assert code == 2 and "qwk data add prices.csv --recipe auto" in err and "Nothing was computed." in err


def test_a_version_on_another_file_is_never_valued_on_this_ones_bars(study):
    home, converted, _ = study
    lines = open("prices.csv").read().splitlines()
    open("other.csv", "w").write("\n".join([lines[0], *(x.rsplit(";", 1)[0] + ";2000" for x in lines[1:])]) + "\n")  # another file at the same level
    for n, bars in ((20, "other.csv"), (30, converted)):
        assert qwk(["run", "--study", "two", "--trades", "trades.csv", "--bars", bars, "--", sys.executable, "bt.py", n, bars], home)[0] == 0
    for bars in ((), ("--bars", converted)):
        said = _figures(home, "two", *bars)[1]
        assert "1 from closed trades only" in said and "qwk data add" in said


def test_a_file_that_holds_two_markets_is_not_guessed_at(study):
    home, _, _ = study
    code, out, err = qwk(["data", "add", "prices.csv", "--recipe", "auto", "--answer", "symbol=XYZ"], home)
    assert code == 0, out + err
    for n in (20, 30):
        assert qwk(["run", "--study", "raw", "--trades", "trades.csv", "--bars", "prices.csv", "--", sys.executable, "bt.py", n, "prices.csv"], home)[0] == 0
    code, out, err = qwk(["validate", "--study", "raw", "--method", "walk-forward", "--capital", 10000], home)
    assert code == 0 and "2 from closed trades only" in json.loads(out)["versions_read"], err


def test_where_no_version_has_bars_qwk_reads_the_comparison_says_so(study):
    home, _, _ = study
    open("prices.csv", "a").write("2023-01-02;100;101;99;100;1000\n")  # not the file that was added
    for n in (20, 30):
        assert qwk(["run", "--study", "raw", "--trades", "trades.csv", "--bars", "prices.csv", "--", sys.executable, "bt.py", n, "prices.csv"], home)[0] == 0
    code, out, err = qwk(["validate", "--study", "raw", "--method", "walk-forward", "--capital", 10000], home)
    assert code == 0, err
    said = json.loads(out)["versions_read"]
    assert "2 from closed trades only" in said and "qwk data add" in said


# ---------- a profit column that is already after costs ----------

NT = "Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission,Exchange Fee"
# MNQ is $2 a point, MES $5: +40, +10, +37.50, +12.50 and -20 before costs, on 12 contracts
ROWS = [("MNQ 12-26", "Long", 2, 20100, 20110, 40), ("MNQ 12-26", "Short", 1, 20120, 20115, 10), ("MES 12-26", "Long", 3, 6010, 6012.5, 37.5),
        ("MES 12-26", "Long", 5, 6010, 6010.5, 12.5), ("MNQ 12-26", "Short", 1, 20100, 20110, -20)]


def ninja(profit, fee=0.0, instrument=None):
    lines = [NT]
    for i, (sym, side, qty, entry, exit_, gross) in enumerate(ROWS):
        com, fees = 0.74 * qty, fee * qty
        lines.append(f"{i + 1},{instrument or sym},Sim101,{side},{qty},{entry},{exit_},10/1/2026 {i + 1}:00:00 PM,10/1/2026 {i + 1}:05:00 PM,"
                     f"{profit(gross, com, fees, i):.2f},{com:.2f},{fees:.2f}")
    return read("\n".join(lines).encode())


def net(r):
    return round(sum(t["profit"] + t["commission"] for t in r["statement"]["trades"]), 2)


def test_ninjatrader_before_costs_after_commission_or_after_all_is_one_net_result():
    before, commission, everything = ninja(lambda g, c, f, i: g, 0.5), ninja(lambda g, c, f, i: g - c, 0.5), ninja(lambda g, c, f, i: g - c - f, 0.5)
    assert [net(r) for r in (before, commission, everything)] == [65.12] * 3  # 80 less 12 contracts at 1.24
    said = ["after commission, so it is not taken off again" in " ".join(r["flags"]) for r in (before, commission, everything)]
    assert said == [False, True, True] and not any("couldn't tell" in " ".join(r["flags"]) for r in (before, commission, everything))
    assert net(ninja(lambda g, c, f, i: g)) == net(ninja(lambda g, c, f, i: g - c)) == 71.12  # no other fees: 80 less 12 at 0.74


def test_ninjatrader_says_when_it_cannot_tell():
    for r in (ninja(lambda g, c, f, i: g, instrument="XYZ 12-26"), ninja(lambda g, c, f, i: g - c if i == 0 else g)):
        assert "couldn't tell whether the Profit column is before or after commission" in " ".join(r["flags"])


CLOSED = "open time,close time,symbol,side,qty,entry price,exit price,pnl,fees\n"


@pytest.mark.parametrize("pnl, flag", [((20, -30), None), ((19, -31), "after costs, so they are not taken off again"), ((25, -35), "isn't clear")])
def test_another_brokers_closed_trades_are_told_the_same_way(pnl, flag):
    r = read((CLOSED + f"2026-03-02 09:30,2026-03-02 10:00,AAPL,buy,10,100,102,{pnl[0]},1\n"
              f"2026-03-03 09:30,2026-03-03 10:00,AAPL,sell,10,100,103,{pnl[1]},1\n").encode())
    assert net(r) == -12
    assert flag in " ".join(r["flags"]) if flag else not r["flags"]


@pytest.mark.parametrize("seed", range(20))
def test_costs_of_a_small_currency_account_come_off(seed):
    # 0.01 lots at 7 cents: a row that lost about its commission says nothing about the column
    rng = np.random.default_rng(seed)
    rows, due = [], 0.0
    for d, move in zip(np.arange("2026-01-01", "2026-03-02", dtype="datetime64[D]"), rng.normal(0, 0.0003, 60)):
        won = round(move * 1000, 2)
        due += won - 0.07
        rows.append(f"{d} 09:30,{d} 10:00,EURUSD,buy,0.01,1.08000,{1.08 + move:.5f},{won},0.07")
    r = read((CLOSED + "\n".join(rows) + "\n").encode())
    assert net(r) == pytest.approx(due, abs=0.005) and "isn't clear" in " ".join(r["flags"])


def test_one_row_that_fits_doesnt_speak_for_a_file():
    rows = [(100, 102, 19), *((100, 102, 25 + i) for i in range(4))]
    r = read((CLOSED + "".join(f"2026-03-0{i + 2} 09:30,2026-03-0{i + 2} 10:00,AAPL,buy,10,{a},{b},{p},1\n" for i, (a, b, p) in enumerate(rows))).encode())
    assert "isn't clear" in " ".join(r["flags"]) and net(r) == 19 + 25 + 26 + 27 + 28 - 5


# ---------- missing days, holidays, currency, licence ----------

@pytest.fixture(scope="module")
def xetra():
    return cal.trading_days("XETR", "2015-01-01", "2023-12-29")


def test_a_complete_german_file_is_not_partial_and_its_missing_days_are_only_checked_against_an_exchange(tmp_path, xetra):
    m = added(price_file(tmp_path / "share.csv", xetra), tmp_path / "home")
    assert m["coverage"] == "complete" and "warnings" not in m["report"]  # Christmas 2018 is six days without a bar
    code, out, _ = qwk(["data", "quality", m["ds_id"], "--lab", tmp_path], tmp_path / "home")
    assert code == 2 and "clean" not in out and "not checked: missing_days" in out and "--venue XETR" in out
    code, out, _ = qwk(["data", "quality", m["ds_id"], "--venue", "XETR", "--lab", tmp_path], tmp_path / "home")
    assert code == 0 and out.startswith("ABC 1d: clean"), out


@pytest.mark.parametrize("gone", [slice(700, 707), slice(700, 1400, 100)], ids=["seven in a row", "seven single days"])
def test_seven_missing_trading_days_are_found(tmp_path, xetra, gone):
    keep = np.ones(len(xetra), dtype=bool)
    keep[gone] = False
    m = added(price_file(tmp_path / "etf.csv", xetra[keep]), tmp_path / "home")
    in_a_row = gone.step is None
    assert m["coverage"] == ("partial" if in_a_row else "complete")
    code, out, _ = qwk(["data", "quality", m["ds_id"], "--lab", tmp_path], tmp_path / "home")
    assert code == (1 if in_a_row else 2) and "clean" not in out
    code, out, _ = qwk(["data", "quality", m["ds_id"], "--venue", "XETR", "--lab", tmp_path], tmp_path / "home")
    assert code == 1 and "missing_days 7" in out
    r = dataaudit.audit(m["path"], "XETR")
    assert r["trading_days"]["longest"][0] == (f"{xetra[700]} to {xetra[706]} (7 days)" if in_a_row else str(xetra[700]))


def test_a_missing_day_of_minute_bars_is_found(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    days = [d for d in cal.trading_days("XNYS", "2024-03-20", "2024-04-05") if str(d) != "2024-04-02"]  # Good Friday, 29 March, is no trading day
    ts = np.concatenate([(d.astype("datetime64[m]") + np.arange(840, 1140).astype("timedelta64[m]")).astype("datetime64[ns]").astype(np.int64) for d in days])
    one = np.full(len(ts), 10.0)
    pq.write_table(pa.table({"ts": ts, "open": one, "high": one, "low": one, "close": one, "volume": one}), tmp_path / "m.parquet")
    r = dataaudit.audit(tmp_path / "m.parquet", "XNYS")
    assert r["findings"] == {"missing_days": 1} and r["trading_days"]["longest"] == ["2024-04-02"]


@pytest.mark.parametrize("venue,gone", [("XASX", ["2024-01-17", "2024-07-17"]), ("XNZE", ["2024-07-17"]), ("XTKS", ["2024-01-17"])])
def test_a_missing_day_is_read_on_the_exchanges_own_clock(tmp_path, venue, gone):
    import exchange_calendars as xc
    import pyarrow as pa
    import pyarrow.parquet as pq
    times = xc.get_calendar(venue, start="2023-12-01", end="2025-02-01").schedule.loc["2024-01-01":"2024-12-31"]
    ts = np.concatenate([np.arange(a.value, b.value, 3600 * 10**9) for d, a, b in zip(times.index, times["open"], times["close"]) if str(d.date()) not in gone])
    one = np.full(len(ts), 10.0)
    pq.write_table(pa.table({"ts": ts, "open": one, "high": one, "low": one, "close": one, "volume": one}), tmp_path / "h.parquet")
    r = dataaudit.audit(tmp_path / "h.parquet", venue)
    assert r["trading_days"]["missing"] == len(gone) and set(r["trading_days"]["longest"]) == set(gone)


def test_an_exchange_named_later_counts_from_then_on(tmp_path, xetra):
    home, f = tmp_path / "home", price_file(tmp_path / "share.csv", np.delete(xetra, slice(700, 1400, 100)))
    first = added(f, home)
    assert first["coverage"] == "complete"
    again = added(f, home, "--answer", "venue=XETR")
    assert not again["created"] and again["coverage"] == "partial" and "7 trading day(s) of the XETR calendar have no bar" in again["report"]["warnings"][0]
    for _ in range(2):
        code, out, _ = qwk(["data", "quality", first["ds_id"], "--lab", tmp_path], home)
        assert code == 1 and "missing_days 7" in out and "Not checked: missing_days" not in out
        assert added(f, home)["venue"] == "XETR"  # added a third time with nothing said: what was said stays


def test_a_named_exchange_whose_calendar_starts_later_isnt_asked_for_again(tmp_path):
    days = np.arange("1950-01-02", "1951-01-01", dtype="datetime64[D]")
    m = added(price_file(tmp_path / "old.csv", days[np.is_busday(days)]), tmp_path / "home")
    _, out, _ = qwk(["data", "quality", m["ds_id"], "--venue", "XHKG", "--lab", tmp_path], tmp_path / "home")
    assert "the calendar of XHKG doesn't hold all the days from 1950-01-02" in out and "name the exchange" not in out


def test_what_is_said_when_a_file_is_added_again_counts(tmp_path, xetra):
    home, f = tmp_path / "home", price_file(tmp_path / "share.csv", xetra[:300])
    first = added(f, home)
    said = qwk(["data", "describe", first["ds_id"]], home)[1]
    assert first["declared"]["price_units"] == "units" and "currency: not stated" in said and "given with" not in said
    again = added(f, home, "--answer", "currency=eur", "--licence", "stooq")
    assert (again["ds_id"], again["version"], again["created"]) == (first["ds_id"], first["version"], False)
    said = qwk(["data", "describe", first["ds_id"]], home)[1]
    assert "currency: EUR" in said and "licence row: Stooq" in said and "(given with --licence)" in said
    added(f, home)  # added a third time with nothing said: what was said stays
    assert qwk(["data", "describe", first["ds_id"]], home)[1] == said


def test_a_new_study_says_that_its_files_are_empty(tmp_path):
    code, out, _ = qwk(["study", "new", "x", "--lab", tmp_path], tmp_path / "home")
    d = tmp_path / "research" / "x"
    assert code == 0 and "They are empty" in out and not (d / "versions.log").exists()
    assert all("Not filled in yet" in (d / f).read_text() for f in ("question.md", "kill.md")) and "no code here yet" in (d / "study.py").read_text()


# ---------- news ----------

def test_trades_before_the_releases_on_file_are_not_called_clear(tmp_path):
    f = tmp_path / "report.csv"
    f.write_text("Open time,Close time,Symbol,Type,Volume,Open price,Close price,Profit\n"
                 "2024-06-07 15:29:00,2024-06-07 15:40:00,EURUSD,buy,1,1.08,1.07,-1000\n", encoding="utf-8")
    ask = ["news-window", f, "--statement-zone", "Europe/Athens", "--minutes-before", 5, "--minutes-after", 30]
    code, out, _ = qwk(ask, tmp_path)
    got = json.loads(out)
    assert code != 0 and got["checked"] is False and "trades_near_a_release" not in got
    assert "2024-06-07" in got["text"] and "FOMC: 2026-01-28" in got["text"] and "--calendar" in got["text"]
    cal_ = tmp_path / "cal.csv"
    cal_.write_text("at,agency,event,source_url,date_read\n2024-06-07T08:30:00-04:00,BLS,Employment Situation,https://www.bls.gov/x,2026-12-24\n", encoding="utf-8")
    code, out, _ = qwk([*ask, "--calendar", cal_], tmp_path)
    assert code == 0 and json.loads(out)["trades_near_a_release"] == 1


def test_trades_partly_before_the_releases_on_file_say_so():
    from quantwright import newswindow
    trades = [{"openTime": f"{d} 10:00:00", "closeTime": f"{d} 11:00:00"} for d in ("2026-03-02", "2026-11-09")]
    got = newswindow.check({"format": None, "statement": {"trades": trades}}, newswindow.read_calendar(newswindow.BUNDLED), 5, 30, zone="UTC",
                           offset_minutes=None, window_source="s")
    assert got["checked"] and got["trades_not_covered"] == {"BLS": 1} and "1 of 2 for BLS" in got["text"]


def test_a_hole_inside_the_releases_on_file_is_not_called_clear():
    import datetime as dt
    from quantwright import newswindow
    calendar = [{"at": dt.datetime(y, 6, 6, 12, 30, tzinfo=dt.timezone.utc), "agency": "BLS", "event": "Employment Situation", "source_url": "https://x", "date_read": "x"}
                for y in (2024, 2026)]

    def ask(*days):
        trades = [{"openTime": f"{d} 12:31:00", "closeTime": f"{d} 12:40:00"} for d in days]
        return newswindow.check({"format": None, "statement": {"trades": trades}}, calendar, 5, 30, zone="UTC", offset_minutes=None, window_source="s")
    assert ask("2025-06-06")["checked"] is False and "BLS: 2024-06-06 to 2024-06-06, 2026-06-06 to 2026-06-06" in ask("2025-06-06")["text"]
    both = ask("2025-06-06", "2026-06-06")
    assert both["checked"] and both["trades_near_a_release"] == 1 and both["trades_not_covered"] == {"BLS": 1}


# ---------- German column names ----------

def test_a_german_price_file_is_read_with_its_own_column_names(tmp_path):
    days = cal.trading_days("XETR", "2024-01-02", "2024-03-28")
    rows = [f"{str(d)[8:]}.{str(d)[5:7]}.{str(d)[:4]};{100 + i},10;{101 + i},20;{99 + i},30;{100 + i},50;{1000 + i};{(1000 + i) * 100}" for i, d in enumerate(days)]
    f = tmp_path / "aktie.csv"
    f.write_text("Datum;Erster;Hoch;Tief;Schlusskurs;Stücke;Volumen\n" + "\n".join(rows) + "\n", encoding="utf-8")
    doc = added(f, tmp_path, "--answer", "currency=EUR")
    import pyarrow.parquet as pq
    first = pq.read_table(doc["path"] if "path" in doc else doc["bars"]).to_pylist()[0]
    assert (str(first["session_date"]), first["open"], first["high"], first["low"], first["close"], first["volume"]) == ("2024-01-02", 100.1, 101.2, 99.3, 100.5, 1000)


# ---------- a file with holes, and a clock that names no zone ----------

def five_minutes(path, days, late=()):
    rows = []
    for d in days:
        for i in range(78):
            t = np.datetime64(f"{d}T09:30") + np.timedelta64(5 * i + (60 if str(d) in late else 0), "m")
            rows.append([str(t).replace("T", " "), 100, 101, 99, 100.5, 1000])
    return rows


def write(path, rows):
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows([["datetime", "open", "high", "low", "close", "volume"], *rows])
    return path


def test_adding_a_file_says_what_to_look_at(tmp_path):
    rows = five_minutes(None, cal.trading_days("XNYS", "2024-04-01", "2024-04-12"))
    rows[200][3] = 0
    f = write(tmp_path / "a.csv", rows[:400] + rows[425:])
    ask = ["data", "add", f, "--recipe", "auto", "--answer", "symbol=ABC", "--answer", "venue=XNYS", "--answer", "tz=America/New_York"]
    code, out, _ = qwk(ask, tmp_path)
    assert code == 0 and "to look at: gaps 1, zero or negative 1. `qwk data-audit" in out
    assert "gaps 1" in json.loads(qwk([*ask, "--json"], tmp_path)[1])["to_look_at"]


def test_the_clock_of_a_file_that_names_no_zone_is_measured_against_new_york(tmp_path):
    days = [str(d) for d in cal.trading_days("XNYS", "2024-02-26", "2024-04-12")]
    late = {d for d in days if "2024-03-11" <= d <= "2024-03-28"}
    f, fixed = write(tmp_path / "a.csv", five_minutes(None, days, late)), tmp_path / "fixed.csv"
    code, out, err = qwk(["session-align", f, "--venue", "XNYS", "--write-aligned", fixed], tmp_path)
    assert "read as New York time" in out and "+0 h to -1 h between 2024-03-08 and 2024-03-11" in out, out + err
    code, out, _ = qwk(["session-align", fixed, "--venue", "XNYS"], tmp_path)
    assert code == 0 and "The clock fits as it is." in out and "New York time" not in out


# ---------- small commands, tried one by one ----------

def trade_list(path, rows):
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *rows])
    return path


def test_slices_of_dated_trades_keep_their_weekday(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mondays = np.arange("2012-04-09", "2013-12-30", 7, dtype="datetime64[D]")  # the days from Monday 9 April 2012 on
    f = trade_list("t.csv", [(d, d + 1, "long", 1, 100, 101 + i % 3) for i, d in enumerate(mondays)])
    code, out, err = qwk(["slices", "--trades", f, "--permutations", 10], tmp_path)
    assert code == 0, err
    weekday, hour = json.loads(out)
    assert [r["slice"] for r in weekday["rows"]] == ["Mon"] and hour["rows"] == [] and "no times" in hour["note"]
    f = trade_list("u.csv", [(f"{d}T14:30:00Z", f"{d}T15:30:00Z", "long", 1, 100, 101 + i % 3) for i, d in enumerate(mondays[:20])])
    weekday, hour = json.loads(qwk(["slices", "--trades", f, "--permutations", 10], tmp_path)[1])
    assert [r["slice"] for r in weekday["rows"]] == ["Mon"] and {r["slice"] for r in hour["rows"]} == {"10"}


def test_verify_of_nothing_is_never_a_pass(tmp_path):
    for path in (tmp_path / "gone", tmp_path):
        code, out, err = qwk(["verify", path], tmp_path)
        assert code == 2 and "Nothing was checked." in err and "No edit found" not in out


def test_a_bundle_is_known_by_what_it_is_not_by_its_ending(tmp_path):
    import zipfile
    with zipfile.ZipFile(tmp_path / "name", "w") as z:
        z.writestr("bundle.json", "{}")
    code, out, err = qwk(["verify", tmp_path / "name"], tmp_path)
    assert code != 0 and out + err == "".join(qwk(["verify", (tmp_path / "name").rename(tmp_path / "name.zip")], tmp_path)[1:]).replace("name.zip", "name")


@pytest.mark.parametrize("last,said,not_said", [("2026-03-06", "Only one week found", "more than a week"), ("2026-05-29", "from 2026-03-02 to 2026-05-29", "This week")])
def test_a_statement_of_months_is_not_called_a_week(tmp_path, last, said, not_said):
    f = tmp_path / "s.csv"
    days = np.arange("2026-03-02", np.datetime64(last) + 1, dtype="datetime64[D]")
    days = days[np.is_busday(days)]
    f.write_text(CLOSED + "".join(f"{d} 09:{m} ,{d} 10:{m},AAPL,buy,10,100,{100 + i % 3 - 1},{(i % 3 - 1) * 10},0\n".replace(" ,", ",") for i, d in enumerate(days) for m in range(10, 17)))
    doc = json.loads(qwk(["statement", f, "--json"], tmp_path)[1])
    both = f"{doc['change_text']} {doc['band']['text']}"
    assert said in both and not_said not in both and "leaks" not in both and doc["band"]["kind"] == "drawn"


def test_splits_alone_dont_count_the_dividends_as_applied(tmp_path):
    days = cal.trading_days("XNYS", "2024-01-02", "2024-06-28")
    m = added(price_file(tmp_path / "a.csv", days), tmp_path)
    (tmp_path / "acts.csv").write_text("ex_date,type,ratio,amount\n2024-03-01,split,2,\n2024-04-01,dividend,,0.5\n")
    said = {mode: qwk(["data", "adjust", m["ds_id"], "--actions", tmp_path / "acts.csv", "--mode", mode], tmp_path) for mode in ("splits", "total")}
    assert "1 action(s) applied; 1 dividend(s) left out by --mode splits" in said["splits"][1], said
    assert "2 action(s) applied" in said["total"][1] and "left out" not in said["total"][1]


def test_the_breach_day_is_the_same_in_words_and_in_json(tmp_path):
    account = {"accountSize": 80000, "profitTargetPct": 0.08, "maxDailyLossPct": 0.04, "maxTrailingLossPct": 0.08, "minTradingDays": 4, "drawdownType": "static",
               "dailyLossFrom": {"from": "balance"}}
    f = tmp_path / "days.json"
    f.write_text(json.dumps({"profile": account, "days": [[100], [-10**6]]}))
    v = json.loads(qwk(["prop-rules-sim", f, "--json"], tmp_path)[1])["result"]["violations"][0]
    assert (v["day"], v["day_number"]) == (1, 2) and "- day 2:" in qwk(["prop-rules-sim", f], tmp_path)[1]


def test_a_time_with_its_offset_is_read_without_a_warning(recwarn):
    from quantwright.util import utc_ns
    due = int(np.datetime64("2024-03-01T14:30:00", "ns").astype(np.int64))
    for s in ("2024-03-01T14:30:00Z", "2024-03-01 14:30:00", "2024-03-01T09:30:00-05:00", "2024-03-01 14:30:00+00:00", "2024-03-01T20:00:00+0530", "2024-03-01 15:30:00+01"):
        assert utc_ns(s) == due
    assert utc_ns("2024-03-01") == due - 145 * 6 * 60 * 10**9 and utc_ns("2024-03-01T14:30:00.000000001+00:00") == due + 1
    assert not recwarn.list


def test_a_key_is_only_typed_in_a_terminal(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code, _, err = qwk(["data", "connect", "databento"], tmp_path)
    assert code == 2 and "in your own terminal" in err
