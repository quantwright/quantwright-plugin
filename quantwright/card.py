# SPDX-License-Identifier: MIT
"""`qwk card --json`: the card, with mode flags and the decision-chart series as data.

The agent renders charts and reports from this JSON; the model never types a figure. Modes:
1 = the user's TradingView (never saved: no figures, no series), 2 = our data (Tiingo: no price, curve,
per-trade or per-date series), 3 = the user's own data, 4 = Sim. A card at an unlogged N shows no DSR
or PBO. A local card never carries a record link.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np

from . import __version__, cardrows, court, propreplay, records, stats, validate
from .costs import Costs
from .costs import load as load_costs  # noqa: F401  (tests and callers read card.load_costs)
from .costs import load_from as load_costs_from
from .data import contract, peek, specs
from .data.calendars import rows_while_shut
from .tradelist import OPEN, by_trade, read_trades, whole
from .util import Refused, file_sha256, lab_dir, test_dates, utc_ns, utcnow

SCHEMA = "qw-card-1"
NS = 10**9
MC_SEED = 20261125
RANDOM_CHECKS = ("Random checks: the Monte Carlo and bootstrap used seeds QuantWright issued after that commitment. "
                 "Your run record names them; anyone with the same data file can re-run it to check.")
RANDOM_CHECKS_TIINGO = ("Random checks: the Monte Carlo and bootstrap used seeds QuantWright issued after that commitment. "
                        "Your run record names them.")  # Tiingo-sourced data: the same-data-file sentence is dropped
MC_RESHUFFLES = 10000
MONTHS = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"]
MODE2_KEEP = {"cost_ladder", "dsr_vs_n", "trades_needed", "variants", "plateau"}  # no price/curve/trade/date series
SYNTHETIC = "Sim, synthetic, not market data"
# Beside the figures whenever no costs file was found. A trade list with its own pnl column is used as it
# is, often after the user's own costs, so that card says qwk took none off instead of "before costs".
# Each names the costs path the card checked ({path}), so it holds with or without --lab. Relative to
# the lab folder (LAB_COSTS), never to where the command ran, so the card's fingerprint is the same from any folder.
LAB_COSTS = ".quant/costs.toml"
NO_COSTS_FILE = "no costs file was found (no --costs given, and none at {path})"
BEFORE_COSTS = (f"Before costs: {NO_COSTS_FILE}, so no commission, slippage or other costs were taken off these "
                "figures.")
OWN_PNL_COSTS = (f"No costs taken off by qwk: {NO_COSTS_FILE}. These figures use your trade list's pnl column as it "
                 "is, with whatever costs your own backtest charged.")


COSTS_ONCE = ("qwk took these costs off your trade list's prices, once{pnl}. If those prices already carry costs, set `costs_included = true` "
              "in {path}, or they are charged twice.")
COSTS_TWICE = ("These costs look charged twice: on {n} of {of} fills your trade list's price is already about {bp:.2g} bp worse than the bar's "
               "{ref}, and {path} takes costs off again. If the list's prices carry your costs, set `costs_included = true` in {path}.")
FILLED_AGAIN = ("`fill = \"{fill}\"` in {path} filled every entry and exit again, at {at}, whatever price and time your trade list gives. At the list's own "
                "prices and times, with the same costs, the return is {own:+.1%}. That is the figure to use only if the list holds your fills and the "
                "rule knew each one before it happened: then take `fill` out of {path}. "
                "A rule that uses a bar's close can't be filled at that bar's open.")
FILLED_PAST = " Filled again, the trades no longer fit your bars. That is why the daily drawdown and buy-and-hold are missing here."
NOT_ALL_DATES = ", so the figures run from the first entry"
OTHER_MONEY = (" Not the same money: these trades put at most {share} of the account into the market at once, buy-and-hold puts in all of it. So don't say "
               "from these two returns which did better. Give the account size this rule really needs (--capital), or size the trades up.")
HOLD_FROM = "Buy-and-hold: from the first tested bar's close to the last one's. Counted from the first open, as some backtests do, it is another figure."
NO_HOLD = {"dates": "the first and last date tested aren't stated. Give both: `start` and `end` in results.json, or --start and --end",
           "bars": "it needs your bars (--bars)", "unused": "your bars weren't used"}
LEAK = ("Look-ahead found: `qwk leak-probe` changed these trades by removing what came later, at {differ} of {cuts} cuts. The figures rest on prices "
        "the rule could not have known, so there is no Deflated Sharpe, and the return and Sharpe mean nothing.")
LEAK_NONE = "Look-ahead: `qwk leak-probe` found no difference on these trades at {cuts} cut{s}; other places weren't compared."
LEAK_UNCHECKED = "Look-ahead: not checked on these trades (`qwk leak-probe`)."


def _ns(values) -> np.ndarray:
    out = []
    for v in values:
        if isinstance(v, (int, np.integer)):
            out.append(int(v))
        else:
            out.append(utc_ns(v))
    return np.array(out, dtype=np.int64)


def read_bars(path: Path) -> dict:
    t = contract.price_bars(path)
    daily = "ts" not in t.column_names
    return contract.require_increasing(contract.bars_arrays(t, daily), daily)


def _bar_ts(bars: dict) -> np.ndarray:
    return bars["ts"] if "ts" in bars else bars["session_date"].astype("datetime64[D]").astype(np.int64) * 86400 * NS


def _legs(tr: dict, costs: Costs | None, bars: dict | None, mult: float, scale: float = 1.0) -> dict:
    """Each trade as filled: entry price, entry and exit time, what it cost, and its net P&L."""
    ep, xp = tr["entry_price"].copy(), tr["exit_price"].copy()
    t_in, t_out = tr.get("entry_ts"), tr.get("exit_ts")
    if costs and not costs.costs_included and costs.fill:
        if bars is None:
            raise Refused(f"Not checked: costs.toml fill: {costs.fill} needs your bars (--bars).")
        bt = _bar_ts(bars)
        t_in, t_out = t_in.copy(), t_out.copy()
        for arr, ts in ((ep, t_in), (xp, t_out)):
            if costs.fill == "next_bar_open":
                i = np.searchsorted(bt, ts, side="right")
                if ((i >= len(bt)) & (ts < OPEN)).any():
                    raise Refused("Not checked: costs.toml fill: a trade's signal is on the last bar; there is no next bar. "
                                  "If the list already holds your fills, take `fill` out.")
                got = ts < OPEN
                arr[got], ts[got] = bars["open"][i[got]], bt[i[got]]
            else:
                i = np.searchsorted(bt, ts, side="right") - 1
                arr[:] = bars["close"][np.clip(i, 0, None)]
    gross = (xp - ep) * tr["side"] * tr["qty"] * mult
    zero = np.zeros(len(ep))
    legs = {"entry_price": ep, "exit_price": xp, "entry_ts": t_in, "exit_ts": t_out, "gross": gross,
            "entry_cost": zero, "carry": zero}
    if not costs or costs.costs_included:
        return {**legs, "pnl": tr["pnl"] if "pnl" in tr else gross}
    days = (tr["exit_ts"] - tr["entry_ts"]) / (86400 * NS)
    side_cost = [np.array([costs.per_side(px[k], tr["qty"][k], mult, scale, tr.get(col, [None] * len(ep))[k])
                           for k in range(len(ep))]) for px, col in ((ep, "spread_entry"), (xp, "spread_exit"))]
    carry = np.array([costs.carry(ep[k], tr["qty"][k], mult, tr["side"][k], float(days[k]), scale)
                      for k in range(len(ep))])
    return {**legs, "entry_cost": side_cost[0], "carry": carry, "pnl": gross - (side_cost[0] + side_cost[1] + carry)}


def _costs_in_prices(tr: dict, bars: dict | None) -> dict | None:
    """When the list's fills are nearly all worse than their bar's open (or close) by the same share, costs are already in the prices:
    {"n", "of", "bp", "ref"}, else None. A handful of fills can't tell."""
    if bars is None:
        return None
    bt = _bar_ts(bars)
    ts = np.concatenate([tr["entry_ts"], tr["exit_ts"]])
    price = np.concatenate([tr["entry_price"], tr["exit_price"]])
    paid = np.concatenate([tr["side"], -tr["side"]])  # +1 where a higher price is the worse one
    use = (ts < OPEN) & np.isfinite(price)
    at = np.clip(np.searchsorted(bt, ts[use], side="right") - 1, 0, None)
    if use.sum() < 10:
        return None
    for ref in ("open", "close"):
        was = bars[ref][at]
        worse = paid[use] * (price[use] - was) / was * 1e4
        mid = float(np.median(worse))
        same = int((np.abs(worse - mid) <= 0.25 * mid).sum()) if mid > 0.05 else 0
        if same >= 0.9 * len(worse):
            return {"n": same, "of": len(worse), "bp": mid, "ref": ref}
    return None


