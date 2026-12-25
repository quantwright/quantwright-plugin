# SPDX-License-Identifier: MIT
"""The independent review of KA, imports: one number format per file, AM and PM, zones the file writes itself, and answers
that do something. Synthetic bars only."""
from __future__ import annotations

import datetime as dt

import pytest

import ka_fixtures as ka
from quantwright.data import contract, recipes

HEAD = ["Date", "Open", "High", "Low", "Close", "Volume"]


def daily(tmp_path, rows, sep=",", name="ABC_daily.csv", head=HEAD):
    p = tmp_path / name
    p.write_text("\n".join([sep.join(head)] + [sep.join(r) for r in rows]) + "\n", encoding="utf-8")
    return p


def build(path, tmp_path, recipe="auto", **answers):
    out = tmp_path / "out"
    decided = recipes.build(path, recipe, answers, out)
    return decided, contract.read_table(out / "bars.parquet")


def days(n):
    return ka.weekdays("2024-01-02", n)


def test_a_price_answer_of_cents_divides_by_100(tmp_path):
    p = daily(tmp_path, [[d, "15000", "15100", "14900", "15050", "10"] for d in days(5)])
    d, t = build(p, tmp_path, price_units="cents")
    assert t.column("close").to_pylist()[0] == 150.5 and any("cents" in n for n in d["notes"])
    d, t = build(p, tmp_path, price_units="dollars")
    assert t.column("close").to_pylist()[0] == 15050
    d, t = build(p, tmp_path, price_units="pesos")
    assert t.column("close").to_pylist()[0] == 15050 and any("'pesos'" in n and "cents or dollars" in n for n in d["notes"])


def test_an_answer_nobody_asked_for_is_named(tmp_path):
    p = daily(tmp_path, [[d, "150", "151", "149", "150.5", "10"] for d in days(5)])
    code, out = ka.cli_run(["data", "add", str(p), "--recipe", "auto", "--answer", "price_unit=cents", "--answer", "zone=UTC"], tmp_path)
    assert "price_unit" in out and "zone" in out and "price_units" in out


@pytest.mark.parametrize("sep,rows,close,volume", [
    (";", ["4.512,25", "4.521,00", "4.500,00", "4.521", "12.500"], 4521.0, 12500.0),  # 4.521 beside 4.512,25: thousands
    ("\t", ["45.25", "45.50", "45.00", "45.10", "1,200"], 45.10, 1200.0),
    (";", ["1,0921", "1,0930", "1,0910", "1,0925", "3"], 1.0925, 3.0),
    (",", ["151.234", "151.300", "151.100", "151.250", "0"], 151.25, 0.0),
])
def test_one_number_format_for_the_whole_file(tmp_path, sep, rows, close, volume):
    d, t = build(daily(tmp_path, [[x, *rows] for x in days(5)], sep), tmp_path)
    assert t.column("close").to_pylist()[0] == close and t.column("volume").to_pylist()[0] == volume


def test_a_format_the_file_cannot_settle_is_asked_and_the_answer_is_used(tmp_path):
    p = daily(tmp_path, [[x, "4.512", "4.530", "4.500", "4.521", "12.500"] for x in days(5)], ";")
    with pytest.raises(recipes.Questions) as q:
        build(p, tmp_path)
    assert [x["key"] for x in q.value.questions] == ["decimal_mark"] and "4.512" in q.value.questions[0]["question"]
    assert build(p, tmp_path, decimal_mark="comma")[1].column("close").to_pylist()[0] == 4521
    assert build(p, tmp_path, decimal_mark="point")[1].column("close").to_pylist()[0] == 4.521


