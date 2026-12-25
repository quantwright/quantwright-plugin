# SPDX-License-Identifier: MIT
"""NinjaTrader's bar files and HistData's have one shape. NinjaTrader writes each bar's end; HistData's times look like bar starts, on
UTC-5 all year. The import never picks one without saying so and how to choose the other, and it stops for no new reason."""
from __future__ import annotations

import io
import json

import pytest

from quantwright import cli
from quantwright.data import catalog, convert, recipes

import recipe_fixtures as F

NS = F.NS
ANSWERS = {"tz": "UTC-5", "venue": "unknown"}


def fx(folder, name, ends: bool):
    """One set of minute bars, written with each bar's start or its end, in HistData's clock (no summer time)."""
    a = F.es_bars(seed=21)
    lines = [f"{F.wall(int(t) + (60 * NS if ends else 0), 'UTC-5'):%Y%m%d %H%M%S};" +
             ";".join(F.px(a[k][i]) for k in ("open", "high", "low", "close")) + ";0" for i, t in enumerate(a["ts"])]
    p = folder / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p, {**a, "volume": a["volume"] * 0}


def add(path, home, **answers):
    m = convert.add(recipe="auto", out_dir=path, home=home, answers={**ANSWERS, **answers})
    return m["symbol"], m["data_root"], " ".join(m["recipe_run"]["decided"]["notes"])


def root(truth, symbol):
    return catalog.data_root(truth, symbol)[0]


def test_a_histdata_file_by_its_own_name_is_read_from_bar_starts_and_says_so(tmp_path):
    p, truth = fx(tmp_path, "DAT_NT_EURUSD_M1_202403.csv", ends=False)
    symbol, got, notes = add(p, tmp_path / "h")
    assert (symbol, got) == ("EURUSD", root(truth, "EURUSD"))
    assert "start of its bar" in notes and "--answer stamp=close" in notes and "example month begins" in notes


@pytest.mark.parametrize("ends", [False, True])
def test_a_file_that_could_be_either_says_the_reading_and_the_other_choice(tmp_path, ends):
    p, truth = fx(tmp_path, "EURUSD.txt", ends)
    _, got, notes = add(p, tmp_path / "h")
    assert (got == root(truth, "EURUSD")) is ends  # read as NinjaTrader's, as before
    assert "end of its bar" in notes and "HistData" in notes and "--answer stamp=open" in notes and "example month begins" in notes
    _, got, notes = add(p, tmp_path / "h2", stamp="close" if ends else "open")
    assert got == root(truth, "EURUSD") and "HistData" not in notes


def test_a_question_that_stops_the_import_anyway_asks_for_the_bar_time_too(tmp_path):
    p, _ = fx(tmp_path, "EURUSD.txt", ends=False)
    out = io.StringIO()
    code = cli.main(["data", "add", "--recipe", "auto", str(p), "--answer", "venue=unknown"], cli.Deps(out=out, err=io.StringIO(), home=tmp_path / "h"))
    asked = json.loads(out.getvalue())["questions"]
    assert code == 2 and [q["key"] for q in asked] == ["tz", "stamp"] and asked[1]["choices"] == ["open", "close"]
    assert "UTC-5" in asked[0]["question"]


def test_a_ninjatrader_export_whose_sessions_show_the_bar_ends_reads_as_before_with_no_note(tmp_path):
    p, truth, symbol = F.ninjatrader_bars(tmp_path, "plain")
    m = convert.add(recipe="auto", out_dir=p, home=tmp_path / "h", answers={})
    d = m["recipe_run"]["decided"]
    assert m["data_root"] == root(truth, symbol) and d["stamp_in_file"] == "close" and "HistData" not in " ".join(d["notes"])


def test_the_symbol_in_a_histdata_name():
    assert recipes._symbol_from_name("DAT_ASCII_EURUSD_M1_2012.csv") == "EURUSD"
    assert recipes._symbol_from_name("DAT_1min.csv") == "DAT"