def _costs_note(tr: dict, costs: Costs | None, costs_path, bars: dict | None) -> str | None:
    """How often the costs file's costs came off, and what to do when the list's prices already carry them."""
    if not costs or costs.costs_included or not any(p and p.get("value", 1) for p in (costs.commission, costs.slippage, costs.spread)):
        return None
    path = Path(costs_path).name if costs_path else LAB_COSTS
    got = _costs_in_prices(tr, bars) if not costs.fill and any(p and p.get("value", 1) for p in (costs.slippage, costs.spread)) else None
    if got:
        return COSTS_TWICE.format(path=path, **got)
    if costs.fill:  # filled at the bars' own prices, whatever the list's prices carry
        return None
    return COSTS_ONCE.format(path=path, pnl="; the list's own pnl column isn't used" if "pnl" in tr else "")


def _hold_note(bh, dates: dict, given: bool, curve: dict, bars) -> str | None:
    """From where to where buy-and-hold counts, or why there is none. `given`: the run stated a first or last date, so what is wrong with them is the reason."""
    if bh is not None:
        return HOLD_FROM
    if given and not dates["stated"] and bars is not None:
        return f"Buy-and-hold: not shown. {dates['text'].partition(NOT_ALL_DATES)[0]}."
    return f"Buy-and-hold: not shown, because {NO_HOLD['bars' if bars is None else 'unused' if not curve['marked'] else 'dates']}."


def net_pnl(tr: dict, costs: Costs | None, bars: dict | None, mult: float, scale: float = 1.0) -> np.ndarray:
    return _legs(tr, costs, bars, mult, scale)["pnl"]


# ---- the daily curve ----
# The definitions behind the card's Sharpe, drawdown and every dated series:
# - Day: a UTC date that has a bar (`session_date` on daily bars).
# - Mark: at the close of the day's last bar, an open trade is worth side x qty x multiplier x (close - entry price).
#   A trade is open from its entry day to the day before its exit day; on its exit day its net P&L is booked.
# - Costs: from a costs file, the entry side's commission, slippage and spread on the entry day, borrow and financing
#   evenly over the days held, the rest on the exit day. A trade list's own pnl column doesn't say when its costs
#   were paid, so they fall on the exit day.
# - Tested dates: only the days from the run's `start` to its `end` count, both included. Without them the figures run from
#   the first entry to the last exit, and there is no buy-and-hold: the bars may hold years the run never read.
# - Still open: a trade whose exit is blank or after `end` is valued at the last tested close, with no exit cost. It is in the
#   curve and in the strategy return, not in the closed trades the per-trade figures are made from.
# - Buy and hold: the close of the first tested bar to the close of the last one.
# - Return: equity / the day before's equity - 1; the first day against the account size. The account size is fixed:
#   nothing is added or taken out.
# - Day count: every day with a bar counts, days with no position as a return of 0.
# - Sharpe: mean / sample standard deviation (n - 1) of those returns x sqrt(252), risk-free rate 0, as in the app; x sqrt(365)
#   when the bars show a market that trades every day of the week (crypto). The card says when it is 365.
# - An account at or below zero is finished: the day it got there is a return of -100%, the days after it 0, there is no
#   Sharpe, and the drawdown is -100%. The strategy return still adds up every trade in the list, and the card says so.
# - Max drawdown: the lowest day-end equity against the highest one before it (the account size to start with), so a
#   dip inside a day is not in it.
# Without bars there is nothing to mark with: P&L is booked on the exit day, on every weekday from the first entry to the
# last exit. What an open trade was worth in between is missing, so the card labels its Sharpe and drawdown CLOSED_ONLY.
DAY = 86400 * NS
CLOSED_ONLY = "from closed trades only; the real drawdown is deeper"
MARKED = "marked daily"
NO_COSTS_IN_FALL = {"before_costs": ", before costs", "qwk_took_no_costs": ", qwk took no costs off"}  # beside the drawdown, as the card says it of all
GIVE_BARS = "Give your bars (--bars) to value open trades each day."
OWN_TIMES = "Time in market is from your trades' own times."
YEAR_365 = "Sharpe: over a year of 365 days, because this market trades every day (252 days for the others)."
AT_ZERO = ("The account reached zero on {day}, so there is no Sharpe and the drawdown is -100%. The return still counts every trade in the "
           "list, also those this account could no longer have made.")
SUNDAYS = ("{n} Sunday evenings count as days of their own (a day is a UTC date with a bar). Counted by exchange session the Sharpe would "
           "be a little higher or lower.")
SPLIT = ("On {day} the price opened at {ratio:.2g} of the close before. That looks like a split in unadjusted prices: if it is one, a "
         "trade held over it shows a profit or loss that never happened.")
IN_ONE_BAR = ("{n} of {of} trades opened and closed within one daily bar, so daily bars can't show their time in market{rest}. For that "
              "figure give --bars a file of intraday bars, such as 5 or 60 minutes, of the same market and dates. The other figures don't need it.")
BARS_NOT_USED = "Your bars weren't used to value open trades: {why}."


