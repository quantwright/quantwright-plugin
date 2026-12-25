# SPDX-License-Identifier: MIT
"""Item 9: Kibot's and FirstRate Data's files are read by the free kit (they were a separate converter). Synthetic bars only."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k4b"))
import recipe_fixtures as F  # noqa: E402
from quantwright.data import catalog, convert, recipes  # noqa: E402
from quantwright.util import Refused  # noqa: E402


def _file(tmp: Path, vendor: str, clock: str = "America/New_York", junk: bool = False, name: str = "ES"):
    a = F.es_bars(start="2024-03-05", end="2024-03-12", seed=91)  # crosses the 10 March clock change
    lines = []
    for i, t in enumerate(a["ts"]):
        w = F.wall(int(t), clock)
        stamp = f"{w:%m/%d/%Y},{w:%H:%M}" if vendor == "kibot" else f"{w:%Y-%m-%d %H:%M:%S}"
        lines.append(stamp + "," + ",".join(F.px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])}")
    if junk:
        lines.insert(10, "this line is not a bar")
    p = tmp / f"{name}_{vendor}.txt"
    p.write_text("\n".join(lines) + "\n")
    return p, a


@pytest.mark.parametrize("vendor", ["kibot", "firstrate"])
def test_a_named_vendor_file_gives_the_true_bars_and_its_licence_row(tmp_path, vendor):
    p, truth = _file(tmp_path, vendor, junk=True)
    m = convert.add(recipe=vendor, input_file=p, home=tmp_path / "home")
    assert m["data_root"] == catalog.data_root(truth, "ES")[0]
    assert m["licence_row"] == vendor
    assert any("1 line(s) with no close price left out" in n for n in m["recipe_run"]["decided"]["notes"])


@pytest.mark.parametrize("vendor", ["kibot", "firstrate"])
def test_auto_reads_the_same_bars_but_never_guesses_whose_file_it_is(tmp_path, vendor):
    p, truth = _file(tmp_path, vendor)
    m = convert.add(recipe="auto", input_file=p, home=tmp_path / "home")
    assert m["data_root"] == catalog.data_root(truth, "ES")[0]
    assert m["licence_row"] == "unknown" and m["recipe"] == "generic"
    assert any("--recipe kibot" in n for n in m["recipe_run"]["decided"]["notes"])


def test_auto_asks_for_the_date_order_when_no_date_settles_it(tmp_path):
    p = tmp_path / "ES_mar.txt"
    p.write_text("".join(f"03/05/2024,09:{30 + i:02d},5000.25,5000.5,5000,5000.25,12\n" for i in range(5)))
    with pytest.raises(recipes.Questions) as q:
        convert.add(recipe="auto", input_file=p, home=tmp_path / "home")
    assert [x["key"] for x in q.value.questions] == ["date_order"]


@pytest.mark.parametrize("vendor", ["kibot", "firstrate"])
def test_a_file_saved_on_another_clock_still_gives_the_true_bars(tmp_path, vendor):
    """The vendor's clock is New York, but the futures session settles it: a file on UTC is read as UTC and says so."""
    p, truth = _file(tmp_path, vendor, clock="UTC")
    m = convert.add(recipe=vendor, input_file=p, home=tmp_path / "home")
    assert m["data_root"] == catalog.data_root(truth, "ES")[0]
    assert m["recipe_run"]["decided"]["tz"] == "UTC"


@pytest.mark.parametrize("recipe,head,answers", [("firstrate", "", {}),
                                                 ("generic", "timestamp,open,high,low,close,volume\n", {"tz": "America/New_York"})])
def test_a_stock_whose_clock_is_known_needs_no_venue(tmp_path, recipe, head, answers):
    """It failed with "Couldn't read dataset.toml: Invalid value" (an empty venue)."""
    p = tmp_path / "ACME_1min.csv"
    p.write_text(head + "".join(f"2024-03-0{d} 10:{i:02d}:00,10,10.5,9.9,10.2,12\n" for d in (4, 5, 6) for i in range(60)))
    m = convert.add(recipe=recipe, input_file=p, home=tmp_path / "home", answers=answers)
    assert (m["venue"], m["rows"]) == ("unknown", 180)


def test_a_daily_file_with_no_header_row_is_read(tmp_path):
    p = tmp_path / "ACME.txt"
    p.write_text("".join(f"01/{d:02d}/2024,10,11,9,10.5,1000\n" for d in (2, 3, 4, 5, 8, 9, 10, 11, 12, 16)))
    m = convert.add(recipe="kibot", input_file=p, home=tmp_path / "home")
    assert m["bar"] == "1d" and m["rows"] == 10


@pytest.mark.parametrize("row", [["Date", "Time", "Open", "High", "Low", "Close", "Volume"], ["100", "101", "99", "100", "5"],
                                 ["01/02/2024", "1", "2", "3"], ["2024-01-02", "1", "2", "3", "4", "5", "6"]])
def test_a_header_or_another_shape_is_not_taken_for_a_bar(row):
    assert recipes._head(row) is None
