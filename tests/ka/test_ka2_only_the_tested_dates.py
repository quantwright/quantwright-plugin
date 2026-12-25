# SPDX-License-Identifier: MIT
"""KA 2: the card measures only the tested dates, which the runner states in results.json (`start`, `end`)."""
from __future__ import annotations

import sys
import textwrap

import pytest

import ka_fixtures as ka
from quantwright import records


def _setup(tmp_path, n=600, **kw):
    bars = ka.daily_bars(n=n)
    trades = ka.swing_trades(bars, ((20, 60, "long"), (90, 30, "short"), (130, 150, "long")), **kw)
    return bars, trades, bars[10]["session_date"], bars[399]["session_date"]


def _args(tmp_path, bars, trades, *more):
    return ["--trades", ka.write(tmp_path / "t.csv", trades), "--bars", ka.write(tmp_path / "b.csv", bars), "--capital",
            ka.CAP, "--lab", tmp_path, *more]


def test_only_the_stated_dates_are_measured(tmp_path):
    bars, trades, a, b = _setup(tmp_path)
    c = ka.card(_args(tmp_path, bars, trades, "--start", a, "--end", b), tmp_path)
    ref = ka.reference(bars, trades, start=a, end=b)
    for k in ("sharpe", "max_dd", "strategy_return"):
        assert c["metrics"][k] == pytest.approx(ref[k], abs=1e-9), k
    assert c["metrics"]["buy_hold_return"] == pytest.approx(bars[399]["close"] / bars[10]["close"] - 1, abs=1e-9)
    assert (c["series"]["equity"]["t"][0], c["series"]["equity"]["t"][-1], len(c["series"]["equity"]["t"])) == (a, b, 390)
    assert c["dates"]["stated"] and any(x.startswith("Dates:") and a in x for x in c["report"])
    held = sum((60, 30, 150))
    assert c["metrics"]["exposure"] == pytest.approx(held / 390, abs=1e-9)


def test_no_dates_no_buy_and_hold_and_nothing_after_the_last_exit(tmp_path):
    bars, trades, *_ = _setup(tmp_path)
    c = ka.card(_args(tmp_path, bars, trades), tmp_path)
    a, b = trades[0]["entry_ts"][:10], trades[-1]["exit_ts"][:10]
    assert c["metrics"]["buy_hold_return"] is None and "no buy-and-hold" in c["dates"]["text"]
    assert c["metrics"]["sharpe"] == pytest.approx(ka.reference(bars, trades, start=a, end=b)["sharpe"], abs=1e-9)
    assert c["series"]["equity"]["t"][-1] == b


def test_a_trade_still_open_at_the_end_is_valued_there_and_counted_apart(tmp_path):
    bars, trades, a, _ = _setup(tmp_path)
    b = bars[200]["session_date"]  # inside the last trade
    (tmp_path / "costs.toml").write_text('commission = { value = 4, unit = "bp_notional" }\n')
    c = ka.card(_args(tmp_path, bars, trades, "--start", a, "--end", b, "--costs", tmp_path / "costs.toml"), tmp_path)
    ref = ka.reference(bars, trades, bp_side=4, start=a, end=b)
    for k in ("sharpe", "max_dd", "strategy_return"):
        assert c["metrics"][k] == pytest.approx(ref[k], abs=1e-9), k
    assert (c["metrics"]["trades"], c["metrics"]["open_trades"]) == (2, 1)
    assert "1 trade was still open" in c["open_at_end"] and c["open_at_end"] in c["report"]


def test_only_an_open_trade_still_makes_a_card(tmp_path):
    bars, trades, a, _ = _setup(tmp_path)
    b = bars[50]["session_date"]
    c = ka.card(_args(tmp_path, bars, trades[:1], "--start", a, "--end", b), tmp_path)
    assert (c["metrics"]["trades"], c["metrics"]["open_trades"]) == (0, 1)
    assert c["metrics"]["strategy_return"] == pytest.approx(ka.reference(bars, trades[:1], start=a, end=b)["strategy_return"], abs=1e-9)