def _day_of(ts: np.ndarray) -> np.ndarray:
    return (ts // DAY).astype("datetime64[D]")


def _first_and_last(tr: dict) -> tuple:
    """The first entry and the last exit (or the last entry, when that trade is still open)."""
    ends = np.where(tr["exit_ts"] < OPEN, tr["exit_ts"], tr["entry_ts"])
    return _day_of(tr["entry_ts"]).min(), _day_of(ends).max()


def year_of(variants: dict) -> int:
    """The days in a year for logged versions compared with each other (_variant_returns)."""
    return _year_days(np.unique(np.concatenate([v[0] for v in variants.values()])))


def _day_grid(tr: dict, bars: dict | None, tested: tuple | None = None) -> dict:
    """The curve's days, and with bars each day's low, high and last close. `open`: the trades still open at the end."""
    span = tested or _first_and_last(tr)
    first_day, last_day = (np.datetime64(x, "D") for x in span)
    still = {"open": tr["exit_ts"] > (last_day + 1).astype(np.int64) * DAY}
    if bars is None:
        days = np.arange(first_day, last_day + 1)
        return {**still, "days": days[np.is_busday(days)] if np.is_busday(days).any() else days, "close": None}
    bars = _cut(bars, first_day, last_day)
    if not len(bars["close"]):
        return {**still, "days": np.array([], dtype="datetime64[D]"), "close": None}
    bt = _bar_ts(bars)
    days, first = np.unique(_day_of(bt), return_index=True)
    last = np.append(first[1:], len(bt)) - 1
    return {**still, "days": days, "bars": bars, "close": bars["close"][last], "open_px": bars["open"][first], "low": np.minimum.reduceat(bars["low"], first),
            "high": np.maximum.reduceat(bars["high"], first)}


def _year_days(days: np.ndarray) -> int:
    """Trading days in a year: 365 when the curve's days hold (nearly) every Saturday and Sunday, else 252."""
    weekend = int((~np.is_busday(days)).sum())
    return 365 if len(days) >= 14 and weekend / len(days) > 0.25 else 252


def _about_the_days(curve: dict, tr: dict) -> list[str]:
    """What the reader has to know about the days behind the figures, each only when it is so."""
    days, out = curve["days"], []
    if curve["zero_on"] is not None:
        out.append(AT_ZERO.format(day=curve["zero_on"]))
    if _year_days(days) == 365:
        out.append(YEAR_365)
    if not curve["marked"]:
        return out
    weekday = (days.astype(np.int64) + 3) % 7  # 1970-01-01 was a Thursday; 0 is Monday
    if (weekday == 6).sum() > 1 and not (weekday == 5).any():
        out.append(SUNDAYS.format(n=int((weekday == 6).sum())))
    ratio = curve["open_px"][1:] / curve["close"][:-1]
    for i in np.flatnonzero((ratio < 0.55) | (ratio > 1.9)):  # 2 for 1 or more, either way, to within 4%
        k = max(ratio[i], 1 / ratio[i])
        if abs(k / round(k) - 1) < 0.04:
            out.append(SPLIT.format(day=days[i + 1], ratio=ratio[i]))
            break
    if "session_date" in curve["bars"]:
        one_day, of = _day_of(tr["entry_ts"]) == _day_of(tr["exit_ts"]), by_trade(tr)
        inside, n = sum(bool(one_day[ks].all()) for ks in of), len(of)
        if inside:
            out.append(IN_ONE_BAR.format(n=inside, of=n, rest="" if inside == n else ", so the figure leaves them out"))
    return out


def _cut(bars: dict, first_day, last_day) -> dict:
    d = _day_of(_bar_ts(bars))
    keep = (d >= first_day) & (d <= last_day)
    return {k: v[keep] for k, v in bars.items()}


def _cannot_mark(tr: dict, legs: dict, grid: dict) -> str | None:
    """Why these bars can't value these trades day by day, or None."""
    if tr["symbol"] and len(set(tr["symbol"])) > 1:
        return "the trade list holds several symbols and the bars are one market"
    days, closed = grid["days"], ~grid["open"]
    if not len(days):
        return "they hold no bar on the tested dates"
    d_in, d_out = _day_of(legs["entry_ts"]), _day_of(legs["exit_ts"][closed])
    if d_in.min() < days[0] or (closed.any() and d_out.max() > days[-1] + 1):  # + 1: an exit stamped at midnight, the last bar's end
        return f"they run from {days[0]} to {days[-1]} and don't cover every trade"
    off = []  # how far each fill is outside its day's range, as a share of the price
    for px, d in ((legs["entry_price"], d_in), (legs["exit_price"][closed], d_out)):
        i = np.clip(np.searchsorted(days, d), 0, len(days) - 1)
        off.append(np.maximum(np.maximum(grid["low"][i] - px, px - grid["high"][i]), 0) / np.abs(px))
    off[0][closed] = np.maximum(off[0][closed], off[1])
    off = off[0]
    if (off > 0.2).any() or (off > 0.02).mean() > 0.1:  # one far-off fill, or many a little off (adjusted prices)
        return f"{int((off > 0.02).sum())} of {len(off)} trades have a price outside the bars' range that day"
    if legs["pnl"] is tr.get("pnl") and not _same_units(legs["pnl"][closed], legs["gross"][closed]):
        return "the trade list's pnl column doesn't match its prices times its quantity"
    return None


def _same_units(pnl: np.ndarray, gross: np.ndarray) -> bool:
    """Whether a pnl column moves one for one with price x quantity (costs apart). Lots, a point value or another
    currency make it move by some other factor, and then an open trade can't be valued from prices."""
    if len(pnl) < 2 or np.ptp(gross) == 0:
        return True
    dev = gross - gross.mean()
    return bool(abs((dev * pnl).sum() / (dev ** 2).sum() - 1) <= 0.1)


def daily_equity(legs: dict, tr: dict, capital: float, grid: dict, mult: float):
    """(day-end equity, daily returns) on the grid's days, by the definitions above."""
    days, close = grid["days"], grid["close"]
    i_in, i_out = (np.clip(np.searchsorted(days, _day_of(legs[k])), 0, len(days) - 1) for k in ("entry_ts", "exit_ts"))
    still = grid.get("open", np.zeros(len(i_in), dtype=bool))
    i_out = np.where(still, len(days), i_out)  # never booked: valued on every day to the last
    booked = np.zeros(len(days))
    np.add.at(booked, i_out[~still], legs["pnl"][~still])
    eq = capital + np.cumsum(booked)
    if close is not None:
        ends = (days.astype(np.int64) + 1) * DAY
        for k in np.flatnonzero(i_out > i_in):
            on = slice(i_in[k], i_out[k])
            held = np.clip((ends[on] - legs["entry_ts"][k]) / (legs["exit_ts"][k] - legs["entry_ts"][k]), 0, 1)
            eq[on] += (tr["side"][k] * tr["qty"][k] * mult * (close[on] - legs["entry_price"][k])
                       - legs["entry_cost"][k] - legs["carry"][k] * held)
    prev = np.concatenate([[capital], eq[:-1]])
    zero = np.flatnonzero(eq <= 0)
    rets = eq / np.where(prev > 0, prev, 1.0) - 1.0
    if len(zero):
        rets[zero[0]], rets[zero[0] + 1:] = -1.0, 0.0
    return eq, rets


PART_READ = ("Of the trades left out, {n} had another exit that qwk could read: that exit's money is in the return, and the trade is in no count "
             "or per-trade figure.")


def _open_text(n: int, valued: bool, partly: int = 0) -> str:
    """`partly`: how many of the open trades had closed a part."""
    what = f"{n} trade{'s were' if n != 1 else ' was'} still open at the end of the test, not in the trade count"
    if partly and not valued:
        whose = "Its closed parts" if n == 1 else f"The closed parts of {partly} of them"
        return f"{what}. {whose} are in the return; what was still open isn't: no bars to value it with."
    return what + (": valued at the last tested close, with no exit cost." if valued else " and not in the return: no bars to value it with.")


def _curve(tr: dict, legs: dict, bars: dict | None, capital: float, mult: float, tested: tuple | None = None) -> dict:
    """The daily curve, marked with the bars when they fit these trades, else made from closed trades only."""
    grid = _day_grid(tr, bars, tested)
    why = _cannot_mark(tr, legs, grid) if bars is not None else None
    if why:
        grid = _day_grid(tr, None, tested)
    eq, rets = daily_equity(legs, tr, capital, grid, mult)
    return {**grid, "eq": eq, "rets": rets, "marked": grid["close"] is not None, "bars_not_used": why,
            "zero_on": grid["days"][np.flatnonzero(eq <= 0)[0]] if (eq <= 0).any() else None}


def _dates(tr: dict, start, end) -> tuple[tuple | None, dict]:
    """The tested dates the card uses, or None, and what it says about them."""
    tested = test_dates(start, end) if start or end else None
    note = "Test dates not stated"
    if (start or end) and not tested:
        note = "The test dates weren't read (give both as YYYY-MM-DD, the first one first)"
    if tested:
        d = _day_of(tr["entry_ts"][[ks[0] for ks in by_trade(tr)]])
        out = int(((d < np.datetime64(tested[0])) | (d > np.datetime64(tested[1]))).sum())
        if not out:
            return tested, {"start": tested[0], "end": tested[1], "stated": True, "text": f"{tested[0]} to {tested[1]}, as the run states"}
        tested, note = None, f"{out} trade{'s' if out != 1 else ''} entered outside the stated dates ({tested[0]} to {tested[1]})"
    a, b = map(str, _first_and_last(tr))
    return None, {"start": a, "end": b, "stated": False,
                  "text": f"{note}{NOT_ALL_DATES} ({a}) to the last exit ({b}) and there is no buy-and-hold "
                          "figure"}


def _most_at_once(tr: dict, mult: float) -> float:
    """The largest sum of open positions, each at its entry price, in account money. Trades that open and close at one moment (dates
    without a time) count as open together."""
    size = np.abs(tr["entry_price"] * tr["qty"] * mult)
    at = np.concatenate([tr["entry_ts"], tr["exit_ts"]])
    order = np.lexsort((np.concatenate([np.ones(len(size)), 2 * (tr["entry_ts"] == tr["exit_ts"])]), at))  # at one moment: exits, entries, then what opened there
    return float(np.cumsum(np.concatenate([size, -size])[order]).max(initial=0.0))


def _exposure(tr: dict, bars: dict | None, tested: tuple | None = None) -> float | None:
    """The share of the bars a trade was open on; without bars, of the time from the first to the last tested date (the first
    entry to the last exit when no dates are stated)."""
    if bars is not None:
        if "session_date" in bars and (_day_of(tr["entry_ts"]) == _day_of(tr["exit_ts"])).all():
            return None  # every trade inside one daily bar: 0% would be wrong
        bt = _bar_ts(bars)
        inpos = np.zeros(len(bt), dtype=bool)
        for a, b in zip(tr["entry_ts"], tr["exit_ts"]):
            inpos[(bt >= a) & (bt < b)] = True
        return float(inpos.mean())
    span = tr["exit_ts"].max() - tr["entry_ts"].min()
    if tested:
        a, b = (np.datetime64(x, "D").astype(np.int64) for x in tested)
        span = max(span, int(b - a + 1) * DAY)
    if span <= 0:
        return None
    iv = sorted(zip(tr["entry_ts"], tr["exit_ts"]))
    tot, cur_a, cur_b = 0, iv[0][0], iv[0][1]
    for a, b in iv[1:]:
        if a > cur_b:
            tot += cur_b - cur_a
            cur_a, cur_b = a, b
        else:
            cur_b = max(cur_b, b)
    tot += cur_b - cur_a
    return float(tot / span)


def _r(x, nd=12):
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return None
    return round(float(x), nd)


def _costs_input(costs_path, lab) -> str | None:
    """The --costs file (and --bars, with a run id) as the card stores it (the card's result_hash covers it), never relative to where the
    command ran: relative to the lab folder when the file is inside it, else its absolute resolved path, with the home
    folder written `~` so a shared card names no user. The commitment manifest's costs_sha256 covers the content."""
    if not costs_path:
        return None
    f, root = Path(costs_path).resolve(), lab_dir(lab).parent.resolve()
    for base, lead in ((root, ""), (Path.home().resolve(), "~/")):
        try:
            return lead + f.relative_to(base).as_posix()
        except ValueError:
            continue
    return f.as_posix()


def costs_input_path(stored: str, lab) -> Path:
    """The file a card's inputs.costs names: `~/...` under home, an absolute path as is, else in the lab."""
    p = Path(stored).expanduser()
    return p if p.is_absolute() else lab_dir(lab).parent / p


def _rule_sheet(rs: dict, pnl) -> dict:
    """The Rule sheet: the rule's hash, a band, and the user's own typed words, shown as typed."""
    from . import analysis
    out = {"rule_hash": None, "band_text": None, "decision_text": rs.get("decision_text"),
           "size_typed": f"{rs['size_typed']} (typed by you)" if rs.get("size_typed") else None,
           "review_date": rs.get("review_date")}
    if rs.get("rule_file"):
        out["rule_hash"] = file_sha256(Path(rs["rule_file"]))[:8]
    if rs.get("band_text"):
        out["band_text"] = f"a band you set: {rs['band_text']}"
    else:
        b = analysis.streak_band(pnl)["band"]
        if b:
            x = b["losing_streak"]
            out["band_text"] = f"{analysis.BAND_LABEL}: losing streak {x['p5']:g} to {x['p95']:g} trades"
    if out["review_date"]:
        try:
            dt.date.fromisoformat(out["review_date"])
        except ValueError:
            raise Refused("--review-date must be YYYY-MM-DD. Nothing was made.")
    return out


def _holdout_text(mode: int, study: str, lab, trades: dict, bars: Path | None = None, end: str | None = None) -> str:
    """A Sim keeps its last bars back (qwk sim); on your own data it is the study's hidden years and the looks at them."""
    if mode != 4:
        from . import hiddenyears
        symbol, fills = hiddenyears.symbol_of(trades), hiddenyears.fills_of(trades)
        days, end = hiddenyears.days_of(trades), str(end)[:10] if end else None
        if hidden := hiddenyears.of(study, lab, symbol, bars, fills):
            stray = hiddenyears.reached(hidden["date"], days, end, bars)[1]
            return hidden["text"] + (f"; {stray}" if stray else "")
        return hiddenyears.untold(study, days, end, lab, symbol, bars, fills) or hiddenyears.not_known(lab) or "no hold-out set"
    looks = sum(1 for e in records.read(lab) if e.get("kind") == "holdout_look" and e.get("study") == study)
    if looks == 0:
        return "self-sealed, not looked at"
    return "self-sealed, looked at once" if looks == 1 else f"self-sealed, looked at {looks} times (no longer a hold-out)"


def tries_block(logged: int, typed: int | None, broken: str | None = None) -> dict:
    """The tries a card counts, and its words. `broken`: records.changed_by_hand."""
    block = _tries_block(logged, typed)
    return {**block, "text": f"{block['text']}; {broken}"} if broken else block


def _tries_block(logged: int, typed: int | None) -> dict:
    typed = typed or 0
    n = max(logged, typed)
    if n == 0:
        return {"label": "not logged", "n": None, "logged": 0, "typed": None,
                "text": "not logged: type your tries (--tries-declared)"}
    if typed > logged:  # whichever is larger, never their sum: the same search may be in both
        return {"label": "typed", "n": n, "logged": logged, "typed": typed,
                "text": f"{typed} typed by you ({logged} logged in this study on your machine)"}
    text = f"{logged} logged in this study on your machine"
    if 0 < typed < logged:  # a typed number below the count is shown, not used
        text = f"You typed {typed}; {logged} logged in this study on your machine; {logged} used."
    return {"label": "logged", "n": n, "logged": logged, "typed": typed or None, "text": text}


def _logged_bars(ev: dict) -> dict | None:
    """The bars file a version was logged with, or None when it names none, or one that changed or is gone. One that isn't in a shape qwk reads
    is refused."""
    own = (ev.get("result") or {}).get("bars")
    if not own or not Path(own["path"]).exists() or file_sha256(Path(own["path"])) != own["sha256"]:
        return None
    return read_bars(Path(own["path"]))


def _converted_bars(raw: str) -> dict | None:
    """The bars `qwk data add` made from the vendor's file with this sha256. None when there are none, or more than one market or bar size came
    out of it: which one a version traded isn't known."""
    from .data import catalog
    made = catalog.made_from(raw)
    return read_bars(made[-1][1] / "bars.parquet") if len({m["ds_id"] for m, _ in made}) == 1 else None


def _venue_of(bars_path: Path) -> str | None:
    """The exchange named when this file, or the vendor's file it is, was added to the catalogue; None when it wasn't, or two were."""
    from .data import catalog
    beside = Path(bars_path).resolve().parent / "manifest.json"
    try:
        made = [json.loads(beside.read_text(encoding="utf-8"))] if beside.is_file() else [m for m, _ in catalog.made_from(file_sha256(Path(bars_path)))]
        venues = {m.get("venue") for m in made}
        return venues.pop() if len(venues) == 1 else None
    except (OSError, ValueError, AttributeError, Refused):
        return None


def _variant_returns(study: str, lab, capital_default, bars: dict | None = None,
                     tested: tuple | None = None) -> tuple[dict, dict]:
    """({run id: (days, daily returns, params, label)}, how many of the study's versions that is, and why not the rest).

    Versions are compared over the same tested dates only: the card's, else the dates most versions state. A version
    that states other dates (the one hidden-years run, say) is left out. One version is what the try count counts once."""
    latest = {records.version_key(e): e for e in records.read(lab) if e.get("study") == study and e.get("kind") == "version"
              and e.get("counted") is not False}
    stated = {k: test_dates(t.get("start"), t.get("end")) for k, e in latest.items() if (t := e.get("tested") or {})}
    if tested is None and stated:
        tested = max(stated.values(), key=list(stated.values()).count)
    out, why, closed, left, refused, no_bars = {}, Counter(), 0, 0, [], 0
    number = {k[1]: i + 1 for i, k in enumerate(records.tries_of(e for e in records.read(lab) if e.get("study") == study))}  # as `qwk run` said it
    for key, ev in latest.items():
        kept = (ev.get("result") or {}).get("trades")
        if not kept:
            continue
        p, cap = Path(kept["path"]), ev.get("capital") or capital_default
        if not p.exists() or file_sha256(p) != kept["sha256"]:
            why["with a trade list that changed or is gone"] += 1
            continue
        if not cap:
            why["with no account size (--capital)"] += 1
            continue
        try:
            tr = read_trades(p, open_ok=True)
        except Refused:  # it stays a version tried, and the others are compared without it
            refused.append(str(number.get(key, ev["run_id"])))
            continue
        dates = _dates(tr, *(tested or (None, None)))[0]
        if not len(tr["entry_ts"]) or (tested and (stated.get(key, tested) != tested or dates is None)):
            why["over other dates" if len(tr["entry_ts"]) else "with no trades"] += 1
            continue
        mult = specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0
        try:
            own = _logged_bars(ev) or bars  # the bars logged with the version, else the ones given now
        except Refused:  # the vendor's file as it came: only its own converted copy holds the same bars
            own = _converted_bars(ev["result"]["bars"]["sha256"])
            no_bars += own is None
        curve = _curve(tr, _legs(tr, None, None, mult), own, cap, mult, dates)
        if curve["zero_on"] is not None:
            why["whose account reached zero"] += 1
            continue
        closed += not curve["marked"]
        left += tr.left_out
        out[ev["run_id"]] = (curve["days"], curve["rets"], ev.get("params") or {}, records.tidy(ev["label"], lab))
    n = records.logged_versions(study, lab)
    if n - len(out) - sum(why.values()) - len(refused) > 0:
        why["with no trade list"] = n - len(out) - sum(why.values()) - len(refused)
    rest = [f"{k} {w}" for w, k in why.items()]
    if refused:
        rest.append(f"version {refused[0]}, a trade list qwk can't read" if len(refused) == 1 else
                    f"versions {', '.join(refused[:-1])} and {refused[-1]}, trade lists qwk can't read")
    rest = ", ".join(rest)
    if no_bars and closed:
        closed = (f"{closed} from closed trades only: the bars of {no_bars} can't be read as they are, and your catalogue doesn't hold exactly one "
                  "converted copy of them (`qwk data add <file> --recipe auto` makes it)")
    elif closed:
        closed = f"{closed} from closed trades only"
    return out, {"read": len(out), "logged": n, "text": f"{len(out)} of {n} versions read"
                 + (f" (left out: {rest})" if rest else "") + (f", {closed}" if closed else "")
                 + (f"; {left} trade{'s' if left != 1 else ''} left out" if left else ""), **({"trades_left_out": left} if left else {})}


def variant_labels(variants: dict) -> list[str]:
    """Each version's label, with its run id where two versions share one."""
    labels = [v[3] for v in variants.values()]
    return [f"{lab} ({rid})" if labels.count(lab) > 1 else lab for rid, lab in zip(variants, labels)]


def variant_matrix(variants: dict) -> np.ndarray:
    """Daily returns of each logged version on one date grid (a day a version didn't trade is 0)."""
    grid = np.unique(np.concatenate([v[0] for v in variants.values()]))
    mat = np.zeros((len(grid), len(variants)))
    for j, v in enumerate(variants.values()):
        mat[np.searchsorted(grid, v[0]), j] = v[1]
    return mat


def build(trades_path: Path, *, capital: float | None, bars_path: Path | None = None, costs_path: Path | None = None,
          study: str = "default", tries_declared: int | None = None, mode: int = 3, title: str | None = None,
          source: str | None = None, run_id: str | None = None, lab=None, holdout: str | None = None,
          licence_row: str | None = None, attribution: str | None = None, made_by: str | None = None,
          multiplier_override: float | None = None, now: dt.datetime | None = None,
          rule_sheet: dict | None = None, prop: dict | None = None, seed_ids: list[str] | None = None,
          server_seed: str | None = None, start: str | None = None, end: str | None = None, overrides: dict | None = None) -> dict:
    now = now or utcnow()
    made_at = now.strftime("%Y-%m-%d %H:%M UTC")
    base = {"schema": SCHEMA, "kit_version": __version__, "mode": mode, "dataset_from_tradingview_export": False,
            "title": title or f"Study {study}", "run_id": run_id, "made_at": made_at, "record_url": None}
    if peek.fingerprint(Path(trades_path)) in ("tradingview_trades", "tradingview_chart") or mode == 1:
        base.update(mode=1, dataset_from_tradingview_export=True, data={"source": "TradingView export"},
                    tries=tries_block(0, None), holdout="not applicable", assumptions={"text": "not applicable"},
                    metrics=None, rule_sheet=None, series={},
                    note="TradingView results are shown on your screen, not recorded or saved (TradingView's terms).")
        return base
    if mode not in (2, 3, 4):
        raise Refused("mode must be 1, 2, 3 or 4.")
    if not capital or capital <= 0:
        raise Refused("A card needs your account size for returns: --capital <amount>. Nothing was made.")
    tr = read_trades(Path(trades_path), open_ok=True)
    if len(tr["entry_ts"]) == 0:
        raise Refused("The trade list is empty. Nothing was made.")
    bars = read_bars(Path(bars_path)) if bars_path else None
    costs = load_costs_from(costs_path, lab)  # only the explicit flag refuses; no default file is no costs
    sym = tr["symbol"][0] if tr["symbol"] else (source or "")
    fut = specs.future(sym) if sym else None
    mult = multiplier_override if multiplier_override else (fut[1] if fut else 1.0)
    if costs and costs.slippage and "multiplier" in costs.slippage and fut and costs.slippage["multiplier"] != fut[1]:
        raise Refused(f"Not checked: costs.toml slippage.multiplier: {costs.slippage['multiplier']:g} differs from "
                      f"{specs.root_of(sym)}'s {fut[1]:g} in qwk's contract-spec table.")

    tested, dates = _dates(tr, start, end)
    legs = _legs(tr, costs, bars, mult)
    curve = _curve(tr, legs, bars, capital, mult, tested)
    filled = []
    if costs and not costs.costs_included and costs.fill:
        listed = _curve(tr, _legs(tr, dataclasses.replace(costs, fill=None), bars, mult), bars, capital, mult, tested)
        filled = [FILLED_AGAIN.format(fill=costs.fill, path=Path(costs_path).name if costs_path else LAB_COSTS, own=listed["eq"][-1] / capital - 1.0,
                                      at="the next bar's open" if costs.fill == "next_bar_open" else "its bar's close")
                  + (FILLED_PAST if listed["marked"] and not curve["marked"] else "")]
    eq, rets = curve["eq"], curve["rets"]
    everything, still = tr, curve["open"]
    if still.any():
        tr = {k: (v if v is None else [x for x, o in zip(v, still) if not o] if isinstance(v, list) else v[~still]) for k, v in tr.items()}
    # The curve has each exit's money on its own day. Per-trade figures are of closed trades, one entry with all its exits each
    trades = whole(everything, legs["pnl"], still | everything.waiting)
    groups = by_trade(everything)
    left_open, partly = sum(still[ks].any() for ks in groups), sum(still[ks].any() and not still[ks].all() for ks in groups)
    unread = sum(everything.waiting[ks].any() and not still[ks].any() for ks in groups)
    pnl = trades["net"]
    per_trade = pnl / capital
    checked = LAB_COSTS  # the default file looked for (no --costs given), relative to the lab folder
    logged = records.logged_tries(study, lab)
    typed = max(tries_declared or 0, records.declared_tries(study, lab) or 0) or None  # qwk tries-declared
    tries = tries_block(logged, typed, records.changed_by_hand(lab))
    n_used = tries["n"]
    summ = stats.per_trade_summary(list(per_trade), n_used or 1)
    dd = [max(x, -1.0) for x in stats.drawdown_path([capital] + list(eq))[1:]]
    year = _year_days(curve["days"])
    sharpe = stats.annualised_sharpe(list(rets), year)
    bh = None
    if curve["marked"] and tested:
        bh = float(curve["bars"]["close"][-1] / curve["bars"]["close"][0] - 1.0)
        a, b = curve["days"][0], curve["days"][-1]
        if max(a - np.datetime64(tested[0]), np.datetime64(tested[1]) - b).astype(int) > 7:  # more than a holiday week
            dates["text"] += f"; your bars hold {a} to {b} of them, and the figures cover those days"
    share = _most_at_once(everything, mult) / capital
    variants, read = _variant_returns(study, lab, capital, bars, tested) if logged else ({}, None)
    from . import leakprobe
    probed = leakprobe.said_of(everything, lab)
    leak = bool(probed and probed["differ"])
    pbo = None
    if n_used and len(variants) >= stats.PBO_MIN_VERSIONS:
        pbo = stats.pbo_cscv(variant_matrix(variants))

    while_shut = []
    if mode != 4 and curve["marked"] and "session_date" in curve["bars"] and (said := rows_while_shut(_venue_of(bars_path), curve["days"], sym)):
        while_shut = [said]
    last = (curve["days"][-1].astype(np.int64) + 1) * DAY  # an open trade counts up to the last tested day
    metrics = {
        "sharpe": _r(sharpe), "max_dd": _r(min(dd)), "trades": int(len(pnl)),
        "strategy_return": _r(eq[-1] / capital - 1.0), "buy_hold_return": _r(bh), "exposure": _r(_exposure({**everything, "exit_ts": np.where(still, last, everything["exit_ts"])}, curve.get("bars"), tested)),
        "open_trades": int(left_open),
        "dsr": _r(summ["dsr"]) if (summ and n_used and not leak) else None, "pbo": _r(pbo) if n_used else None,
        "psr": _r(summ["psr"]) if summ and not leak else None,
        "sharpe_per_trade": _r(summ["sharpe_per_trade"]) if summ else None,
    }
    if mode == 4:
        data_source = SYNTHETIC
    else:
        data_source = source or "your own data"
    card = dict(base)
    card.update({
        "data": {"source": data_source, "licence_row": "sim" if mode == 4 else (licence_row or "unknown"),
                 "attribution": SYNTHETIC if mode == 4 else (attribution or "Source unknown: where is this file from?"),
                 "made_by": made_by},
        "futures": bool(fut),
        "dividends": None if (fut or mode == 4) else "dividends unknown: no corporate-actions table",
        "multiplier": {"value": mult, "source": "override (typed by you)" if multiplier_override else
                       ("qwk's contract-spec table" if fut else "1 (not a listed future)")},
        "tries": tries,
        **({"versions_read": read} if read else {}),
        **({"pbo_note": f"not computed: it {stats.PBO_NEEDS}"} if n_used and pbo is None else {}),
        "dates": dates,
        "holdout": holdout or _holdout_text(mode, study, lab, everything, bars_path, end),
        "assumptions": {"text": (costs.text() if costs else "Fills and costs are your own; not checked.") +
                        f"{' Account' if costs is None or costs.costs_included else '; account'} size {capital:g} (yours)"},
        "cost_flags": costs.flags() if costs else [],
        **({"costs_note": n} if (n := _costs_note(everything, costs, costs_path, bars)) else {}),
        **({"buy_hold_note": n + (OTHER_MONEY.format(share=f"{share:.0%}" if share >= 0.01 else "under 1%") if bh is not None and share < 0.5 else "")}
           if (n := _hold_note(bh, dates, bool(start or end), curve, bars)) else {}),
        **({"look_ahead": n} if (n := LEAK.format(**probed) if leak else
                                 LEAK_NONE.format(cuts=probed["cuts"], s="s" if probed["cuts"] != 1 else "") if probed else
                                 LEAK_UNCHECKED if run_id else None) else {}),
        **(({"qwk_took_no_costs": OWN_PNL_COSTS.format(path=checked)} if "pnl" in tr else
            {"before_costs": BEFORE_COSTS.format(path=checked)}) if costs is None else {}),
        "metrics": metrics,
        "luck": {k: cardrows.luck_words(metrics[k], n) for k, n in (("psr", 1), ("dsr", int(n_used or 1))) if metrics[k] is not None},
        "sharpe_year_days": year,
        "drawdown_basis": (MARKED if curve["marked"] else CLOSED_ONLY)
                          + (NO_COSTS_IN_FALL["qwk_took_no_costs" if "pnl" in tr else "before_costs"] if costs is None else ""),
        "notes": everything.notes + filled + ([PART_READ.format(n=unread)] if unread else []) + _about_the_days(curve, everything) + while_shut,
        **({"open_at_end": _open_text(left_open, curve["marked"], partly)} if still.any() else {}),
        **({"bars_not_used": BARS_NOT_USED.format(why=curve["bars_not_used"])} if curve["bars_not_used"] else {}),
        "rule_sheet": _rule_sheet(rule_sheet, pnl) if rule_sheet else None,
        "inputs": {"costs": _costs_input(costs_path, lab), "tries_declared": tries_declared,
                   "multiplier_override": multiplier_override, **(overrides or {})},
        "series": {},
    })
    b = block_weeks(trades)
    card["court_block"] = {"weeks": b, "text": court.BLOCK_TEXT.format(b=b)}
    # under the court's 30 trades, or a found look-ahead: the app's code and line (lib/core/cannotJudge.ts)
    cannot = court.cannot_judge_of("few_trades" if len(pnl) < court.MIN_TRADES else None, leak)
    if cannot:
        card["cannot_judge"] = cannot
    # Win rate, profit factor and expectancy of the returns on notional, with their tags
    card["noise"] = cardrows.noise_block(list(pnl / (trades["entry_price"] * trades["qty"] * mult)))
    amb = same_bar_row(everything, bars, trades["rows"])
    if amb:
        card["same_bar"] = amb
    # Borrow and financing, as the amounts taken from these results, only when they applied
    if costs and not costs.costs_included and (costs.borrow or costs.financing):
        bare = dataclasses.replace(costs, commission=None, slippage=None, spread=None, borrow=None, financing=None)
        gross_ = net_pnl(tr, bare, bars, mult)
        carry, words = {}, []
        for name in ("borrow", "financing"):
            if getattr(costs, name):
                amt = float(np.sum(gross_ - net_pnl(tr, dataclasses.replace(bare, **{name: getattr(costs, name)}), bars, mult)))
                if amt > 0:
                    carry[name] = amt
                    sides = {"long": "longs", "short": "shorts", "both": "every position"}
                    on = "shorts" if name == "borrow" else sides[costs.financing.get("side", "long")]
                    words.append(f"{'stock borrow' if name == 'borrow' else 'financing'} on {on} {amt:,.2f}")
        if carry:
            card["carry_costs"] = {**carry, "text": "Carry costs taken from these results, in your trade list's "
                                   f"currency: {'; '.join(words)}. Each is your stated yearly rate over the calendar "
                                   "days each trade was held."}
    card["series"] = _series(trades, everything, pnl, per_trade, curve, dd, costs, bars, mult, capital, summ, n_used, variants,
                             int(server_seed[:16], 16) if server_seed and seed_ids else MC_SEED)
    if leak:
        card["series"].pop("dsr_vs_n", None)
    if seed_ids and server_seed:  # the Monte Carlo above used a seed QuantWright issued
        tiingo = "tiingo" in str(licence_row or "").lower()
        card["random_checks"] = {"seed_ids": sorted(seed_ids), "text": RANDOM_CHECKS_TIINGO if tiingo else RANDOM_CHECKS}
    from . import seal  # the hidden years' one footer line, when this study has them
    sealed = seal.card_footer(study, lab=lab)
    if sealed:
        card["sealed"] = sealed
    if prop:  # the prop_pass series, only when the user typed a firm's rules
        card["series"]["prop_pass"] = propreplay.series(trades["parts"], prop["rules"], prop["levels"])
    return with_report(apply_mode(card))  # after the mode rules, so the report holds only what the mode shows


REPORT_ORDER = ("tries", "trades", "costs", "hold_out")


def report_lines(card: dict) -> list[str]:
    """The report's first lines, in the order strategy-card reports them (tries, trades, costs,
    hold-out), then what limits the figures, each copied from the card's own fields, so the agent copies one block
    instead of remembering an order."""
    trades = ([f"Trades: {card['metrics']['trades']}" + "".join(f" ({c['text']})" for c in card.get("cannot_judge") or [])]
              if card.get("metrics") else [])  # a mode that drops the figures drops this line too
    flags = card.get("cost_flags") or []
    costs = f"Costs: {card['assumptions']['text']}" + (f" (flags: {', '.join(flags)})" if flags else "")
    no_costs = card.get("before_costs") or card.get("qwk_took_no_costs")
    before = [no_costs] if trades and no_costs else []  # right after the figures
    if trades and card.get("look_ahead"):
        before.insert(0, card["look_ahead"])
    notes = [card["costs_note"]] if trades and card.get("costs_note") else []
    if trades and str(card.get("drawdown_basis")).startswith(CLOSED_ONLY):
        notes.append(f"Sharpe and drawdown: {CLOSED_ONLY}. {card.get('bars_not_used') or GIVE_BARS} {OWN_TIMES}")
    if trades and card.get("open_at_end"):
        notes.append(card["open_at_end"])
    v = card.get("versions_read")
    if trades and v and (v["read"] < v["logged"] or v.get("trades_left_out")):
        notes.append(f"Versions: {v['text']}.")
    if trades and card.get("dates"):
        notes.append(f"Dates: {card['dates']['text']}.")
    if trades and card.get("buy_hold_note"):
        notes.append(card["buy_hold_note"])
    if trades and not card.get("cannot_judge") and (card.get("luck") or {}).get("dsr"):
        notes.append(f"Deflated Sharpe {card['metrics']['dsr']:.2f}: {card['luck']['dsr']}")
    if trades:
        notes += card.get("notes") or []
    return [f"Tries: {card['tries']['text']}", *trades, *before, costs, f"Hold-out: {card['holdout']}", *notes]


def with_report(card: dict) -> dict:
    """The card with `report` placed right after its header fields, where a reader meets it first."""
    head = [k for k in ("schema", "kit_version", "mode", "dataset_from_tradingview_export", "title", "run_id",
                        "made_at", "record_url") if k in card]
    return {**{k: card[k] for k in head}, "report": report_lines(card), **{k: v for k, v in card.items() if k not in head}}


def same_bar_row(tr: dict, bars: dict | None, trades: list) -> dict | None:
    """The same-bar row: trades (each one's rows) whose stop and target (the trade list's `stop` and `target` columns) were both
    inside the bar they, or a part of them, exited on. Needs the bars; no row without both columns or when no trade counts."""
    if bars is None or "stop" not in tr or "target" not in tr:
        return None
    exit_bars = np.clip(np.searchsorted(_bar_ts(bars), tr["exit_ts"], side="right") - 1, 0, None)
    amb = sum(cardrows.same_bar(exit_bars[ks], tr["stop"][ks], tr["target"][ks], bars["high"], bars["low"]) > 0 for ks in trades)
    return cardrows.same_bar_row(amb, len(trades))


def block_weeks(tr) -> int:
    """The court's block length for these trades: the 95th-percentile hold in calendar days, rounded up
    to whole weeks, at least 1. A card has no frozen rule, so no maximum hold."""
    return court.block_length(holds=((tr["exit_ts"] - tr["entry_ts"]) / (86400 * NS)).tolist())


def _forward_trades_chart(tr, per_trade) -> dict | None:
    if len(per_trade) < 2:
        return None
    sd = float(np.std(per_trade, ddof=1))
    if not sd > 0:
        return None
    exit_days = (tr["exit_ts"] // (86400 * NS)).astype("datetime64[D]").astype(str)
    bl = court.aggregate(court.blocks(zip(exit_days, (float(x) / sd for x in per_trade))), block_weeks(tr))
    _, _, s2, q = court.spread(bl)
    if not s2 > 0:
        return None
    xs = [0.05, 0.1, 0.2, 0.4]
    return {"x_unit": "Assumed edge per trade (SU)", "y_unit": "Trades", "x": xs,
            "y": [court.trades_needed(d, s2, q, court.rho(d, s2), 80, "end") for d in xs]}


MC_LABELS = {"reshuffle": "reshuffles of your past trades, not a forecast",
             "iid": "draws of your past trades with replacement, not a forecast",
             "regime": "draws of your past trades within each trade's regime, not a forecast"}


def mc_band(unit_vals, unit: str, seed: int, method: str = "reshuffle", strata=None) -> dict | None:
    """The Monte Carlo band (5th, 50th and 95th percentile of the running sum), seeded; None under 10 trades.
    reshuffle (the card's): each path is the same trades in a new order. iid: each step draws one of the
    trades, with replacement. regime: step t draws, with replacement, one of the trades whose stratum is
    strata[t], so every path keeps the trades' regime sequence."""
    unit_vals = np.asarray(unit_vals, dtype=float)
    n = len(unit_vals)
    if n < 10:
        return None
    rng = np.random.default_rng(seed)
    sims = min(MC_RESHUFFLES, max(100, int(5e6 // n)))
    if method == "reshuffle":
        draws = rng.permuted(np.tile(unit_vals, (sims, 1)), axis=1)
    elif method == "iid":
        draws = unit_vals[rng.integers(0, n, size=(sims, n))]
    elif method == "regime":
        draws = np.empty((sims, n))
        for g in dict.fromkeys(strata):  # each stratum in first-seen order
            at = np.array([t for t in range(n) if strata[t] == g])
            draws[:, at] = unit_vals[at][rng.integers(0, len(at), size=(sims, len(at)))]
    else:
        raise ValueError(f"unknown Monte Carlo method {method!r}")
    paths = np.cumsum(draws, axis=1)
    paths = np.concatenate([np.zeros((sims, 1)), paths], axis=1)
    step = max(1, n // 200)
    xs = list(range(0, n + 1, step))
    q = np.percentile(paths[:, xs], [5, 50, 95], axis=0)
    band = {"x_unit": "Trade number", "y_unit": unit, "seed": seed, "reshuffles": sims, "x": xs,
            "p5": [_r(v) for v in q[0]], "p50": [_r(v) for v in q[1]], "p95": [_r(v) for v in q[2]],
            "label": MC_LABELS[method]}
    if method != "reshuffle":
        band = {"method": method, **{("paths" if k == "reshuffles" else k): v for k, v in band.items()}}
    return band


def _series(tr, everything, pnl, per_trade, curve, dd, costs, bars, mult, capital, summ, n_used, variants,
            mc_seed: int = MC_SEED) -> dict:
    s = {}
    days, rets = curve["days"], curve["rets"]
    t = [str(d) for d in days]
    s["equity"] = {"x_unit": "Date (UTC)", "y_unit": "Equity (index, start = 100)", "t": t,
                   "v": [_r(100 * v / capital) for v in curve["eq"]]}
    s["drawdown"] = {"x_unit": "Date (UTC)", "y_unit": "Drawdown (fraction below peak)", "t": t,
                     "v": [_r(v) for v in dd]}
    # Monte Carlo band: reshuffles of the user's past trades, not a forecast.
    if "risk" in tr and (tr["risk"] > 0).all():
        unit_vals, unit = pnl / tr["risk"], "Equity (R)"
    else:
        unit_vals, unit = per_trade * 100, "Equity (% of account)"
    band = mc_band(unit_vals, unit, mc_seed)
    if band:
        s["mc_band"] = band
    if costs and not costs.costs_included:
        s["cost_ladder"] = cost_ladder(everything, costs, bars, mult, capital, curve)
    if summ:
        grid = sorted({1, 2, 5, 10, 20, 50, 100, 200} | ({int(n_used)} if n_used else set()))
        grid = [g for g in grid if g <= max(20, n_used or 0)]
        s["dsr_vs_n"] = {"x_unit": "Tries", "y_unit": "Deflated Sharpe", "x": grid,
                         "y": [_r(stats.deflated_sharpe(summ["sharpe_per_trade"], summ["n"], summ["skew"],
                                                        summ["excess_kurtosis"], g, summ["trial_sharpe_variance"]))
                               for g in grid]}
    # Forward trades to a verdict: the court's TN(D, s2, q, rho(D, s2), 80,
    # end) on this card's b-week blocks (b = 1 week for holds up to a week), in standard units (no
    # stops on a card: x = net return / its per-trade sd).
    # Never MinTRL, which is a fixed-sample count 4.7-8x below what a court that may look every week needs.
    tn = _forward_trades_chart(tr, per_trade)
    if tn:
        s["trades_needed"] = tn
    # The weekly control chart is hidden. In-sample 3-sigma limits are not the court's method,
    # so it shows again only once it uses the court's maths.
    year = _year_days(days)
    s.update(_dated_series(days, rets, curve["close"], year))
    if len(variants) >= 2:
        labs = variant_labels(variants)
        s["variants"] = {"x_unit": "Variant", "y_unit": "Sharpe", "labels": labs,
                         "values": [_r(stats.annualised_sharpe(list(v[1]), year)) for v in variants.values()],
                         "tries_n": n_used}
        pl = _plateau(variants, year)
        if pl:
            s["plateau"] = pl
        mat = variant_matrix(variants)
        for name, series in (("walk_forward", validate.walk_forward(mat, labs, year=year)), ("shakeup", validate.shakeup(mat, labs))):
            if series:
                s[name] = series
    # The e-value path (validate.evalue_path, the court's) is not shown on a card.
    # prop_pass (the prop replay at risk levels the user types) is added in build(), only when rules were typed.
    return s


def _dated_series(days, rets, close, year: int = 252) -> dict:
    s = {}
    # outcome calendar: monthly returns
    months = days.astype("datetime64[M]")
    years = sorted({str(m)[:4] for m in months})
    z = []
    for y in years:
        row = []
        for mi in range(12):
            sel = months == np.datetime64(f"{y}-{mi + 1:02d}")
            row.append(_r(float(np.prod(1 + rets[sel]) - 1)) if sel.any() else None)
        z.append(row)
    s["outcome_calendar"] = {"x_unit": "Month", "y_unit": "Year", "rows": years, "cols": MONTHS, "z": z}
    # regime split: by year, and by volatility tercile on an expanding window (a full-sample tercile is look-ahead)
    ylab, yval = [], []
    for y in years:
        sel = np.array([str(d)[:4] == y for d in days])
        sr = stats.annualised_sharpe(list(rets[sel]), year)
        ylab.append(y)
        yval.append(_r(sr))
    s["regime_year"] = {"x_unit": "Year", "y_unit": "Sharpe", "window": "expanding", "labels": ylab, "values": yval}
    if close is not None:
        rv = _regime_vol(close, rets, year)
        if rv:
            s["regime_vol"] = rv
    return s


def cost_ladder(tr, costs, bars, mult, capital, grid) -> dict:
    """The cost ladder: the Sharpe with the stated costs taken 0, 1, 1.5 and 2 times (vectors/card/cost-ladder.json)."""
    labels, vals = [], []
    for k in (0, 1, 1.5, 2):
        _, r = daily_equity(_legs(tr, costs, bars, mult, scale=k), tr, capital, grid, mult)
        labels.append(f"x{k:g}")
        vals.append(_r(stats.annualised_sharpe(list(r), _year_days(grid["days"]))))
    return {"x_unit": "Cost, as a multiple of your stated costs", "y_unit": "Sharpe", "labels": labels, "values": vals}


def _regime_vol(closes, rets, year: int = 252):
    br = np.concatenate([[np.nan], closes[1:] / closes[:-1] - 1])
    vol = np.full(len(closes), np.nan)
    for i in range(20, len(closes)):
        vol[i] = np.nanstd(br[i - 19:i + 1], ddof=1)
    buckets = {"low": [], "mid": [], "high": []}
    for i in range(80, len(closes)):
        hist = vol[20:i]  # expanding: only the past
        hist = hist[~np.isnan(hist)]
        if len(hist) < 60 or np.isnan(vol[i]):
            continue
        lo, hi = np.quantile(hist, [1 / 3, 2 / 3])
        k = "low" if vol[i] <= lo else ("high" if vol[i] > hi else "mid")
        buckets[k].append(rets[i])
    if not all(len(v) >= 2 for v in buckets.values()):
        return None
    return {"x_unit": "Volatility tercile (20-day, expanding window)", "y_unit": "Sharpe", "window": "expanding",
            "labels": list(buckets), "values": [_r(stats.annualised_sharpe(v, year)) for v in buckets.values()]}


def _plateau(variants, year: int = 252):
    pts = []
    for _, r, params, _ in variants.values():
        nums = [(k, v) for k, v in sorted(params.items()) if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(nums) != 2:
            return None
        pts.append((nums[0], nums[1], stats.annualised_sharpe(list(r), year)))
    if len(pts) < 4 or len({(a[0], b[0]) for a, b, _ in pts}) != 1:
        return None
    (kx, _), (ky, _) = pts[0][0], pts[0][1]
    cols = sorted({a[1] for a, _, _ in pts})
    rows = sorted({b[1] for _, b, _ in pts})
    z = [[None] * len(cols) for _ in rows]
    for a, b, v in pts:
        z[rows.index(b[1])][cols.index(a[1])] = _r(v)
    return {"x_unit": kx, "y_unit": ky, "rows": [f"{r:g}" for r in rows], "cols": [f"{c:g}" for c in cols], "z": z}


def apply_mode(card: dict) -> dict:
    """Mode rules on the JSON itself."""
    if card.get("dataset_from_tradingview_export"):
        card["mode"] = 1
    if card["mode"] == 1:
        card["series"], card["metrics"] = {}, None
    elif card["mode"] == 2:
        card["series"] = {k: v for k, v in card.get("series", {}).items() if k in MODE2_KEEP}
        if card.get("mode2_share_text") is False:  # alpha.mode2_share_text off: no grade, verdict or metrics text
            card["metrics"] = None
            card.pop("grade", None)
            card.pop("verdict", None)
    if card.get("metrics") is None:  # no figures, no "before costs"
        card.pop("before_costs", None)
        if card.get("drawdown_basis"):
            card["drawdown_basis"] = re.sub(f"({'|'.join(NO_COSTS_IN_FALL.values())})$", "", card["drawdown_basis"])
        for k in ("qwk_took_no_costs", "costs_note", "buy_hold_note", "look_ahead", "luck"):
            card.pop(k, None)
    return card


OWNER_ROW = "qw-owner-row-1"
OWNER_ROW_KEYS = ("schema", "table", "row", "row_salt")


def attach_owner_row(card: dict, block) -> dict:
    """Put the server's `qw-owner-row-1` answer in the card export's `ledger` slot.

    The block is what the owner's account route returns once a card is made: {schema, table, row, row_salt}. It is
    private: `row_salt` and `row` stay in this local export and never go on a public page. Anything else in the answer
    is dropped, except `withheld`, the names of the row's fields the server left out; a block of another shape is refused and the card is left as it was."""
    ok = (isinstance(block, dict) and block.get("schema") == OWNER_ROW and isinstance(block.get("table"), str)
          and isinstance(block.get("row"), dict) and isinstance(block.get("row_salt"), str))
    if ok:
        try:
            ok = len(bytes.fromhex(block["row_salt"])) == 32
        except ValueError:
            ok = False
    if not ok:
        raise Refused(f"That isn't a {OWNER_ROW} block (it needs schema, table, row and a 64-character row_salt). "
                      "The card export was left as it was.")
    return {**card, "ledger": {**{k: block[k] for k in OWNER_ROW_KEYS},
                               **({"withheld": [str(x) for x in block["withheld"]]} if isinstance(block.get("withheld"), list) and block["withheld"] else {})}}


def dumps(card: dict) -> str:
    """The card text, ASCII, with '<' escaped so it can sit inside a <script> block byte for byte."""
    return json.dumps(card, ensure_ascii=True, indent=1, sort_keys=False).replace("<", "\\u003c")


def from_args(a, **kw) -> dict:
    """The card `qwk card --json` asks for: a recorded run, or --trades. `kw` adds what a caller works out itself."""
    kw.update(tries_declared=a.tries_declared, lab=a.lab)
    rs = {k: getattr(a, k) for k in ("rule_file", "band_text", "decision_text", "size_typed", "review_date") if getattr(a, k)}
    if rs:
        kw["rule_sheet"] = rs
    for k, v in (("capital", a.capital), ("mode", a.mode), ("title", a.title), ("source", a.source), ("start", a.start),
                 ("end", a.end), ("bars_path", a.bars and Path(a.bars)), ("costs_path", a.costs and Path(a.costs))):
        if v is not None:
            kw[k] = v
    if a.run:
        return from_record(a.run, study=a.study, **kw)
    if not a.trades:
        raise Refused("qwk card --json needs a run id from qwk record, or --trades <file>. Nothing was made.")
    kw.setdefault("capital", None)
    _note_look(kw.get("mode") or 3, a.study or "default", Path(a.trades), kw)
    return build(Path(a.trades), study=a.study or "default", **kw)


def _note_look(mode: int, study: str, trades: Path, kw: dict, run: str | None = None) -> None:
    """A card is a result shown: when it reaches hidden years the look is logged, once per trade list."""
    if mode == 3 and kw.get("capital"):
        from . import hiddenyears
        hiddenyears.note_trades(study, trades, end=kw.get("end"), bars=kw.get("bars_path"), lab=kw.get("lab"), run=run)


SERVER_RUN = ("The kit's card and charts work on your own data and on local runs. A QuantWright server run gives its "
              "figures in the server's own result: open its card_url, or make a link with share_result.")


def from_record(run_id: str, lab=None, study: str | None = None, **kw) -> dict:
    ev = records.find(run_id, lab, study)
    res = ev.get("result", {})
    if "trades" not in res:
        raise Refused(f"Run {ev['run_id']} has no trade list here. {SERVER_RUN} Nothing was made.")
    given = kw.pop("bars_path", None)  # --bars with a run id: these bars, not the recorded ones
    tested = ev.get("tested") or {}
    if kw.get("start") or kw.get("end"):
        tested = {k: kw.pop(k, None) for k in ("start", "end")}
        overrides = dict(tested)
    else:
        overrides = {}
    if given:
        overrides["bars"] = _costs_input(given, lab)
    for k in ("trades",) if given else ("trades", "bars"):
        if k in res and file_sha256(Path(res[k]["path"])) != res[k]["sha256"]:
            raise Refused(f"The {k} file for {ev['run_id']} changed since it was recorded. Nothing was made.")
    kw.setdefault("capital", ev.get("capital"))
    kw.setdefault("mode", ev.get("mode") or 3)
    kw.setdefault("source", ev.get("source"))
    bars = Path(given) if given else Path(res["bars"]["path"]) if "bars" in res else None
    _note_look(kw["mode"], ev["study"], Path(res["trades"]["path"]), {**kw, "lab": lab, "end": tested.get("end"), "bars_path": bars}, ev["run_id"])
    try:
        card = build(Path(res["trades"]["path"]), bars_path=bars, start=tested.get("start"), end=tested.get("end"), overrides=overrides,
                     study=ev["study"], run_id=ev["run_id"], lab=lab, title=kw.pop("title", None) or records.tidy(ev["label"], lab), **kw)
    except Refused as e:
        from . import hiddenyears
        said = None if tested.get("end") or kw["mode"] == 4 else hiddenyears.undated(ev, lab)
        raise Refused(f"{e.text} {said[0].upper()}{said[1:]}." if said else e.text, e.code)
    over = records.passed_over(run_id, ev, lab, study)
    if over:
        card["report"].append(f"This card is {over}")
    return card
