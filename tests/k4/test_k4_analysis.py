# SPDX-License-Identifier: MIT
"""Honest slices, the losing-streak band and MAE/MFE."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest
from pathlib import Path

import k4_fixtures as fx
from quantwright import analysis, cli, records

ROOT = Path(__file__).resolve().parents[2]
WD = ["Mon", "Tue", "Wed", "Thu", "Fri"]


def _week_trades(n_days, per_day, rng, effect=0.0):
    pnl, labels, days = [], [], []
    for d in range(n_days):
        wd = WD[d % 5]
        for _ in range(per_day):
            pnl.append(rng.normal() + (effect if wd == "Mon" else 0.0))
            labels.append(wd)
            days.append(f"d{d:04d}")
    return np.array(pnl), labels, days


def test_streak_and_underwater_equal_a_reference():
    pnl = [1, -1, -1, 2, -1, -1, -1, 0.5, 3, -2]
    assert analysis.max_losing_streak(pnl) == 3
    # equity 1,0,-1,1,0,-1,-2,-1.5,1.5,-0.5: back to the peak at trade 4, then under it for trades 5 to 8
    assert analysis.longest_underwater(pnl) == 4


def test_at_1b_198_the_band_equals_the_shared_vector():
    """The kit's streak and underwater numbers equal vectors/streak.json, the file /check's own function is
    held to (the app half is in lib/; the kit test checks the kit's output against the vector file)."""
    v = json.loads((ROOT / "vectors" / "streak.json").read_text())
    r = v["input"]["returns"]
    assert len(r) == v["generator"]["n"]
    want = v["expected"]
    assert analysis.max_losing_streak(r) == want["losing_streak"] and analysis.longest_underwater(r) == want["underwater"]
    b = analysis.streak_band(r)
    assert b["band"]["losing_streak"]["observed"] == want["losing_streak"]
    assert b["band"]["underwater"]["observed"] == want["underwater"]
    assert "not a verdict" in b["text"] and "breaks loss clustering" in b["text"]  # the caveat line is printed


def test_at_1b_198_band_is_seeded_and_labelled():
    rng = np.random.default_rng(1)
    pnl = rng.normal(0.1, 1, 120)
    a, b = analysis.streak_band(pnl), analysis.streak_band(pnl)
    assert a == b and a["band"]["seed"] == 20261109 and a["band"]["unit"] == "trades"
    assert "not a verdict" in a["text"] and "breaks loss clustering" in a["text"]
    for w in ("broken", "stop", "pass", "fail", "should"):
        assert w not in a["text"].lower()
    assert analysis.streak_band(pnl[:20])["band"] is None


def test_at_1b_193_a_planted_slice_is_found_and_small_slices_say_too_few():
    rng = np.random.default_rng(2)
    pnl, labels, days = _week_trades(200, 2, rng, effect=1.0)
    res = analysis.honest_slices(pnl, labels, days, "weekday", permutations=500)
    mon = next(r for r in res["rows"] if r["slice"] == "Mon")
    assert mon["adjusted_p"] < 0.01
    others = [r["adjusted_p"] for r in res["rows"] if r["slice"] != "Mon"]
    assert min(others) > 0.01
    small = analysis.honest_slices(pnl[:50], labels[:50], days[:50], "weekday", permutations=50)
    assert all(r["status"] == "too few" for r in small["rows"]) and small["looked_at"] == 5


def test_at_1b_194_false_hits_on_no_effect_lists_stay_at_or_under_5_percent():
    """Reduced for CI time: 200 no-effect lists at 199 permutations each (the gate's run is 1,000 at 10,000)."""
    rng = np.random.default_rng(3)
    hits = 0
    for i in range(200):
        pnl, labels, days = _week_trades(100, 2, rng)
        res = analysis.honest_slices(pnl, labels, days, "weekday", seed=i, permutations=199)
        hits += any(r.get("adjusted_p", 1) <= 0.05 for r in res["rows"])
    assert hits / 200 <= 0.05 + 0.03  # family-wise rate 5%, with sampling slack for 200 lists


def test_within_day_shuffle_for_hours():
    rng = np.random.default_rng(4)
    pnl, _, days = _week_trades(60, 2, rng)
    labels = ["10" if i % 2 else "15" for i in range(len(pnl))]
    res = analysis.honest_slices(pnl, labels, days, "hour", permutations=100)
    assert {r["slice"] for r in res["rows"]} == {"10", "15"} and res["permutations"] == 100


def test_slices_cli_logs_each_dimension_as_a_try_and_refuses_tradingview(tmp_path):
    t = fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(n=80))
    out = io.StringIO()
    deps = cli.Deps(out=out, err=out)
    code = cli.main(["slices", "--trades", str(t), "--dims", "weekday,hour", "--permutations", "50",
                     "--lab", str(tmp_path)], deps)
    assert code == 0 and records.logged_tries("default", tmp_path) == 2
    code = cli.main(["slices", "--trades", str(t), "--mode", "2", "--lab", str(tmp_path)], deps)
    assert code == 2
    tv = tmp_path / "tv.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n")
    assert cli.main(["band", "--trades", str(tv)], deps) == 2


