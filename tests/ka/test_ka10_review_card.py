# SPDX-License-Identifier: MIT
"""The card's figures: cases an independent review found."""
from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pytest

import ka_fixtures as ka


def bars(days, close):
    return [{"session_date": str(d), "open": c, "high": c * 1.001, "low": c * 0.999, "close": c, "volume": 1} for d, c in zip(days, close)]


def trade(a, b, pa, pb, qty=1000, side="long", symbol="AAA"):
    return {"entry_ts": a, "exit_ts": b, "side": side, "qty": qty, "entry_price": pa, "exit_price": pb, "symbol": symbol}


def report(c) -> str:
    return "\n".join(c["report"])


def test_an_account_that_reached_zero_has_no_sharpe_and_says_the_day(tmp_path):
    days = ka.weekdays("2024-01-02", 60)
    close = [100.0] * 5 + [201.0] + [201.0 * 1.01 ** i for i in range(1, 55)]
    t = [trade(days[1], days[-1], 100.0, close[-1], side="short")]
    args = [ka.write(tmp_path / "t.csv", t), "--bars", ka.write(tmp_path / "b.csv", bars(days, close)), "--capital", ka.CAP,
            "--start", days[0], "--end", days[-1]]
    c = ka.card(["--trades", *args], tmp_path)
    assert c["metrics"]["sharpe"] is None and c["metrics"]["max_dd"] == -1.0
    assert f"The account reached zero on {days[5]}" in report(c)
    assert min(c["series"]["drawdown"]["v"]) == -1.0 and set(c["series"]["regime_year"]["values"]) == {None}
    # the same without bars: the loss is booked on the exit day
    c = ka.card(["--trades", args[0], "--capital", ka.CAP], tmp_path)
    assert c["metrics"]["sharpe"] is None and f"The account reached zero on {days[-1]}" in report(c)


def test_time_in_market_without_bars_is_a_share_of_the_stated_dates(tmp_path):
    t = [trade("2024-02-01", "2024-02-11", 10.0, 11.0)]
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", t), "--capital", ka.CAP, "--start", "2024-01-01", "--end", "2024-09-06"], tmp_path)
    assert c["metrics"]["exposure"] == pytest.approx(10 / 250, abs=1e-9)
    assert "Time in market is from your trades' own times" in report(c)


def test_a_market_that_trades_every_day_gets_a_year_of_365_days(tmp_path):
    rng = np.random.default_rng(3)
    days = [str(np.datetime64("2023-01-01") + i) for i in range(400)]
    close = list(100 * np.cumprod(1 + rng.normal(0.001, 0.02, 400)))
    t = [trade(days[0], days[399], close[0], close[399], qty=500)]
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", t), "--bars", ka.write(tmp_path / "b.csv", bars(days, close)), "--capital", ka.CAP], tmp_path)
    eq = [ka.CAP] + [ka.CAP + 500 * (x - close[0]) for x in close]
    r = np.diff(eq) / np.array(eq[:-1])
    assert c["metrics"]["sharpe"] == pytest.approx(r.mean() / r.std(ddof=1) * math.sqrt(365), abs=1e-6)
    assert c["sharpe_year_days"] == 365 and "365 days" in report(c)
    week = [(d, x) for d, x in zip(days, close) if np.is_busday(np.datetime64(d))]
    t = [trade(week[0][0], week[-1][0], week[0][1], week[-1][1], qty=500)]
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", t), "--bars", ka.write(tmp_path / "b.csv", bars(*zip(*week))), "--capital", ka.CAP], tmp_path)
    assert c["sharpe_year_days"] == 252 and "365" not in report(c)


def hourly(first: str, weeks: int):
    """An exchange week as futures trade it: Sunday 23:00 to Friday 21:00 UTC."""
    out, d = [], dt.datetime.fromisoformat(first).replace(tzinfo=dt.timezone.utc)
    for w in range(weeks):
        out += [d + dt.timedelta(days=7 * w, hours=h) for h in range(23, 23 + 118)]
    return out


def test_sunday_evening_bars_counted_as_a_day_are_said(tmp_path):
    ts = hourly("2024-01-07", 8)
    rng = np.random.default_rng(1)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.001, len(ts)))
    rows = [{"ts": int(t.timestamp()) * 10**9, "open": c, "high": c, "low": c, "close": c, "volume": 1} for t, c in zip(ts, close)]
    t = [trade(ts[0].isoformat()[:19], ts[-2].isoformat()[:19], close[0], close[-2], qty=100)]
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", t), "--bars", ka.write(tmp_path / "b.csv", rows), "--capital", ka.CAP], tmp_path)
    assert "8 Sunday evenings count as days of their own" in report(c)


def test_a_price_jump_that_looks_like_a_split_is_said(tmp_path):
    days = ka.weekdays("2024-01-02", 40)
    close = [100.0 + i * 0.1 for i in range(20)] + [25.5 + i * 0.05 for i in range(20)]
    b = ka.write(tmp_path / "b.csv", bars(days, close))
    t = ka.write(tmp_path / "t.csv", [trade(days[2], days[10], close[2], close[10], qty=100)])
    span = ["--capital", ka.CAP, "--start", days[0], "--end", days[-1]]
    c = ka.card(["--trades", t, "--bars", b, *span], tmp_path)
    assert f"On {days[20]} the price opened at 0.25 of the close before" in report(c) and "split" in report(c)
    ok = ka.write(tmp_path / "ok.csv", bars(days, [100.0 + (i % 7) for i in range(40)]))
    t = ka.write(tmp_path / "t2.csv", [trade(days[2], days[10], 102.0, 103.0, qty=100)])
    assert "split" not in report(ka.card(["--trades", t, "--bars", ok, *span], tmp_path))


def test_day_trades_on_daily_bars_are_not_shown_as_no_time_in_market(tmp_path):
    days = ka.weekdays("2024-01-02", 40)
    close = [100.0 + (i % 5) for i in range(40)]
    b = ka.write(tmp_path / "b.csv", bars(days, close))
    t = ka.write(tmp_path / "t.csv", [trade(f"{days[i]}T14:30:00", f"{days[i]}T20:00:00", close[i], close[i] * 1.001, qty=10) for i in range(5, 30)])
    c = ka.card(["--trades", t, "--bars", b, "--capital", ka.CAP, "--start", days[0], "--end", days[-1]], tmp_path)
    assert c["metrics"]["exposure"] is None
    assert "25 of 25 trades opened and closed within one daily bar" in report(c)
