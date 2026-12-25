# SPDX-License-Identifier: MIT
"""The card says when it can't tell the market, another spelling of a symbol hides no look, and a plain bars
file is not called a TradingView export for good."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

import ka_fixtures as ka
from quantwright import card, hiddenyears
from quantwright.data import recipes
from quantwright.util import Refused
from test_ka14_review_hidden_years import DATES, SPANS, Lab, nameless


def named(trades, symbol):
    return [{**t, "symbol": symbol} for t in trades]


def test_the_card_says_when_it_cannot_tell_the_market(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "adjusted.csv", nameless(lab.bars, *SPANS, times=0.9))
    out = lab.run("adjusted.csv", *DATES, opts=("--study", "gold"))
    said = ka.card(["latest", "--study", "gold", "--capital", ka.CAP], lab.home)["holdout"]
    assert "can't tell from the prices whether this is the same market" in said and said in out and not lab.looks()
    assert "no hold-out set" not in said


def test_a_card_that_ends_before_the_hidden_years_has_nothing_to_tell(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "before.csv", nameless(lab.bars, *[(i, 5, "long") for i in range(5, 200, 25)], times=0.9))
    lab.run("before.csv", "2013-01-02", "2013-12-31", opts=("--study", "gold"))
    assert ka.card(["latest", "--study", "gold", "--capital", ka.CAP], lab.home)["holdout"] == "no hold-out set"


@pytest.mark.parametrize("symbol", ["BTC-X", "NASDAQ:AAA", "AAA.B", "A/AA"])
def test_another_spelling_of_the_sealed_market_is_a_look(tmp_path, monkeypatch, symbol):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "same.csv", named(nameless(lab.bars, *SPANS), symbol))
    assert "look 1" in lab.run("same.csv", *DATES, opts=("--study", "other")) and len(lab.looks()) == 1


def test_another_name_whose_prices_say_nothing_is_another_market(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "adjusted.csv", named(nameless(lab.bars, *SPANS, times=0.9), "BBB"))
    assert "hidden years" not in lab.run("adjusted.csv", *DATES, opts=("--study", "other")) and not lab.looks()
    assert ka.card(["latest", "--study", "other", "--capital", ka.CAP], lab.home)["holdout"] == "no hold-out set"


def test_no_other_market_under_its_own_name_is_logged_as_a_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    rec, bars = hiddenyears._seals()[0], card.read_bars(lab.root / "bars.csv")
    days, rng = card._day_of(card._bar_ts(bars)), np.random.default_rng(3)
    for k in range(300):  # another market that starts at the same price and moves as much
        px = bars["close"][0] * np.exp(np.cumsum(rng.normal(0, np.std(np.diff(np.log(bars["close"]))), len(days))))
        at = np.sort(rng.choice(len(days), 40, replace=False))
        assert hiddenyears._covers(rec, "other", lab.root, "BBB", None, (days[at], px[at])) is False, k


BARS = [(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(30)]
T0 = dt.datetime(2024, 1, 2, tzinfo=dt.timezone.utc)


def _file(head, extra, stamp):
    return "\n".join([head, *(",".join([stamp(T0 + dt.timedelta(hours=i)), *map(str, b), *extra]) for i, b in enumerate(BARS))]) + "\n"


UNIX = lambda t: str(int(t.timestamp()))  # noqa: E731
FILES = {
    "mt5_python.csv": _file("time,open,high,low,close,tick_volume,spread,real_volume", ("120", "3", "0"), UNIX),
    "oanda.csv": _file("time,open,high,low,close,volume,complete", ("120", "True"), lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")),
    "spread.csv": _file("time,open,high,low,close,spread", ("3",), UNIX),
}


@pytest.mark.parametrize("name", sorted(FILES))
def test_a_file_with_columns_tradingview_never_writes_is_just_a_file(tmp_path, name):
    (tmp_path / name).write_text(FILES[name])
    assert recipes.detect(tmp_path / name) == "generic"


def test_plain_bars_are_told_how_to_come_in(tmp_path):
    p = tmp_path / "plain.csv"
    p.write_text(_file("time,open,high,low,close,volume", ("120",), UNIX))
    with pytest.raises(Refused) as e:
        recipes.detect(p)
    assert "These are the columns of a TradingView chart export, which is never catalogued." in e.value.text
    assert "If the file isn't from TradingView, add it with --recipe generic." in e.value.text
    code, out = ka.cli_run(["data", "add", str(p), "--recipe", "generic", "--answer", "symbol=AAA"], tmp_path / "home")
    assert code == 0, out