def minutes(tmp_path, stamp, name="XYZ_1min.csv", head=("timestamp", "open", "high", "low", "close", "volume")):
    """Five days of the hour from 13:00 to 14:00 New York."""
    lines, truth = [",".join(head)], []
    for d in range(4, 9):
        for m in range(60):
            t = dt.datetime(2024, 3, d, 18, m, tzinfo=dt.timezone.utc)
            truth.append(int(t.timestamp()) * 10**9)
            lines.append(stamp(t) + ",150.25,150.5,150,150.25,10")
    p = tmp_path / name
    p.write_text("\n".join(lines) + "\n")
    return p, truth


def test_pm_is_afternoon(tmp_path):
    ny = dt.timedelta(hours=-5)
    p, truth = minutes(tmp_path, lambda t: (t + ny).strftime("%m/%d/%Y %I:%M:%S %p"))
    d, t = build(p, tmp_path, venue="XNYS", tz="America/New_York", stamp="open", date_order="month-first")
    assert t.column("ts").to_pylist() == truth


@pytest.mark.parametrize("stamp", [lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                   lambda t: (t - dt.timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S") + "-05:00",
                                   lambda t: (t + dt.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S.000 GMT+0200")])
def test_a_file_that_writes_its_own_zone_is_not_asked_for_one(tmp_path, stamp):
    p, truth = minutes(tmp_path, stamp)
    d, t = build(p, tmp_path)
    assert t.column("ts").to_pylist() == truth and d["tz"] == "UTC"
    d, t = build(p, tmp_path, tz="Asia/Tokyo")
    assert t.column("ts").to_pylist() == truth and any("Asia/Tokyo" in n and "not used" in n for n in d["notes"])


def test_daily_bars_with_an_offset_keep_their_own_date(tmp_path):
    p = daily(tmp_path, [[f"{x} 00:00:00-05:00", "150", "151", "149", "150.5", "10"] for x in days(5)])
    assert [str(x) for x in build(p, tmp_path)[1].column("session_date").to_pylist()] == days(5)


def test_a_wrong_date_order_is_put_right_by_the_dates(tmp_path):
    rows = [[f"{d[8:]}/{d[5:7]}/{d[:4]}", "150", "151", "149", "150.5", "10"] for d in days(20)]
    d, t = build(daily(tmp_path, rows), tmp_path, date_order="month-first")
    assert [str(x) for x in t.column("session_date").to_pylist()] == days(20) and any("day first" in n for n in d["notes"])
    d, t = build(daily(tmp_path, [r for r in rows], name="ABC_kibot.txt", head=HEAD), tmp_path, recipe="kibot")
    assert [str(x) for x in t.column("session_date").to_pylist()] == days(20)


@pytest.mark.parametrize("bad", [["31/01/2024", "01/31/2024"], ["2024-02-30", "2024-03-01"]])
def test_dates_that_cannot_be_read_get_one_line(tmp_path, bad):
    p = daily(tmp_path, [[x, "150", "151", "149", "150.5", "10"] for x in bad])
    with pytest.raises(recipes.Refused):
        build(p, tmp_path)


def test_a_firstrate_file_named_adjusted_says_so(tmp_path):
    rows = [[f"{x} 00:00:00", "150", "151", "149", "150.5", "10"] for x in days(5)]
    said = lambda name: " ".join(build(daily(tmp_path, rows, name=name), tmp_path, recipe="firstrate")[0]["notes"])  # noqa: E731
    assert "its name says the prices are adjusted" in said("AAPL_full_1day_adjsplitdiv.txt")
    assert "which" in said("AAPL_full_1day.txt") and "adjusted" in said("AAPL_full_1day.txt")
    assert "adjusted" not in said("AAPL_full_1day_UNADJUSTED.txt")


def test_what_was_decided_is_printed_by_the_command(tmp_path):
    p = daily(tmp_path, [[d, "15000", "15100", "14900", "15050", "10"] for d in days(5)])
    code, out = ka.cli_run(["data", "add", str(p), "--recipe", "auto", "--answer", "price_units=cents"], tmp_path)
    assert code == 0 and "divided by 100" in out
