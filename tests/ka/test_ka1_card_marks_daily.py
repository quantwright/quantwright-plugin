# SPDX-License-Identifier: MIT
"""KA 1: the card values open trades at each day's close. The reference is a plain loop (ka_fixtures.reference)."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import sys
from pathlib import Path

import pytest

import ka_fixtures as ka

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k5"))


LABEL = "from closed trades only; the real drawdown is deeper"


def _card(tmp_path, trades, bars=None, *more):
    args = ["--trades", ka.write(tmp_path / "t.csv", trades), "--capital", ka.CAP, "--lab", tmp_path, *more]
    if bars:
        args += ["--bars", ka.write(tmp_path / "b.csv", bars)]
    return ka.card(args, tmp_path)


def _span(bars, trades):
    a, b = min(t["entry_ts"][:10] for t in trades), max(t["exit_ts"][:10] for t in trades)
    return [x for x in bars if a <= x["session_date"] <= b]


def _full(bars):
    """Trades whose first entry is the first bar and whose last exit is the last bar."""
    return ka.swing_trades(bars, ((0, 60, "long"), (80, 30, "short"), (130, 150, "long"), (300, len(bars) - 301, "long")))


def test_figures_equal_the_plain_daily_loop_with_costs(tmp_path):
    bars = ka.daily_bars()
    trades = _full(bars)
    (tmp_path / "costs.toml").write_text('commission = { value = 3, unit = "bp_notional" }\n')
    c = _card(tmp_path, trades, bars, "--costs", tmp_path / "costs.toml")
    ref = ka.reference(bars, trades, bp_side=3)
    for k in ("sharpe", "max_dd", "strategy_return"):
        assert c["metrics"][k] == pytest.approx(ref[k], abs=1e-9), k
    assert c["drawdown_basis"] == "marked daily" and "bars_not_used" not in c
    assert [v * ka.CAP / 100 for v in c["series"]["equity"]["v"]] == pytest.approx(ref["eq"], abs=1e-6)


def test_marking_changes_the_drawdown_and_an_own_pnl_column_is_kept(tmp_path):
    bars = ka.daily_bars()
    trades = ka.swing_trades(bars, ((0, 200, "long"), (210, 389, "short")), pnl_bp=2)
    c = _card(tmp_path, trades, bars)
    closed = min(0.0, *(sum(t["pnl"] for t in trades[:k]) / ka.CAP for k in (1, 2)))
    assert c["metrics"]["max_dd"] < closed - 0.02  # deeper than any closed trade showed
    assert c["metrics"]["strategy_return"] == pytest.approx(sum(t["pnl"] for t in trades) / ka.CAP, abs=1e-9)


def test_hourly_bars_mark_at_the_last_bar_of_each_utc_date(tmp_path):
    t0, rows, p = dt.datetime(2024, 1, 7, 22, tzinfo=dt.timezone.utc), [], 100.0  # a Sunday, 22:00 UTC
    for h in range(24 * 12):
        t = t0 + dt.timedelta(hours=h)
        if t.weekday() == 5 or (t.weekday() == 6 and t.hour < 22) or (t.weekday() == 4 and t.hour >= 21):
            continue
        p += 0.01 * ((h * 7) % 11 - 4.9)
        rows.append({"ts": int(t.timestamp()) * 10**9, "open": p, "high": p + 0.1, "low": p - 0.1, "close": p, "volume": 1})
    at = lambda day, hour: next(r for r in rows if r["ts"] == int(dt.datetime(2024, 1, day, hour, tzinfo=dt.timezone.utc).timestamp()) * 10**9)  # noqa: E731
    e, x = at(8, 1), at(16, 3)
    trades = [{"entry_ts": "2024-01-08T01:00:00", "exit_ts": "2024-01-16T03:00:00", "side": "long", "qty": 100,
               "entry_price": e["open"], "exit_price": x["open"], "symbol": "AAA"}]
    c = _card(tmp_path, trades, rows)
    eq = dict(zip(c["series"]["equity"]["t"], c["series"]["equity"]["v"]))
    days = {str(dt.datetime.fromtimestamp(r["ts"] // 10**9, dt.timezone.utc).date()) for r in rows}
    assert {d for d in days if "2024-01-08" <= d <= "2024-01-16"} <= set(eq) <= days
    assert eq["2024-01-09"] == pytest.approx(100 + 100 * (at(9, 23)["close"] - e["open"]) / ka.CAP * 100, abs=1e-9)


def test_without_bars_every_figure_is_shown_and_labelled(tmp_path):
    bars = ka.daily_bars()
    trades = _full(bars)
    c, marked = _card(tmp_path, trades), _card(tmp_path, trades, bars)
    assert c["drawdown_basis"].startswith(LABEL) and marked["drawdown_basis"] == "marked daily, before costs"
    assert c["metrics"]["sharpe"] is not None and marked["metrics"]["max_dd"] < c["metrics"]["max_dd"] < 0
    assert {"equity", "drawdown", "outcome_calendar", "regime_year"} <= set(c["series"])
    assert any(LABEL in x and "--bars" in x for x in c["report"])
    assert not any(LABEL in x for x in marked["report"])


def test_without_bars_day_trades_have_the_same_day_end_figures(tmp_path):
    bars = ka.daily_bars(n=60)
    trades = [{"entry_ts": f"{b['session_date']}T14:30:00", "exit_ts": f"{b['session_date']}T20:00:00", "side": "long",
               "qty": 100, "entry_price": b["open"], "exit_price": b["close"], "symbol": "AAA"} for b in bars]
    c = _card(tmp_path, trades)
    assert c["drawdown_basis"].startswith(LABEL)
    ref = ka.reference(bars, trades)
    assert c["metrics"]["max_dd"] == pytest.approx(ref["max_dd"], abs=1e-9)
    assert c["metrics"]["sharpe"] == pytest.approx(ref["sharpe"], abs=1e-9)


@pytest.mark.parametrize("change,words", [
    (lambda t: t[0].update(symbol="BBB"), "several symbols"),
    (lambda t: [x.update(entry_price=x["entry_price"] * 2, exit_price=x["exit_price"] * 2) for x in t], "outside the bars' range"),
    (lambda t: [x.update(entry_price=x["entry_price"] * 1.05) for x in t], "outside the bars' range"),
    (lambda t: t[0].update(entry_ts="2010-01-04T00:00:00"), "don't cover every trade"),
])
def test_bars_that_do_not_fit_the_trades_are_not_used_and_the_card_says_why(tmp_path, change, words):
    bars = ka.daily_bars()
    trades = _full(bars)
    change(trades)
    c = _card(tmp_path, trades, bars)
    assert c["metrics"]["sharpe"] is not None and c["metrics"]["buy_hold_return"] is None
    assert c["drawdown_basis"].startswith(LABEL) and words in c["bars_not_used"]
    assert any(LABEL in x and words in x for x in c["report"])


def test_a_pnl_column_in_other_units_is_not_marked(tmp_path):
    bars = ka.daily_bars()
    c = _card(tmp_path, ka.swing_trades(bars, lots=100, pnl_bp=1), bars)  # qty in lots of 100: pnl is 100 x price x qty
    assert "pnl column doesn't match" in c["bars_not_used"] and c["drawdown_basis"].startswith(LABEL)


@pytest.mark.skipif(shutil.which("node") is None, reason="node needed to run the template script")
def test_the_tear_sheet_draws_and_labels_the_figures(tmp_path):
    from helpers_k5 import render
    c = _card(tmp_path, _full(ka.daily_bars()))
    r = render(c, tmp_path)
    assert r["slots"]["metrics.sharpe"] == f"{c['metrics']['sharpe']:.2f}"
    assert not r["charts"]["equity"].startswith("<figcaption>Not drawn")
    html = (Path(__file__).resolve().parents[2] / "templates/artifact/tear-sheet.html").read_text()
    assert html.count("<span data-qw-drawdown-basis></span>") == 2


def test_versions_are_marked_with_the_bars_too(tmp_path):
    bars = ka.daily_bars()
    from quantwright import records
    for i, h in enumerate((40, 90, 200)):
        t = ka.write(tmp_path / f"v{i}.csv", ka.swing_trades(bars, ((0, h, "long"), (300, 299, "short"))))
        records.record(f"v{i}", "s", trades=t, capital=ka.CAP, lab=tmp_path)
    base = ["validate", "--study", "s", "--method", "walk-forward", "--lab", tmp_path]
    code, closed = ka.cli_run(base, tmp_path)
    assert code == 0
    code, marked = ka.cli_run([*base, "--bars", ka.write(tmp_path / "b.csv", bars)], tmp_path)
    assert code == 0 and json.loads(marked)["labels"] == json.loads(closed)["labels"]
    assert json.loads(marked)["out_of_sample"] != json.loads(closed)["out_of_sample"]
