# SPDX-License-Identifier: MIT
"""Second review of KA, imports: every ordinary file comes in with its own numbers and times, and is asked only what it can't
settle. Times without colons, zone names that start with A, and one decimal mark per column when columns disagree."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

import ka_fixtures as ka
from ordinary_imports import FILES
from quantwright import card
from quantwright.data import cells, contract, recipes
from quantwright.util import Refused
from test_ka12_review_trade_lists import read, row


def build(tmp_path, name, text, **answers):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return recipes.build(p, "auto", answers, tmp_path / "out"), contract.read_table(tmp_path / "out" / "bars.parquet")


@pytest.mark.parametrize("name", sorted(FILES))
def test_an_ordinary_file_comes_in_with_its_own_bars(tmp_path, name):
    text, answers, bars, clock = FILES[name]
    if "decimal_mark" in answers:  # what the file can't settle is asked, not refused
        with pytest.raises(recipes.Questions) as q:
            build(tmp_path, name, text, **{k: v for k, v in answers.items() if k != "decimal_mark"})
        assert [x["key"] for x in q.value.questions] == ["decimal_mark"]
    _, t = build(tmp_path, name, text, **{"symbol": "X", **answers})
    for i, k in enumerate(("open", "high", "low", "close", "volume")):
        assert np.allclose(t.column(k).to_pylist(), [b[i + 1] for b in bars], rtol=1e-12), k
    if clock is None:
        assert t.column("session_date").to_pylist() == [b[0].date() for b in bars]
    else:
        wall = np.array([np.datetime64(b[0], "ns") for b in bars]).astype(np.int64)
        assert t.column("ts").to_pylist() == recipes._wall_to_utc(wall, clock).tolist()


@pytest.mark.parametrize("text,want", [
    ("930", (9, 30, 0, None, None)), ("0930", (9, 30, 0, None, None)), ("93000", (9, 30, 0, None, None)),
    ("093000", (9, 30, 0, None, None)), ("1530", (15, 30, 0, None, None)), ("9:30", (9, 30, 0, None, None)),
    ("9:30 a.m.", (9, 30, 0, None, None)), ("12:30:00 AM", (0, 30, 0, None, None)), ("9 PM", (21, 0, 0, None, None)),
    ("9:30:00.123 PM", (21, 30, 0, None, None)), ("12:30:00 America/New_York", (12, 30, 0, None, "America/New_York")),
    ("13:30:00 America/New_York", (13, 30, 0, None, "America/New_York")), ("09:30 Asia/Tokyo", (9, 30, 0, None, "Asia/Tokyo")),
    ("09:30 AEST", (9, 30, 0, None, "AEST")), ("09:30 AMT", (9, 30, 0, None, "AMT")),
    ("09:30 America/Argentina/Buenos_Aires", (9, 30, 0, None, "America/Argentina/Buenos_Aires")),
    ("09:30:00 GMT+2", (9, 30, 0, 7200, None)), ("09:30:00 GMT+0200 (CEST)", (9, 30, 0, 7200, None)),
    ("09:30 UTC-5", (9, 30, 0, -18000, None)), ("09:30:00+05:30", (9, 30, 0, 19800, None)),
    ("9", None), ("25:00", None), ("961", None), ("9:30 lunch time", None),
])
def test_a_time_of_day(text, want):
    assert cells.clock(text) == want


def test_a_zone_the_file_names_in_full_is_used_and_said(tmp_path):
    text, _, _, _ = FILES["TM_zone_tokyo.csv"]
    d, _ = build(tmp_path, "TM.csv", text)
    assert d["tz"] == "Asia/Tokyo" and any("Asia/Tokyo" in e and "named in the file" in e for e in d["evidence"])


def test_columns_that_disagree_keep_their_own_mark_whatever_is_answered(tmp_path):
    text, answers, bars, _ = FILES["ETH_eu_volume_with_point.csv"]
    for mark in ("comma", "point"):
        d, t = build(tmp_path, "ETH.csv", text, **answers, decimal_mark=mark)
        assert t.column("volume").to_pylist()[0] == pytest.approx(bars[0][5]) and t.column("open").to_pylist()[0] == bars[0][1]


def test_a_volume_that_is_not_a_number_is_counted(tmp_path):
    text, answers, bars, _ = FILES["SAP_eu_excel.csv"]
    lines = text.splitlines()
    lines[1] = lines[1].rsplit(";", 1)[0] + ";45,3K"
    lines[2] = lines[2].rsplit(";", 1)[0] + ";"
    d, t = build(tmp_path, "SAP.csv", "\n".join(lines) + "\n", **answers)
    assert t.column("volume").to_pylist()[:3] == [0, 0, bars[2][5]]
    assert "2 bar(s) have no volume qwk can read (the first says '45,3K'): stored as 0" in d["notes"]
    d, _ = build(tmp_path, "SAP2.csv", text, **answers)
    assert not any("no volume" in n for n in d["notes"])


def test_a_trade_list_with_thousands_separators(tmp_path):
    """A trade list is comma-separated, so the point is its decimal mark unless a cell proves otherwise."""
    tr = read(tmp_path, row(qty="1,100", ep="100", xp="101"))
    assert tr["qty"].tolist() == [1100] and any("1,100" in n and "thousand" in n for n in tr.notes)
    tr = read(tmp_path, row(qty=1, ep="65,000", xp="65,100"))
    assert tr["entry_price"].tolist() == [65000] and tr["exit_price"].tolist() == [65100]
    tr = read(tmp_path, row(qty="0.25", ep="65.000,50", xp="65.100"))  # the prices prove a comma, the quantity a point
    assert tr["qty"].tolist() == [0.25] and tr["entry_price"].tolist() == [65000.5] and tr["exit_price"].tolist() == [65100]
    tr = read(tmp_path, row(ep="100.5", xp="101.25"))
    assert not any("thousand" in n for n in tr.notes)


@pytest.mark.parametrize("a,b,hour", [("2024-03-14 09:30 GMT+2", "2024-03-18 16:00 GMT+2", 7), ("2024-03-14 09:30 UTC", "2024-03-18 16:00 UTC", 9),
                                      ("3/14/2024 9:30:00 AM", "3/15/2024 4:00:00 PM", 9)])
def test_times_of_a_trade_list_with_a_zone(tmp_path, a, b, hour):
    tr = read(tmp_path, row(a=a, b=b))
    assert dt.datetime.fromtimestamp(tr["entry_ts"][0] // 10**9, dt.timezone.utc) == dt.datetime(2024, 3, 14, hour, 30, tzinfo=dt.timezone.utc)
