# SPDX-License-Identifier: MIT
"""The same market under another spelling is told by its name, two markets are never taken for one by their
prices, and a look found by price says what it was matched to."""
from __future__ import annotations

import numpy as np
import pytest

import ka_fixtures as ka
from quantwright import card, hiddenyears
from test_ka14_review_hidden_years import DATES, SPANS, Lab, nameless
from test_ka21_reread import named

ADJUSTED = 0.9


def holdout(lab, study="other"):
    return ka.card(["latest", "--study", study, "--capital", ka.CAP], lab.home)["holdout"]


def sealed_as(lab, symbol):
    """The lab's seal, on a market of this name."""
    import json
    f = next((lab.home / "seals").glob("*.json"))
    f.write_text(json.dumps({**json.loads(f.read_text()), "symbol": symbol}))
    return lab


@pytest.mark.parametrize("sealed,symbol", [
    ("AAPL", "NASDAQ:AAPL"), ("BTC-USD", "BTCUSD"), ("BTCUSD", "COINBASE:BTC/USD"), ("BRK.B", "NYSE:BRK-B"), ("eur_usd", "FX:EURUSD"), ("ES", "CME_MINI:ES1!"),
    ("ESZ4", "ES")])
def test_another_spelling_is_the_same_name_whatever_the_prices(tmp_path, monkeypatch, sealed, symbol):
    lab = sealed_as(Lab(tmp_path, monkeypatch).seal(), sealed)
    ka.write(lab.root / "adjusted.csv", named(nameless(lab.bars, *SPANS, times=ADJUSTED), symbol))
    out = lab.run("adjusted.csv", *DATES, opts=("--study", "other"))
    assert "look 1" in out and "matched by price" not in out and len(lab.looks()) == 1
    assert "looked at once (set for study 'hy')" in holdout(lab)


@pytest.mark.parametrize("sealed,symbol", [("AAPL", "AAPL.US"), ("BTCUSD", "BTCUSDT"), ("BRK.A", "BRK")])
def test_a_name_inside_the_other_with_prices_that_say_nothing_is_said(tmp_path, monkeypatch, sealed, symbol):
    lab = sealed_as(Lab(tmp_path, monkeypatch).seal(), sealed)
    ka.write(lab.root / "adjusted.csv", named(nameless(lab.bars, *SPANS, times=ADJUSTED), symbol))
    out = lab.run("adjusted.csv", *DATES, opts=("--study", "other"))
    assert "can't tell from the prices whether this is the same market" in out and "can't tell" in holdout(lab) and not lab.looks()


def test_one_name_on_two_exchanges_with_other_prices_is_no_look(tmp_path, monkeypatch):
    lab = sealed_as(Lab(tmp_path, monkeypatch).seal(), "CME:ES")
    ka.write(lab.root / "utility.csv", named(nameless(ka.daily_bars(seed=9), *SPANS, times=0.02), "NYSE:ES"))
    assert "can't tell" in lab.run("utility.csv", *DATES, opts=("--study", "other")) and not lab.looks()


def test_a_blank_symbol_cell_is_no_name(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    rows = nameless(lab.bars, *SPANS, times=ADJUSTED)
    ka.write(lab.root / "blank.csv", named(rows, ""))
    ka.write(lab.root / "some.csv", [{**r, "symbol": "AAA" if i % 2 else ""} for i, r in enumerate(rows)])
    assert card.read_trades(lab.root / "blank.csv")["symbol"] is None
    assert set(card.read_trades(lab.root / "some.csv")["symbol"]) == {"AAA"}
    assert "can't tell" in lab.run("blank.csv", *DATES, opts=("--study", "other")) and not lab.looks()
    assert "look 1" in lab.run("some.csv", *DATES, opts=("--study", "third")) and "looked at once" in holdout(lab, "third")


def test_a_look_found_by_price_says_what_it_matched(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "same.csv", named(nameless(lab.bars, *SPANS), "ZZZ"))
    assert "look 1, matched by price to AAA (study 'hy')" in lab.run("same.csv", *DATES, opts=("--study", "other"))
    assert holdout(lab).endswith("looked at once, matched by price to AAA (study 'hy')")


def test_a_market_that_stands_close_by_is_said_and_no_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "close.csv", named(nameless(lab.bars, *SPANS, times=1.002), "ZZZ"))
    assert "can't tell" in lab.run("close.csv", *DATES, opts=("--study", "other")) and "can't tell" in holdout(lab) and not lab.looks()