def test_a_blank_exit_is_a_trade_still_open(tmp_path, capsys):
    bars, trades, a, b = _setup(tmp_path)
    want = ka.card(_args(tmp_path, bars, trades, "--start", a, "--end", trades[-1]["entry_ts"][:10]), tmp_path)
    trades[-1].update(exit_ts="", exit_price="")
    c = ka.card(_args(tmp_path, bars, trades, "--start", a, "--end", trades[-1]["entry_ts"][:10]), tmp_path)
    assert c["metrics"] == want["metrics"] and c["metrics"]["open_trades"] == 1
    c = ka.card(_args(tmp_path, bars, trades), tmp_path)  # no dates stated: up to the last fill
    assert c["dates"]["end"] == trades[-1]["entry_ts"][:10] and c["metrics"]["sharpe"] is not None
    code, out = ka.cli_run(["snooping", "erase", "--trades", tmp_path / "t.csv"], tmp_path)
    assert code == 0 and "2 trades" in out and "`qwk card` values" in capsys.readouterr().err


@pytest.mark.parametrize("start,end,words", [
    ("2013-13-01", "2014-01-01", "weren't read"),
    ("2014-01-01", "2014-06-01", "entered outside the stated dates"),
])
def test_dates_that_cannot_be_used_are_said_not_refused(tmp_path, start, end, words):
    bars, trades, *_ = _setup(tmp_path)
    c = ka.card(_args(tmp_path, bars, trades, "--start", start, "--end", end), tmp_path)
    assert words in c["dates"]["text"] and c["metrics"]["buy_hold_return"] is None and c["metrics"]["sharpe"] is not None


def test_bars_short_of_the_stated_dates_are_said(tmp_path):
    bars, trades, *_ = _setup(tmp_path)
    c = ka.card(_args(tmp_path, bars, trades, "--start", "2010-01-01", "--end", bars[-1]["session_date"]), tmp_path)
    assert c["metrics"]["buy_hold_return"] == pytest.approx(bars[-1]["close"] / bars[0]["close"] - 1, abs=1e-9)
    assert "your bars hold 2013-01-02 to" in c["dates"]["text"]


RUNNER = textwrap.dedent('''
    import json, shutil, sys
    shutil.copy(sys.argv[1], "trades.csv")
    json.dump({"net": 0.1, "hold": 0.2, "trades": 3, "start": sys.argv[2], "end": sys.argv[3]}, open("results.json", "w"))
''')


def test_qwk_run_keeps_the_dates_and_the_card_reads_them(tmp_path, monkeypatch):
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    bars, trades, a, b = _setup(tmp_path)
    (root / "bt.py").write_text(RUNNER)
    t, bp = ka.write(root / "src.csv", trades), ka.write(root / "b.csv", bars)
    code, out = ka.cli_run(["run", "--study", "s", "--trades", "trades.csv", "--", sys.executable, "bt.py", t, a, b], tmp_path)
    assert code == 0 and "start and end" not in out, out
    assert records.find("latest", root)["tested"] == {"start": a, "end": b}
    c = ka.card(["latest", "--study", "s", "--capital", ka.CAP, "--bars", bp], tmp_path)  # --bars counts with a run id
    assert c["metrics"]["sharpe"] == pytest.approx(ka.reference(bars, trades, start=a, end=b)["sharpe"], abs=1e-9)
    assert c["metrics"]["buy_hold_return"] == pytest.approx(bars[399]["close"] / bars[10]["close"] - 1, abs=1e-9)
    assert c["inputs"]["bars"] == "b.csv"
    # the check of a saved file makes the card again from the same bars
    from quantwright import cli
    rid = records.record("again", "s", trades=t, capital=ka.CAP, tested=(a, b))
    c = ka.card([rid, "--bars", bp], tmp_path)
    assert cli._recompute(None)(c)["metrics"] == c["metrics"]
    code, out = ka.cli_run(["run", "--study", "s", "--", sys.executable, "bt.py", t, a, "soon"], tmp_path)
    assert code == 0 and "start and end not read" in out
    assert "tested" not in [e for e in records.read(root) if e.get("kind") == "version"][-1]


def test_qwk_path_finds_the_page_that_explains_the_figures(tmp_path):
    from pathlib import Path
    code, out = ka.cli_run(["path", "quantwright/DATA-CONTRACT.md"], tmp_path)
    assert code == 0 and "## The card's figures" in Path(out.strip()).read_text(encoding="utf-8")
