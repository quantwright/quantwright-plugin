# SPDX-License-Identifier: MIT
"""`qwk route`: the local half of "is this data already mine, and does the server serve it?"."""
from __future__ import annotations

import io

import k4_fixtures as fx
import pytest
from quantwright import cli
from quantwright.data import catalog, route
from quantwright.util import Refused

WALLS = fx.globex_minutes("2024-03-04", "2024-03-15", step_min=5)  # 4 to 15 March 2024


@pytest.fixture
def home(tmp_path):
    a = fx.bars_from_wall(WALLS)
    root, lv = catalog.data_root(a, "ES")
    m = {"ds_id": catalog.ds_id("ES", "5m", "fixture"), "symbol": "ES", "bar": "5m", "source": "fixture",
         "data_root": root, "leaves": lv, "rows": len(a["close"]), "made_by": "test"}
    catalog.store(a, m, tmp_path)
    return tmp_path, m["ds_id"]


def _run(home, *argv):
    out = io.StringIO()
    code = cli.main(["route", *argv], cli.Deps(home=home, out=out))
    return code, out.getvalue().strip()


def test_covered_request_names_the_dataset_as_yours(home):
    h, ds = home
    code, text = _run(h, "es", "5m", "2024-03-05..2024-03-12", "--served", "yes")
    assert code == 0 and text == f"local: {ds} (yours) · server: served"


def test_not_served_is_shown_beside_the_local_answer(home):
    h, ds = home
    assert _run(h, "ES", "5m", "2024-03-05..2024-03-12", "--served", "no")[1].endswith("server: not served")


def test_other_bar_or_symbol_is_none(home):
    h, _ = home
    assert _run(h, "ES", "1m", "2024-03-05..2024-03-12")[1].startswith("local: none for ES 1m")
    assert _run(h, "NQ", "5m", "2024-03-05..2024-03-12")[1].startswith("local: none for NQ 5m")


def test_partial_cover_says_which_dates_it_has(home):
    h, ds = home
    text = _run(h, "ES", "5m", "2024-03-01..2024-03-12")[1]
    assert f"local: {ds} (yours) covers only 2024-03-04..2024-03-1" in text
    assert _run(h, "ES", "5m", "2023-01-01..2023-02-01")[1].startswith("local: none")


def test_server_not_asked_is_said_plainly(home):
    h, _ = home
    assert "not asked" in _run(h, "ES", "5m", "2024-03-05")[1]


def test_bad_dates_are_refused():
    with pytest.raises(Refused):
        route.parse_dates("2024-03-12..2024-03-05")
    with pytest.raises(Refused):
        route.parse_dates("March")