@pytest.mark.parametrize("symbol,spans", [("ZZZ", [(i, 8, "long") for i in range(5, 380, 25)]), ("IVV", [(370 + 20 * k, 8, "long") for k in range(3)])])
def test_a_market_half_a_percent_away_is_said(tmp_path, monkeypatch, symbol, spans):
    lab = Lab(tmp_path, monkeypatch).seal()
    middle = [{**b, "open": (b["low"] + b["high"]) / 2} if i // 5 % 2 else b for i, b in enumerate(lab.bars)]  # at the open and inside the bar
    ka.write(lab.root / "near.csv", named(nameless(middle, *spans, times=1.005), symbol))
    assert "can't tell" in lab.run("near.csv", *DATES, opts=("--study", "other")) and "can't tell" in holdout(lab) and not lab.looks()


def test_one_trade_at_the_sealed_markets_own_prices_is_said(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    (t,) = named(nameless(lab.bars, (400, 3, "long")), "ZZZ")
    ka.write(lab.root / "one.csv", [{**t, "exit_price": lab.bars[403]["close"]}])
    assert "can't tell" in lab.run("one.csv", *DATES, opts=("--study", "other")) and "can't tell" in holdout(lab) and not lab.looks()
    ka.write(lab.root / "far.csv", [{**t, "entry_price": t["entry_price"] * 3, "exit_price": t["exit_price"] * 3}])
    assert "hidden years" not in lab.run("far.csv", *DATES, opts=("--study", "third")) and holdout(lab, "third") == "no hold-out set"


# ---- measured on made-up series: (low, high, open, close) a day from a path of 64 steps ----
N, K = 500, 64


def day_bars(p, dp):
    return {"at": np.arange(N), "open": np.round(p[:, 0], dp), "high": np.round(p.max(1), dp), "low": np.round(p.min(1), dp),
            "close": np.round(p[:, -1], dp), "path": p}


def market(rng, vol, start):
    steps = rng.normal(0, vol / np.sqrt(K), (N, K))
    return np.exp(np.log(start) + np.cumsum(steps.ravel()).reshape(N, K))


def tracker(rng, p, off, noise):
    e = np.zeros(N)
    for i in range(1, N):
        e[i] = 0.8 * e[i - 1] + rng.normal(0, noise)
    return p * np.exp(rng.choice([-1, 1]) * off + e[:, None])


def peg(rng, sd):
    e = np.zeros(N)
    for i in range(1, N):
        e[i] = 0.9 * e[i - 1] + rng.normal(0, 0.44 * sd)
    return np.exp(e[:, None] + rng.normal(0, 0.3 * sd, (N, K)))


def fills(rng, b, n, where, dp):
    d = np.sort(rng.choice(N, n, replace=False))
    return d, b[where][d] if where != "inside" else np.round(b["path"][d, rng.integers(0, K, n)], dp)


def says(bars, d, px):
    return hiddenyears._told(bars["at"], bars["open"], bars["low"], bars["high"], bars["close"], d, px)


MARKETS = {"stock": (0.012, 190, 2, 100), "coin": (0.03, 42000, 2, 240), "currency": (0.005, 1.09, 5, 60)}  # vol, start, decimals, fills inside


@pytest.mark.parametrize("where", ["open", "close", "inside"])
@pytest.mark.parametrize("kind", sorted(MARKETS))
def test_the_sealed_bars_own_prices_are_known_and_no_others(kind, where):
    vol, start, dp, inside = MARKETS[kind]
    rng, own, other = np.random.default_rng(5), 0, dict.fromkeys(("unrelated", "0.2%", "0.2% noisy", "0.5%"), 0)
    for _ in range(200):
        p = market(rng, vol, start)
        bars = day_bars(p, dp)
        own += says(bars, *fills(rng, bars, 6 if where != "inside" else inside, where, dp)) is True
        for name, q in {"unrelated": market(rng, vol, start), "0.2%": tracker(rng, p, 0.002, 0), "0.2% noisy": tracker(rng, p, 0.002, 0.0003),
                        "0.5%": tracker(rng, p, 0.005, 0.0003)}.items():
            for n in (6, 40, 240):
                other[name] += says(bars, *fills(rng, day_bars(q, dp), n, where, dp)) is True
    assert own >= 190 and not any(other.values()), (own, other)


@pytest.mark.parametrize("sd", [0.0003, 0.001, 0.003])
def test_two_dollar_pegs_are_never_one_market(sd):
    rng = np.random.default_rng(6)
    for k in range(200):
        bars, theirs = day_bars(peg(rng, sd), 4), day_bars(peg(rng, sd), 4)
        for where in ("open", "close", "inside"):
            for n in (6, 40, 240):
                assert says(bars, *fills(rng, theirs, n, where, 4)) is not True, (k, where, n)


@pytest.mark.parametrize("start", [0.8, 3, 9, 15, 30])
def test_a_tracker_of_a_low_priced_market_is_no_look(start):
    """A cent is a third of a percent of 3 dollars, so two markets close by write the same prices."""
    rng = np.random.default_rng(7)
    for k in range(200):
        p = market(rng, 0.012, start)
        for off, noise in ((0.002, 0), (0.002, 0.0003), (0.005, 0.0003)):
            theirs = day_bars(tracker(rng, p, off, noise), 2)
            for where in ("open", "close", "inside"):
                for n in (6, 40, 240):
                    assert says(day_bars(p, 2), *fills(rng, theirs, n, where, 2)) is not True, (k, off, where, n)
