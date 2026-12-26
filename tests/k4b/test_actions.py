# SPDX-License-Identifier: MIT
"""Corporate actions from the user's own table (split flags). Synthetic prices only."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest

from quantwright import card, cli
from quantwright.data import actions, catalog, convert, verify
from quantwright.util import Refused

import recipe_fixtures as F


def _unadjusted(split_on: int, ratio: float, n: int = 60, div_on: int | None = None, div: float = 0.0):
    """Daily bars of a stock that really trades at ~100, shown unadjusted: a split divides the price after it."""
    a = F.daily_bars(days=n, seed=5)
    after = np.arange(n) >= split_on
    for k in ("open", "high", "low", "close"):
        a[k] = np.where(after, a[k] / ratio, a[k])
    a["volume"] = np.where(after, a["volume"] * ratio * 3, a["volume"] * 3)
    if div_on is not None:
        before = np.arange(n) < div_on
        for k in ("open", "high", "low", "close"):
            a[k] = np.where(before, a[k] + div, a[k])
    return a


def _table(tmp: Path, rows: list[str]) -> Path:
    p = tmp / "actions.csv"
    p.write_text("ex_date,type,ratio,amount\n" + "\n".join(rows) + "\n")
    return p


def test_split_and_dividend_adjustment_equals_the_hand_reference(tmp_path):
    a = _unadjusted(split_on=30, ratio=2.0)
    ex = str(a["session_date"][30])
    dex = str(a["session_date"][45])
    acts = actions.read_actions(_table(tmp_path, [f"{ex},split,2,", f"{dex},dividend,,0.5"]))
    adj, notes = actions.adjust(a, acts, "total")
    assert notes == []
    prev_close = a["close"][44]
    f_div = 1 - 0.5 / prev_close
    want = np.where(np.arange(60) < 30, a["close"] / 2 * f_div, np.where(np.arange(60) < 45, a["close"] * f_div, a["close"]))
    assert np.allclose(adj["close"], want, rtol=0, atol=1e-12)
    assert np.allclose(adj["volume"][:30], a["volume"][:30] * 2)
    splits_only, _ = actions.adjust(a, acts, "splits")
    assert np.allclose(splits_only["close"][30:], a["close"][30:]) and np.allclose(splits_only["close"][:30], a["close"][:30] / 2)


def test_a_planted_wrong_direction_split_is_caught(tmp_path, monkeypatch):
    """Must-fail: an adjuster that multiplies by the ratio instead of dividing leaves a 4x jump at the ex-date."""
    a = _unadjusted(split_on=30, ratio=2.0)
    acts = actions.read_actions(_table(tmp_path, [f"{a['session_date'][30]},split,2,"]))

    def jump(x):
        return abs(x["open"][30] / x["close"][29] - 1)
    good, _ = actions.adjust(a, acts, "splits")
    assert jump(good) < 0.05
    wrong = [dict(acts[0], ratio=0.5)]
    bad, _ = actions.adjust(a, wrong, "splits")
    assert jump(bad) > 0.5


@pytest.mark.parametrize("ratio", [2.0, 1.5])
def test_planted_splits_are_flagged_on_unadjusted_data(ratio):
    a = _unadjusted(split_on=30, ratio=ratio)
    flags = actions.suspected_splits(a)
    assert len(flags) == 1 and str(a["session_date"][30]) in flags[0]
    clean = F.daily_bars(days=60, seed=5)
    assert actions.suspected_splits(clean) == []


def test_the_verifier_says_dividends_unknown_and_flags_the_split(tmp_path):
    a = _unadjusted(split_on=30, ratio=2.0)
    sc = {"bar": "1d", "symbol": "SIMSTOCK", "venue": "XNYS", "original_tz": "UTC", "stamp": "open",
          "price_units": "dollars", "retrieved_at": "2030-01-01T00:00:00Z"}
    r, _ = verify.verify_bars(a, sc)
    assert actions.DIVIDENDS_UNKNOWN in r.declared
    assert any("possible split" in d for d in r.declared)


def test_qwk_data_adjust_builds_a_derived_dataset(tmp_path):
    a = _unadjusted(split_on=30, ratio=2.0)
    home = tmp_path / "home"
    m = {"ds_id": "ds_test", "symbol": "SIMSTOCK", "bar": "1d", "source": "synthetic", "venue": "XNYS",
         "data_root": catalog.data_root(a, "SIMSTOCK")[0], "rows": 60, "made_by": "test", "version": None}
    ds, v, _ = catalog.store(a, m, home)
    t = _table(tmp_path, [f"{a['session_date'][30]},split,2,"])
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["data", "adjust", ds, "--actions", str(t), "--mode", "total"], cli.Deps(out=out, err=err, home=home))
    assert code == 0, err.getvalue()
    adj, mm = catalog.load(f"{ds}-adj-total", home=home)
    assert abs(adj["open"][30] / adj["close"][29] - 1) < 0.05
    assert "dividend" in mm["dividends"]


def test_bad_tables_are_refused(tmp_path):
    with pytest.raises(Refused, match="ratio above 0"):
        actions.read_actions(_table(tmp_path, ["2023-02-01,split,0,"]))
    with pytest.raises(Refused, match="split or dividend"):
        actions.read_actions(_table(tmp_path, ["2023-02-01,merger,,"]))


@pytest.mark.parametrize("given, ratio", [("4", 4), ("4-for-1", 4), ("3 for 2", 1.5), ("1-for-10", 0.1)])
def test_a_split_reads_as_people_write_it(tmp_path, given, ratio):
    assert actions.read_actions(_table(tmp_path, [f"2024-01-02,split,{given},"]))[0]["ratio"] == pytest.approx(ratio)


@pytest.mark.parametrize("given, said", [("1:4", "became 4, write 4; if 4 old shares became one, write 0.25"), ("10:1", "written for both directions"), ("4/1", "written for both directions"), ("four", "ratio above 0"), ("4:0", "ratio above 0"), ("nan", "ratio above 0"), ("", "ratio above 0")])
def test_a_ratio_that_could_mean_two_things_or_nothing_is_refused(tmp_path, given, said):
    with pytest.raises(Refused, match=said):
        actions.read_actions(_table(tmp_path, [f"2024-01-02,split,{given},"]))


def test_a_table_with_other_column_names_is_told_which_it_has(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("date,action,ratio\n2024-01-02,split,4\n")
    with pytest.raises(Refused, match="Your file has `date`, `action`, `ratio`"):
        actions.read_actions(p)


def test_a_stock_card_says_dividends_unknown(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1},SIMSTOCK\n" for d in range(2, 28)))
    c = card.build(p, capital=10000, lab=tmp_path)
    assert c["dividends"] == actions.DIVIDENDS_UNKNOWN
