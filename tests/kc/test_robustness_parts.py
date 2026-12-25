# SPDX-License-Identifier: MIT
"""The robustness rows of a trade list where trades close in parts, a row for each exit: one entry with all its exits is one trade in every
row, count and floor. The seven cases and their figures were worked out by hand from the bars alone: ten opens, over and over, and a trade
in at the first of them (100); one bar later the entry is at 101. Synthetic bars, not market data."""
from __future__ import annotations

import csv
import json
import math

import numpy as np
import pytest
from test_kc_robustness import INP, run_cli, toy_from_parquet, write_daily_bars, write_intraday_bars, write_trades

from quantwright import records, robustness, tradelist

OPENS = [100, 101, 105, 110, 100, 100, 90, 100, 100, 100]
DAYS = [str(np.datetime64("2022-01-01") + i) for i in range(200)]
HOURS = [str(np.datetime64("2022-01-03T00:00") + np.timedelta64(i, "h")) for i in range(200)]
# Each part: (bars held, size, cost, dividend). Then the run's return per trade and the late entry's, in %.
CASES = {
    "half at 110, half at 90": (1, [(3, 50, 0, 0), (6, 50, 0, 0)], 0.0, -0.9901),
    "a quarter, then three quarters": (1, [(3, 25, 0, 0), (6, 75, 0, 0)], -5.0, -5.9406),
    "the same, rows in the other order": (1, [(6, 75, 0, 0), (3, 25, 0, 0)], -5.0, -5.9406),
    "own costs, a dividend on the last part": (1, [(3, 10, .02, 0), (6, 90, .02 / 9, .01)], -7.5, -8.4109),
    "short, with costs and a dividend": (-1, [(3, 25, .001, 0), (6, 75, .0004, -.002)], 4.795, 5.7356),
    "three parts": (1, [(2, 20, .001, 0), (3, 30, .001, 0), (6, 50, .001, 0)], -1.1, -2.0802),
    "one exit": (1, [(6, 100, .001, 0)], -10.1, -10.9911),
}
QUARTER = CASES["a quarter, then three quarters"][1]


def bars_of(path, times):
    rows = [{"date": t, "volume": 1, **dict.fromkeys(("open", "high", "low", "close"), OPENS[i % 10])} for i, t in enumerate(times)]
    return (write_daily_bars if times is DAYS else write_intraday_bars)(path, rows)