def _mae_fixture(tmp_path, hold=4):
    walls = fx.globex_minutes("2024-03-04", "2024-03-05", step_min=60)
    bars = fx.bars_from_wall(walls)
    rows = []
    for i in range(0, 30, 6):
        rows.append({"entry_ts": int(bars["ts"][i]), "exit_ts": int(bars["ts"][i + hold]), "side": "long" if i % 12 else "short",
                     "qty": 1, "entry_price": bars["open"][i], "exit_price": bars["close"][i + hold], "symbol": "ES"})
    fx.write_bars(bars, tmp_path, "parquet", "b")
    return bars, rows, fx.trades_csv(tmp_path / f"t{hold}.csv", rows)


def _mae(tmp_path, t, *extra):
    out = io.StringIO()
    code = cli.main(["mae", "--trades", str(t), "--bars", str(tmp_path / "b.parquet"), "--lab", str(tmp_path), *extra],
                    cli.Deps(out=out, err=out))
    return code, out.getvalue()


def test_at_1b_210_mae_mfe_are_descriptive_and_equal_a_reference(tmp_path):
    bars, rows, t = _mae_fixture(tmp_path)
    code, text = _mae(tmp_path, t)
    assert code == 0
    res = json.loads(text)
    for k, r in enumerate(rows):
        i = list(bars["ts"]).index(r["entry_ts"])
        hi, lo = bars["high"][i:i + 5].max(), bars["low"][i:i + 5].min()
        long = r["side"] == "long"
        assert abs(res["mae"][k] - max(0, (r["entry_price"] - lo) if long else (hi - r["entry_price"]))) <= 1e-9
        assert abs(res["mfe"][k] - max(0, (hi - r["entry_price"]) if long else (r["entry_price"] - lo))) <= 1e-9
    assert "best" not in text.lower()   # the grep: no "best" anywhere in what qwk mae prints


def test_at_1b_210_a_tested_exit_adds_exactly_one_try(tmp_path):
    """A tested exit: a version logged with a trade list after qwk mae was shown in that study, whose exits differ from
    every trade list qwk mae described there. Each distinct one adds one try, even under a label already counted."""
    _, _, t = _mae_fixture(tmp_path)
    records.record("v1", trades=t, lab=tmp_path)
    assert records.logged_tries("default", tmp_path) == 1
    assert _mae(tmp_path, t)[0] == 0
    assert records.logged_tries("default", tmp_path) == 1           # being shown MAE/MFE is not a try
    _, _, t3 = _mae_fixture(tmp_path, hold=3)                        # the same entries, an earlier exit
    out = io.StringIO()
    assert cli.main(["record", "--label", "v1", "--trades", str(t3), "--lab", str(tmp_path)],
                    cli.Deps(out=out, err=out)) == 0
    assert records.logged_tries("default", tmp_path) == 2           # one tested exit: exactly one more
    records.record("v1", trades=t3, lab=tmp_path)
    assert records.logged_tries("default", tmp_path) == 2           # the same exits again: no more
    records.record("v1", trades=t, lab=tmp_path)
    assert records.logged_tries("default", tmp_path) == 2           # the exits qwk mae described: not a tested exit
    assert records.logged_tries("other", tmp_path) == 0             # it counts in its own study only
    # The count line's local versions see the tested exit too.
    from quantwright.lab import graph
    assert len(graph.version_keys(records._root(tmp_path))) == 2


def test_at_1b_210_a_tested_exit_is_not_a_cache_hit(tmp_path):
    """The same code, parameters and data with other exits (an exit set outside --params) is one more try too."""
    _, _, t = _mae_fixture(tmp_path)
    code = tmp_path / "strategy.py"
    code.write_text("EXIT_BARS = 4\n")
    a = records.record("v1", trades=t, lab=tmp_path, code=[code], study="s")
    assert _mae(tmp_path, t, "--study", "s")[0] == 0
    _, _, t2 = _mae_fixture(tmp_path, hold=2)
    b = records.record("v1", trades=t2, lab=tmp_path, code=[code], study="s")
    assert b != a and records.logged_tries("s", tmp_path) == 2
    assert records.record("v1", trades=t2, lab=tmp_path, code=[code], study="s") == b   # unchanged again: a hit
    assert records.logged_tries("s", tmp_path) == 2