def list_of(path, times, trades, side=1):
    """A trade list with a row for each exit; each of `trades` is (entry bar, parts)."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "pnl"])
        for i, parts in trades:
            for held, size, cost, dividend in parts:
                p0, p1 = OPENS[i % 10], OPENS[(i + held) % 10]
                w.writerow([times[i], times[i + held], "long" if side > 0 else "short", size, p0, p1,
                            repr((side * (p1 / p0 - 1) - cost + dividend) * p0 * size)])
    return path


def table(tmp_path, trades, side=1, times=DAYS, reruns=None, measure="expectancy"):
    rid = records.record("v1", "s", trades=list_of(tmp_path / "t.csv", times, trades, side), bars=bars_of(tmp_path / f"b.{'csv' if times is DAYS else 'parquet'}", times),
                         lab=tmp_path)
    return robustness.run_rows(rid, measure, 0.0, reruns, tmp_path)


def row(doc, variant):
    return next(r for r in doc["rows"] if r["variant"] == variant)


@pytest.mark.parametrize("name", CASES)
def test_the_run_and_its_late_entry_give_the_figures_worked_out_by_hand(tmp_path, name):
    side, parts, run, late = CASES[name]
    doc = table(tmp_path, [(i, parts) for i in range(0, 200, 10)], side)
    got = row(doc, "delayed_entry")
    assert (round(100 * doc["base"], 4), round(100 * got["value"], 4), got["trades"]) == (run, late, 20)
    later = row(doc, "start_shift")
    assert (round(100 * later["value"], 4), later["trades"]) == (run, 17)  # entries on day 30 and after
    for split in ("vol", "trend"):
        assert sum(r["trades"] for r in doc["regimes"]["rows"] if r["split"] == split) + doc["regimes"]["no_regime"][split] == 20
    for band in ("iid", "regime"):
        assert doc["monte_carlo"][band]["x"][-1] == 20


@pytest.mark.parametrize("n, computed", [(5, False), (9, False), (10, True)])
def test_the_floor_of_ten_counts_trades_not_exits(tmp_path, n, computed):
    doc = table(tmp_path, [(10 * i, QUARTER) for i in range(n)])
    assert doc["computed"] is computed
    if computed:
        assert row(doc, "delayed_entry")["trades"] == 10
    else:
        assert doc["text"] == robustness.TOO_FEW_TEXT


def test_a_trade_with_a_part_gone_by_the_late_entry_is_left_out_whole(tmp_path):
    early = [(1, 25, 0, 0), (6, 75, 0, 0)]
    doc = table(tmp_path, [(10 * i, early if i < 6 else QUARTER) for i in range(20)])
    got = row(doc, "delayed_entry")
    assert (got["trades"], round(100 * got["value"], 4)) == (14, -5.9406)


@pytest.mark.parametrize("variant", robustness.RERUN_VARIANTS)
def test_the_same_trades_as_a_re_run_give_the_runs_own_figure(tmp_path, variant):
    hour = robustness.SESSION_HOURS.get(variant, 0)
    moved = [str(np.datetime64(t) + np.timedelta64(hour, "h")) for t in HOURS]
    trades = [(i, QUARTER) for i in range(10, 200, 10)]
    doc = table(tmp_path, trades, times=HOURS, reruns={variant: str(list_of(tmp_path / "again.csv", moved, trades))})
    got = row(doc, variant)
    assert (round(100 * got["value"], 4), got["trades"]) == (round(100 * doc["base"], 4), 19) == (-5.0, 19)


def test_a_run_without_entry_prices_is_joined_by_side_and_entry_bar():
    """As the app joins a run of the server, whose list has none; a trade list with prices is joined by its own times and prices."""
    tr = {"side": np.array([1.0, 1.0, -1.0, 1.0]), "qty": np.array([1.0, 3.0, 1.0, 1.0]), "net": np.array([.02, .06, .01, .03]), "cost": np.zeros(4)}
    bars = np.array([5, 5, 5, 9])
    whole, first, last, _ = robustness.in_parts(tr, bars, bars + [1, 2, 3, 4])
    assert (list(first), list(last), [round(x, 12) for x in whole["net"]]) == ([5, 5, 9], [7, 8, 13], [.05, .01, .03])
    priced = {**tr, "entry_ts": np.array([50, 50, 50, 90]), "entry_price": np.array([100.0, 100.0, 100.0, 100.0])}
    assert tradelist.by_trade(priced, bars) == [[0, 1], [2], [3]]
    for change in ({"entry_ts": np.array([50, 51, 50, 90])}, {"entry_price": np.array([100.0, 100.4, 100.0, 100.0])}):
        assert tradelist.by_trade({**priced, **change}, bars) == [[0], [1], [2], [3]]


def test_two_trades_of_one_day_on_daily_bars_are_two_trades(tmp_path):
    """Each has an entry time of its own."""
    p = list_of(tmp_path / "t.csv", DAYS, [(i, [(0, 1, 0, 0)] * 2) for i in range(0, 200, 10)])
    head, *lines = p.read_text().splitlines()
    clock = [("T14:30", "T15:00"), ("T15:00", "T16:00")]
    rows = [",".join([r[0] + clock[k % 2][0], r[1] + clock[k % 2][1], *r[2:]]) for k, r in enumerate(x.split(",") for x in lines)]
    p.write_text("\n".join([head, *rows]) + "\n")
    rid = records.record("v1", "s", trades=p, bars=bars_of(tmp_path / "b.csv", DAYS), lab=tmp_path)
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, tmp_path)
    assert doc["computed"] and row(doc, "start_shift")["trades"] == 34 and doc["monte_carlo"]["iid"]["x"][-1] == 40


@pytest.mark.parametrize("n, still_open, counted", [(20, True, 19), (20, False, 20), (11, True, 10), (10, True, None), (10, False, 10)])
def test_a_trade_counts_once_its_last_part_has_left(tmp_path, n, still_open, counted):
    p = list_of(tmp_path / "t.csv", DAYS, [(10 * i, QUARTER) for i in range(n)])
    if still_open:
        *lines, last = p.read_text().splitlines()
        t_in, _, side, qty, price, *_ = last.split(",")
        p.write_text("\n".join([*lines, ",".join([t_in, "", side, qty, price, "", ""])]) + "\n")
    rid = records.record("v1", "s", trades=p, bars=bars_of(tmp_path / "b.csv", DAYS), lab=tmp_path)
    doc = robustness.run_rows(rid, "expectancy", 0.0, {"bar_shift": str(p)}, tmp_path)
    if counted is None:
        assert doc["text"] == robustness.TOO_FEW_TEXT
    else:
        assert [row(doc, v)["trades"] for v in ("delayed_entry", "bar_shift")] == [counted, counted] and round(100 * doc["base"], 4) == -5.0


def dated(p, rows):
    """A trade list of (day, days held, entry price, exit price[, symbol]), dates only; a blank exit price is a part still open."""
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol"])
        w.writerows([DAYS[d], DAYS[d + held] if p1 else "", "long", 10, p0, p1, *(name or [""])] for d, held, p0, p1, *name in rows)
    return p


def counted(tmp_path, rows):
    rid = records.record("v1", "s", trades=dated(tmp_path / "t.csv", rows), bars=bars_of(tmp_path / "b.csv", DAYS), lab=tmp_path)
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, tmp_path)
    return doc["monte_carlo"]["iid"]["x"][-1] if doc["computed"] else doc["text"]


def test_two_entries_of_one_day_at_two_prices_are_two_trades(tmp_path):
    assert counted(tmp_path, [(d, 0, p, 101) for d in range(0, 200, 20) for p in (100, 100.4)]) == 20
    assert counted(tmp_path, [(d, 6, p, 101) for d in range(0, 196, 14) for p in ((100, 100.4) if d < 84 else (100,))]) == 20
    one_step = [(d, 6, p, 1.2) for d in range(0, 200, 20) for p in (1.10000, 1.10001)]  # the smallest step of a currency pair
    assert counted(tmp_path, one_step) == 20


def test_a_files_rounding_does_not_split_an_entry(tmp_path):
    third = 100 + 1 / 3
    rows = [(d, h, p, 101) for d in range(0, 200, 10) for h, p in ((3, third), (6, round(third, 5)))]
    assert counted(tmp_path, rows) == 20
    assert counted(tmp_path, [(d, 6, 100, 101) for d in range(0, 190, 15) for _ in range(2)]) == 13  # dates only, one price: it can't be told


def test_a_part_still_open_is_found_when_its_symbol_is_blank(tmp_path):
    rows = [(d, h, 100, 101, "SPY") for d in range(0, 200, 10) for h in (3, 6)]
    rows[-1] = (190, 0, 100, "", "")
    assert counted(tmp_path, rows) == 19


def test_entries_before_the_first_bar_are_not_joined(tmp_path):
    """A re-run's trades on no bar's day stay the trades they are: only the same entry time joins them."""
    times = [str(np.datetime64("2019-01-01") + i) for i in range(200)]
    doc = table(tmp_path, [(i, QUARTER) for i in range(0, 200, 10)],
                reruns={"bar_shift": str(list_of(tmp_path / "old.csv", times, [(i, QUARTER) for i in range(0, 200, 10)]))})
    assert row(doc, "bar_shift")["trades"] == 20


@pytest.mark.parametrize("measure", robustness.MEASURES)
def test_a_list_with_one_exit_per_trade_is_the_same_to_the_bit(tmp_path, measure):
    """The figures of 110bc36, when each row was a trade."""
    bars = write_daily_bars(tmp_path / "b.csv", INP["bars"])
    rid = records.record("v1", "s", trades=write_trades(tmp_path / "t.csv", INP["trades"]), bars=bars, lab=tmp_path)
    robustness.write_bars(rid, tmp_path / "s", tmp_path)
    again = write_trades(tmp_path / "again.csv", toy_from_parquet(tmp_path / "s" / "bar_shift" / "bars.parquet"))
    code, out, _ = run_cli(["robustness", "rows", rid, "--json", "--measure", measure, "--rerun", f"bar_shift={again}", "--lab", str(tmp_path)])
    doc = json.loads(out)
    assert code == 0 and [doc["base"], *(r["value"] for r in doc["rows"])] == GOLD[measure]
    assert [r["trades"] for r in doc["rows"]] == GOLD["trades"]


GOLD = {
    "sharpe": [-0.3813583157545833, -0.5305734065542814, -0.7874758172442132, 0.11992275500948599],
    "net_return": [-0.2822412222494943, -0.26410653433478987, -0.4067630851621181, 0.08630193771546724],
    "profit_factor": [0.4239401440638808, 0.3233631223410369, 0.16978858590865878, 1.3238689738963414],
    "expectancy": [-0.011760050927062261, -0.012576501634989993, -0.019369670722005624, 0.0035959140714778015],
    "max_drawdown": [-0.48995120791890895, -0.39032240638220755, -0.48995120791890895, -0.04073616366527073],
    "win_rate": [0.375, 0.23809523809523808, 0.2857142857142857, 0.5],
    "trades": [21, 21, 24],
}
