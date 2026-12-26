# SPDX-License-Identifier: MIT
"""`qwk robustness`: the robustness rows of one recorded run, the server's rows (`lib/core/robustnessRows.ts`) on your own trades and bars, with the same variant names and definitions:

    delayed_entry    every trade enters one bar later, at that bar's open, with the run's own slippage ratio on the fill
                     (entry_price / the entry bar's open), the same exit price and the same cost; a trade with no bar
                     between that entry and its exit is left out. Closed in parts, each part has its own exit price and cost,
                     weighted by its size, and the trade is left out when any part leaves before there is such a bar.
    start_shift      the window starts 30 days after the first bar's day: trades that entered before then are left out.
    session_earlier  every bar's time one hour earlier, then your code run again on those bars;
    session_later    every bar's time one hour later, then your code run again;
                     daily bars have no time of day, so they have no session: these two are not run and not logged.
    bar_shift        the bars from the second one on (the grid starts one bar later), then your code run again.

The per-trade basis is the server's: each trade's net return as a fraction of its entry notional,
pnl / (entry_price x qty x multiplier) where the trade list has `pnl`, else the gross side x (exit / entry - 1); its
cost is gross minus net. Rows with one side, entry time and entry price are one trade closed in parts (tradelist.by_trade), here
and in the re-runs: every row, count and floor below is of trades. The measures are the server's `measureValue` (lib/core/killRows.ts), summed in trade order.
With no measure registered the rows read net return against a bar of 0, the server's DEFAULT_ROBUSTNESS_MEASURE (an
open quant-reviewer item; followed, not settled here).

Each variant is logged on your machine (an append-only `version` event of kind `robust` in the lab's log) before its rows
are made, under the run's own identity plus the variant, once. None is a try: they check a version, they don't search for one
(`counted: false`; the ones logged before 22 Dec 2026 keep their count). A variant that cannot be made on these bars is not logged, and the output says why. `qwk robustness bars` writes
the shifted bars for the three variants that need your code run again, logging each one it writes (counted before
its run, as on the server); `qwk robustness rows` then reads the trades your code made on them (`--rerun`).
Local tries are self-reported; only the server's count is one others can rely on.

Beside the rows, each computed table carries three more parts, none of which re-runs anything, so
none is logged as a try:
    regimes          one row per regime of a data-only split (20-day volatility thirds; the 50-day trend), the measure
                     on the run's own trades that entered in it; each trade's regime is read from the days before its
                     entry only.
    matched_entry    the measure against seeded random entries, one per trade, on bars in the same regime cell as its
                     entry, with its side, bars held and cost: the baseline's percentiles, where the run sits in it,
                     and the run minus the baseline's median. A trade closed in parts is one trade, with one random entry.
                     Trades that were open together are moved together (open_groups), as far apart as they were;
                     under 10 groups there is no baseline.
    monte_carlo      the iid and regime-stratified bands beside the card's reshuffle band (card.mc_band), seeded.
"""
from __future__ import annotations

import math
import secrets
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from . import records
from .data import contract, specs
from .lab import graph
from .card import SERVER_RUN
from .tradelist import by_trade, shares
from .util import Refused, file_sha256, iso, utcnow

SCHEMA = "qw-robustness-1"
VARIANTS = ("delayed_entry", "start_shift", "session_earlier", "session_later", "bar_shift")
RERUN_VARIANTS = ("session_earlier", "session_later", "bar_shift")
SESSION_HOURS = {"session_earlier": -1, "session_later": 1}
START_SHIFT_DAYS = 30
LABELS = {
    "delayed_entry": "Entry one bar later",
    "start_shift": f"Start {START_SHIFT_DAYS} days later",
    "session_earlier": "Session one hour earlier",
    "session_later": "Session one hour later",
    "bar_shift": "Bars shifted by one bar",
}
MEASURES = ("sharpe", "net_return", "profit_factor", "expectancy", "max_drawdown", "win_rate")
DEFAULT_MEASURE, DEFAULT_BAR = "net_return", 0.0  # lib/robustnessRun.ts DEFAULT_ROBUSTNESS_MEASURE
MIN_TRADES = 10  # KILL_MIN_TRADES
KIND = "robust"

TOO_FEW_TEXT = "Robustness rows: not computed (fewer than 10 trades)."
UNALIGNED_TEXT = "Robustness rows: not computed (the bars do not line up with the trades)."
NO_SPREAD_TEXT = "Robustness rows: not computed (every trade returned the same, so the Sharpe ratio has no value)."
NO_SESSION = "Not run: daily bars have no time of day, so there is no session to shift. Not logged."
NOT_GIVEN = ("Not run: no trades from the shifted bars yet (qwk robustness bars, run your code on them, then "
             "--rerun {v}=<trades>). Not logged.")
FEW_IN_ROW = "No row: fewer than 10 trades ({n})."
NO_VALUE = "No row: every trade returned the same, so the Sharpe ratio has no value."
NO_NUMBER = "No row: a trade's return in the re-run isn't a number."

SEED = 20261203
MATCHED_DRAWS = 1000
VOL_DAYS, VOL_HISTORY, TREND_DAYS = 20, 60, 50
REGIME_ROWS = (("vol", "low"), ("vol", "mid"), ("vol", "high"), ("trend", "up"), ("trend", "down"))
REGIME_LABELS = {
    ("vol", "low"): "Volatility in its lowest third so far",
    ("vol", "mid"): "Volatility in its middle third so far",
    ("vol", "high"): "Volatility in its highest third so far",
    ("trend", "up"): "Close above its level 50 days before",
    ("trend", "down"): "Close at or below its level 50 days before",
}
REGIME_TEXT = ("Regime rows: this run's own trades, split by the market's state when each one entered, read from the "
               "days before its entry only (20-day volatility against its own earlier values; the 50-day change in "
               "the close). They re-run nothing, so they are not logged as tries.")
REGIME_FEW = "Too few trades (fewer than 10: {n})."
REGIME_NO_VALUE = "No value: every trade returned the same, so the Sharpe ratio has no value."
MATCHED_LABEL = "Against random entries in the same regime"
MATCHED_TEXT = ("Matched entries: {draws} sets of random entries, one for each trade, on a bar in the same regime as "
                "that trade's entry, with the same side, bars held and cost (in at the bar's open, out at the open "
                "that many bars later, or at that bar's close for a trade held within one bar); seed {seed}. A baseline, not a try: not logged.")
MATCHED_PARTS = (" Some trades were closed in parts: the {rows} rows of the trade list are {n} trades here, and a random entry closes the "
                 "same shares after the same number of bars.")
MATCHED_GROUPS = (" Trades that were open together are moved together, as far apart as they were: the {n} trades are {groups} here, "
                  "matched on the regime of each group's first entry that has one.")
MATCHED_FEW_GROUPS = ("Too few separate groups (fewer than 10: {g}). Trades that were open together can only be moved together, and the {n} trades "
                      "are {groups} here, which leaves too few places to compare with.")
MATCHED_NO_BASELINE = "No baseline: every set of random entries returned the same, so the Sharpe ratio has no value."
MC_UNIT = "Sum of net returns per trade (% of entry notional)"

NS = 10**9
DAY_NS = 86400 * NS
HOUR_NS = 3600 * NS


# ---- the measures (lib/core/killRows.ts measureValue), plain floats in trade order so the sums match the server ----
def _mean(r) -> float:
    s = 0.0
    for x in r:
        s += x
    return s / len(r)


def _sd(r) -> float:
    m = _mean(r)
    v = 0.0
    for x in r:
        v += (x - m) * (x - m)
    return math.sqrt(v / (len(r) - 1)) if len(r) > 1 else math.nan


def measure_value(r, measure: str) -> float:
    """Higher is better for every measure. sharpe: mean / sd (n - 1) per trade, NaN when sd = 0; net_return: the sum,
    not compounded; profit_factor: sum of gains / |sum of losses|, inf with no loss, 0 with neither; expectancy: the
    mean; max_drawdown: the deepest dip of the running sum below its peak (the peak starts at 0), <= 0; win_rate: the
    share of trades with r > 0."""
    r = [float(x) for x in r]
    if measure == "sharpe":
        s = _sd(r)
        return _mean(r) / s if s > 0 else math.nan
    if measure == "net_return":
        s = 0.0
        for x in r:
            s += x
        return s
    if measure == "expectancy":
        return _mean(r)
    if measure == "profit_factor":
        win = loss = 0.0
        for x in r:
            if x > 0:
                win += x
            elif x < 0:
                loss -= x
        return win / loss if loss > 0 else (math.inf if win > 0 else 0.0)
    if measure == "max_drawdown":
        cum = peak = worst = 0.0
        for x in r:
            cum += x
            if cum > peak:
                peak = cum
            if cum - peak < worst:
                worst = cum - peak
        return worst
    if measure == "win_rate":
        return sum(1 for x in r if x > 0) / len(r)
    raise Refused(f"Unknown measure {measure!r} (one of {', '.join(MEASURES)}). Nothing was computed or logged.")


# ---- trades and bars ----
def read_bars(path: Path) -> tuple[pa.Table, dict]:
    t = contract.price_bars(Path(path))
    daily = "ts" not in t.column_names
    b = contract.require_increasing(contract.bars_arrays(t, daily), daily)
    b["daily"] = daily
    b["t"] = (b["session_date"].astype("datetime64[D]").astype(np.int64) * DAY_NS if daily else b["ts"])
    return t, b


def trade_returns(path: Path) -> dict:
    """Each trade's net return, gross return and cost on the per-trade basis, from a DATA-CONTRACT.md trade list: of closed trades, so a
    trade with a part still open isn't in it."""
    from .card import read_trades
    tr = read_trades(Path(path))
    if tr.waiting.any():
        tr.update({k: [x for x, w in zip(v, tr.waiting) if not w] if isinstance(v, list) else v[~tr.waiting] for k, v in tr.items() if v is not None})
    mult = specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0
    ep, xp, side, qty = tr["entry_price"], tr["exit_price"], tr["side"], tr["qty"]
    with np.errstate(divide="ignore", invalid="ignore"):
        gross = np.array([side[k] * (xp[k] / ep[k] - 1.0) for k in range(len(ep))], dtype=float)
        net = (np.array([tr["pnl"][k] / (ep[k] * qty[k] * mult) for k in range(len(ep))], dtype=float)
               if "pnl" in tr else gross.copy())
    tr.update(gross=gross, net=net, cost=gross - net)
    return tr


def _day(t_ns: int) -> int:
    return int(t_ns) // DAY_NS


def _index(bt: np.ndarray, t_ns) -> np.ndarray:
    """The bar each time falls in (bar-open stamps): the last bar that opened at or before it; -1 before the first."""
    return np.searchsorted(bt, np.asarray(t_ns, dtype=np.int64), side="right") - 1


def _delayed(k: int, tr: dict, bars: dict, i: int, j: int) -> float | None:
    """Row k of the trade list one bar later, or None where there is no bar between the new entry and its exit."""
    o = bars["open"]
    if i + 1 >= len(o) or i + 1 >= j or not o[i] > 0 or not o[i + 1] > 0 or not tr["entry_price"][k] > 0:
        return None
    entry = float(o[i + 1]) * (float(tr["entry_price"][k]) / float(o[i]))
    return float(tr["side"][k]) * (float(tr["exit_price"][k]) / entry - 1.0) - float(tr["cost"][k])


def _delayed_trade(ks: list[int], tr: dict, bars: dict, ei, xi) -> float | None:
    """The trade of rows `ks` one bar later: each part at its own exit price and cost, weighted by its size; None when any part has left by
    the new entry."""
    each = [_delayed(k, tr, bars, int(ei[k]), int(xi[k])) for k in ks]
    if any(r is None for r in each):
        return None
    return each[0] if len(each) == 1 else sum(w * r for w, r in zip(shares(tr, ks), each))


def rows(tr: dict, bars: dict, measure: str = DEFAULT_MEASURE, bar: float = DEFAULT_BAR,
         reruns: dict | None = None, seed: int = SEED) -> dict:
    """The table: {computed: false, text} or {computed: true, base, rows: [{variant, label, value, aboveBar, trades}]},
    the server's RobustnessTable fields, plus `skipped`: [{variant, label, reason}] for each variant with no row.
    `tr` is the trade list, a row for each exit; the table's figures and counts are of trades (in_parts).
    `reruns` maps a re-run variant to the net return of each trade your code made on its shifted bars (absent = not run).
    A computed table also carries `regimes`, `matched_entry` and `monte_carlo` (none of them re-runs anything,
    so none is logged as a try; `seed` seeds the last two)."""
    if measure not in MEASURES:
        raise Refused(f"Unknown measure {measure!r} (one of {', '.join(MEASURES)}). Nothing was computed or logged.")
    bt = bars["t"]
    ei, xi = _index(bt, tr["entry_ts"]), _index(bt, tr["exit_ts"])
    of = by_trade(tr, ei)
    n = len(of)
    if n < MIN_TRADES:
        return {"computed": False, "text": TOO_FEW_TEXT}
    aligned = all(0 <= i < len(bt) and _day(bt[i]) == _day(t) for i, t in zip(ei, tr["entry_ts"]))
    if not aligned or not all(math.isfinite(x) for x in list(tr["net"]) + list(tr["exit_price"])):
        return {"computed": False, "text": UNALIGNED_TEXT}
    trades, first, _, _ = in_parts(tr, ei, xi)
    base = measure_value(trades["net"], measure)
    if math.isnan(base):
        return {"computed": False, "text": NO_SPREAD_TEXT}
    out, skipped = [], []

    def row(variant: str, returns: list[float]) -> None:
        if len(returns) < MIN_TRADES:
            skipped.append({"variant": variant, "label": LABELS[variant], "reason": FEW_IN_ROW.format(n=len(returns))})
            return
        v = measure_value(returns, measure)
        if math.isnan(v):
            skipped.append({"variant": variant, "label": LABELS[variant], "reason": NO_VALUE})
            return
        out.append({"variant": variant, "label": LABELS[variant], "value": v, "aboveBar": v > bar,
                    "trades": len(returns)})

    delays = [_delayed_trade(ks, tr, bars, ei, xi) for ks in of]
    row("delayed_entry", [d for d in delays if d is not None])
    cutoff = _day(bt[0]) + START_SHIFT_DAYS
    row("start_shift", [float(trades["net"][k]) for k in range(n) if _day(bt[first[k]]) >= cutoff])
    for v in RERUN_VARIANTS:
        got = (reruns or {}).get(v)
        if v in SESSION_HOURS and bars["daily"]:
            skipped.append({"variant": v, "label": LABELS[v], "reason": NO_SESSION})
        elif got is None:
            skipped.append({"variant": v, "label": LABELS[v], "reason": NOT_GIVEN.format(v=v)})
        elif all(math.isfinite(x) for x in got):
            row(v, [float(x) for x in got])
        else:
            skipped.append({"variant": v, "label": LABELS[v], "reason": NO_NUMBER})
    if not out:
        return {"computed": False, "text": TOO_FEW_TEXT, "skipped": skipped}
    vol, trend = day_regimes(bars)
    cell = [None if a is None or b is None else (a, b) for a, b in zip(vol, trend)]
    return {"computed": True, "base": base, "rows": out, "skipped": skipped,
            "regimes": regime_rows(trades, first, vol, trend, measure, bar),
            "matched_entry": matched_entry(tr, bars, ei, xi, cell, measure, seed),  # takes the rows: its text says how many
            "monte_carlo": monte_carlo(trades, first, cell, seed)}


# ---- regime rows, matched-entry rows, and the iid and regime Monte Carlo ----
# None of these re-runs anything: regime rows split the run's own trades, matched entries are a random baseline on
# the bars, and the Monte Carlo redraws the run's own trades. So none is logged as a try.
def day_regimes(bars: dict) -> tuple[list, list]:
    """Each bar's regime: (volatility third, trend), each from the daily closes of the days BEFORE the bar's day only,
    so it is known at entry; None where those days are too few. A day's close is its last bar's close.
    vol: the sd (n - 1) of the last 20 daily close-to-close returns, against the 1/3 and 2/3 quantiles (linear) of
    every earlier day's value (at least 60 of them): low (<= the 1/3 one), high (> the 2/3 one), else mid.
    trend: up when the last close is above the close 50 days before it, else down (flat counts as down)."""
    bday = np.asarray(bars["t"], dtype=np.int64) // DAY_NS
    days, first = np.unique(bday, return_index=True)
    close = np.asarray(bars["close"], dtype=float)[np.r_[first[1:], len(bday)] - 1]
    m = len(days)
    with np.errstate(divide="ignore", invalid="ignore"):
        ret = np.r_[np.nan, close[1:] / close[:-1] - 1.0]
    vol_day, trend_day, past = [None] * m, [None] * m, []
    for d in range(m):
        v = float(np.std(ret[d - VOL_DAYS:d], ddof=1)) if d > VOL_DAYS else math.nan
        if math.isfinite(v):
            if len(past) >= VOL_HISTORY:
                lo, hi = np.quantile(np.array(past), [1 / 3, 2 / 3])
                vol_day[d] = "low" if v <= lo else ("high" if v > hi else "mid")
            past.append(v)
        if d > TREND_DAYS and math.isfinite(close[d - 1]) and math.isfinite(close[d - 1 - TREND_DAYS]):
            trend_day[d] = "up" if close[d - 1] > close[d - 1 - TREND_DAYS] else "down"
    at = np.searchsorted(days, bday)
    return [vol_day[k] for k in at], [trend_day[k] for k in at]


def regime_rows(tr: dict, ei, vol: list, trend: list, measure: str, bar: float) -> dict:
    """One row per regime: the measure on the run's own trades that entered in it, in trade order."""
    of = {"vol": vol, "trend": trend}
    n = len(tr["net"])
    out = []
    for split, reg in REGIME_ROWS:
        r = [float(tr["net"][k]) for k in range(n) if of[split][ei[k]] == reg]
        row = {"split": split, "regime": reg, "label": REGIME_LABELS[(split, reg)], "trades": len(r), "value": None,
               "aboveBar": None}
        v = measure_value(r, measure) if len(r) >= MIN_TRADES else math.nan
        if len(r) < MIN_TRADES:
            row["text"] = REGIME_FEW.format(n=len(r))
        elif math.isnan(v):
            row["text"] = REGIME_NO_VALUE
        else:
            row.update(value=v, aboveBar=v > bar)
        out.append(row)
    unknown = {s: sum(1 for k in range(n) if of[s][ei[k]] is None) for s in of}
    return {"text": REGIME_TEXT, "rows": out, "no_regime": unknown, "logged": False}


def in_parts(tr: dict, ei, xi) -> tuple[dict, np.ndarray, np.ndarray, list]:
    """(the trades, their entry bars, their last exit bars, each one's parts [(bars held, share of its size)]). Rows of one entry
    are one trade closed in parts (tradelist.by_trade): it counts once, its return and cost weighted by the shares (equal ones when a row has
    no size)."""
    n = len(tr["net"])
    of = by_trade(tr, ei)
    if len(of) == n:
        return tr, ei, xi, [[(int(xi[k] - ei[k]), 1.0)] for k in range(n)]
    trades, parts = {"side": [], "net": [], "cost": []}, []
    for ks in of:
        share = shares(tr, ks)
        trades["side"].append(float(tr["side"][ks[0]]))
        for c in ("net", "cost"):
            trades[c].append(sum(w * float(tr[c][k]) for k, w in zip(ks, share)) if len(ks) > 1 else float(tr[c][ks[0]]))
        parts.append([(int(xi[k] - ei[k]), w) for k, w in zip(ks, share)])
    first = [ks[0] for ks in of]
    return trades, np.asarray(ei)[first], np.array([max(xi[k] for k in ks) for ks in of]), parts


def _baseline_return(o, c, j: int, parts: list, side: float, cost: float) -> float:
    """A random entry at bar j's open, each part of it held its h bars: out at the open h bars later (h = 0: bar j's close)."""
    if len(parts) == 1:
        h = parts[0][0]
        return side * ((o[j + h] if h else c[j]) / o[j] - 1.0) - cost
    return side * sum(w * ((o[j + h] if h else c[j]) / o[j] - 1.0) for h, w in parts) - cost


def open_groups(ei, xi) -> list[list[int]]:
    """The trades in groups that were open together, as positions in the list: a trade joins the group while one of it is still open
    at its entry bar, or entered on that bar too, on either side. One that opens on the bar where the last one closes starts a new
    group. Each group holds its trades in the order of entry, and the groups are in the order of their first trade in the list."""
    groups: list[list[int]] = []
    last_exit = last_entry = -1
    for k in sorted(range(len(ei)), key=lambda k: (int(ei[k]), k)):
        if groups and (ei[k] < last_exit or ei[k] == last_entry):
            groups[-1].append(k)
            last_exit = max(last_exit, int(xi[k]))
        else:
            groups.append([k])
            last_exit = int(xi[k])
        last_entry = int(ei[k])
    return sorted(groups, key=min)


def matched_candidates(bars: dict, ei, xi, cell: list, parts: list) -> tuple[list[tuple[int, list[int]]], list[np.ndarray]]:
    """(the groups of trades that can be matched, each with the trade it is placed by, the bars that trade can move to). A group is placed by
    its first entry that has a regime, so a chain that began before there was one is not lost whole. Its bars are those in the same regime
    cell, with room before it for the group's first entry and after it for its last exit, and positive prices to enter and leave each
    trade at."""
    o, c = np.asarray(bars["open"], dtype=float), np.asarray(bars["close"], dtype=float)
    nb = len(o)
    by_cell: dict = {}
    for j, g in enumerate(cell):
        if g is not None:
            by_cell.setdefault(g, []).append(j)
    keep, cands = [], []
    for ks in open_groups(ei, xi):
        first = next((k for k in ks if cell[int(ei[k])] is not None), None)
        if first is None:
            continue
        start = int(ei[first])
        js = np.array(by_cell[cell[start]], dtype=np.int64)
        js = js[(js + int(ei[ks[0]]) - start >= 0) & (js + max(int(xi[k]) for k in ks) - start < nb)]
        for k in ks:
            at = int(ei[k]) - start
            js = js[o[js + at] > 0]
            for h in {h for h, _ in parts[k]}:
                js = js[(o[js + at + h] if h else c[js + at]) > 0]
        if len(js):
            keep.append((first, ks))
            cands.append(js)
    return keep, cands


def matched_entry(tr: dict, bars: dict, ei, xi, cell: list, measure: str, seed: int = SEED,
                  draws: int = MATCHED_DRAWS) -> dict:
    """The run's measure against a matched random-entry baseline: `draws` sets of entries, one per trade, each drawn
    uniformly (seeded) from that trade's candidate bars, with the trade's side, bars held and cost; a trade closed in parts is one trade (in_parts), and
    trades open together are moved together (open_groups): one draw for the group, all of it as far apart as in the run. Under MIN_TRADES groups there is no
    baseline: a few long chains leave so few places that the run is often one of the random sets itself. `percentile` is the
    share of baseline sets below the run's value (ties, but for rounding, count half), x 100; `difference` is the run's value minus the
    baseline's median. Baseline percentiles are nearest-rank (inverted CDF), so an infinite value stays one."""
    listed = len(tr["net"])
    tr, ei, xi, parts = in_parts(tr, ei, xi)
    groups, cands = matched_candidates(bars, ei, xi, cell, parts)
    place = {k: (g, int(ei[k]) - int(ei[first])) for g, (first, ks) in enumerate(groups) for k in ks}  # each trade's group, and its bars after the entry the group is placed by
    keep = sorted(place)
    base = {"label": MATCHED_LABEL, "trades": len(keep), "no_regime": len(tr["net"]) - len(keep), "seed": seed,
            "logged": False, **({"groups": len(groups)} if len(groups) < len(keep) else {})}
    if len(keep) < MIN_TRADES:
        return {**base, "value": None, "text": REGIME_FEW.format(n=len(keep))}
    said = "1 group" if len(groups) == 1 else f"{len(groups)} groups"
    if len(groups) < MIN_TRADES:
        return {**base, "value": None, "text": MATCHED_FEW_GROUPS.format(g=len(groups), n=len(keep), groups=said)}
    v = measure_value([float(tr["net"][k]) for k in keep], measure)
    if math.isnan(v):
        return {**base, "value": None, "text": REGIME_NO_VALUE}
    o, c = np.asarray(bars["open"], dtype=float), np.asarray(bars["close"], dtype=float)
    u = np.random.default_rng(seed).random((draws, len(groups)))
    b = []
    for d in range(draws):
        start = [int(js[int(u[d, g] * len(js))]) for g, js in enumerate(cands)]
        r = [_baseline_return(o, c, start[place[k][0]] + place[k][1], parts[k], float(tr["side"][k]), float(tr["cost"][k])) for k in keep]
        x = measure_value(r, measure)
        if not math.isnan(x):
            b.append(x)
    if not b:
        return {**base, "value": v, "text": MATCHED_NO_BASELINE}
    b = np.array(b)
    p5, p50, p95 = (float(x) for x in np.percentile(b, [5, 50, 95], method="inverted_cdf"))
    tied = np.array([x == v or abs(x - v) <= 1e-9 * max(1.0, abs(v)) for x in b])  # a set that lands where the run was, but for rounding
    pct = 100.0 * (float(np.sum((b < v) & ~tied)) + 0.5 * float(np.sum(tied))) / len(b)
    return {**base, "value": v, "baseline_p5": p5, "baseline_p50": p50, "baseline_p95": p95, "difference": v - p50,
            "percentile": pct, "draws": len(b), "text": MATCHED_TEXT.format(draws=len(b), seed=seed) + (
                MATCHED_PARTS.format(rows=listed, n=len(tr["net"])) if len(tr["net"]) < listed else "") + (
                MATCHED_GROUPS.format(n=len(keep), groups=said) if len(groups) < len(keep) else "")}


def monte_carlo(tr: dict, ei, cell: list, seed: int = SEED) -> dict:
    """The iid and regime Monte Carlo bands beside the card's reshuffle band (card.mc_band, the same code), on
    the per-trade net returns in %; the regime one keeps each trade's regime cell (no regime is its own stratum)."""
    from .card import mc_band
    vals = [100.0 * float(x) for x in tr["net"]]
    strata = ["/".join(cell[ei[k]]) if cell[ei[k]] else "none" for k in range(len(vals))]
    return {"iid": mc_band(vals, MC_UNIT, seed, "iid"), "regime": mc_band(vals, MC_UNIT, seed, "regime", strata),
            "logged": False}


# ---- the shifted bars for the re-run variants ----
def shifted_table(t: pa.Table, variant: str) -> pa.Table | None:
    """The bars for one re-run variant, every other column kept; None where it can't be made (no session on daily)."""
    if variant == "bar_shift":
        return t.slice(1)
    if "ts" not in t.column_names:
        return None
    ts = np.asarray(t.column("ts").to_numpy(zero_copy_only=False), dtype=np.int64) + SESSION_HOURS[variant] * HOUR_NS
    return t.set_column(t.column_names.index("ts"), pa.field("ts", t.schema.field("ts").type),
                        pa.array(ts, type=t.schema.field("ts").type))


def rerun_returns(path: Path, bars: dict, variant: str) -> list[float]:
    """The net return of each trade your code made on a variant's shifted bars, its parts joined by those bars."""
    t = bars["t"][1:] if variant == "bar_shift" else bars["t"] + SESSION_HOURS[variant] * HOUR_NS
    tr = trade_returns(Path(path))
    return [float(x) for x in in_parts(tr, _index(t, tr["entry_ts"]), _index(t, tr["exit_ts"]))[0]["net"]]


# ---- logging each variant (logged on your machine) ----
def _base_identity(ev: dict) -> str:
    """The run's own identity, as records.logged_tries counts versions: its run cache key, else its label."""
    return ev["run_key"] if ev.get("run_key") else "label:" + str(ev["label"])


def variant_key(ev: dict, variant: str) -> str:
    """The key a variant is logged under: the run's identity and the variant's name (the server's robustnessDrawKey)."""
    return f"{_base_identity(ev)}|robust:{variant}"


def log_variant(ev: dict, variant: str, lab=None) -> bool:
    """Log one variant before it runs (qwk's own check of a version, not a try); False when it was already logged (the same variant twice is one)."""
    key = variant_key(ev, variant)
    if any(e.get("kind") == KIND and e.get("study") == ev["study"] and e.get("run_key") == key
           for e in records.read(lab)):
        return False
    body = {"v": 1, "by": records.BY, "kind": KIND, "study": ev["study"], "label": f"{ev['label']} ({LABELS[variant]})",
            "at": iso(utcnow()), "params": {"variant": variant, "of": ev["run_id"]}, "result": {}, "run_key": key, "counted": False,
            "run_id": "run-" + secrets.token_hex(6)}
    try:
        graph.append(records._root(lab), "version", body)  # a version event: the count line reads these
    except graph.LogError as e:
        raise Refused(f"Couldn't log the {variant} variant in the lab's graph ({e.text}). Nothing was run.")
    except (OSError, ValueError) as e:
        raise Refused(f"Couldn't log the {variant} variant in the lab's graph ({e}). Nothing was run.")
    return True


def _recorded(run_id: str, lab) -> tuple[dict, Path, Path]:
    ev = records.find(run_id, lab)
    res = ev.get("result", {})
    for k in ("trades", "bars"):
        if k not in res:
            raise Refused(f"Run {ev['run_id']} has no {k} file here. {SERVER_RUN} Nothing was computed or logged.")
        if file_sha256(Path(res[k]["path"])) != res[k]["sha256"]:
            raise Refused(f"The {k} file for {ev['run_id']} changed since it was recorded. Nothing was computed or "
                          "logged.")
    return ev, Path(res["trades"]["path"]), Path(res["bars"]["path"])


def _count_text(study: str, lab) -> str:
    return f"{records.logged_tries(study, lab)} logged on your machine (study {study}; self-reported)"


def write_bars(run_id: str, out: Path, lab=None) -> dict:
    """Write the shifted bars for each re-run variant that can be made, logging each before it is written."""
    ev, _, bars_path = _recorded(run_id, lab)
    t, _ = read_bars(bars_path)
    written, skipped = [], []
    for v in RERUN_VARIANTS:
        s = shifted_table(t, v)
        if s is None or s.num_rows == 0:
            skipped.append({"variant": v, "label": LABELS[v], "reason": NO_SESSION if s is None else
                            "Not run: no bars left after the shift. Not logged."})
            continue
        log_variant(ev, v, lab)
        d = Path(out) / v
        d.mkdir(parents=True, exist_ok=True)
        pq.write_table(s, d / "bars.parquet")
        written.append({"variant": v, "label": LABELS[v], "bars": str(d / "bars.parquet")})
    return {"schema": SCHEMA, "run_id": ev["run_id"], "written": written, "skipped": skipped,
            "tries": _count_text(ev["study"], lab), **({"run": f"These bars are for {over}"} if (over := records.passed_over(run_id, ev, lab)) else {})}


def run_rows(run_id: str, measure: str = DEFAULT_MEASURE, bar: float = DEFAULT_BAR, reruns: dict | None = None,
             lab=None, seed: int = SEED) -> dict:
    """Log each variant that runs, then make its rows. `reruns` maps a re-run variant to your code's trade list on
    its shifted bars."""
    if measure not in MEASURES:
        raise Refused(f"Unknown measure {measure!r} (one of {', '.join(MEASURES)}). Nothing was computed or logged.")
    if not math.isfinite(bar):
        raise Refused("--bar must be a number. Nothing was computed or logged.")
    ev, trades_path, bars_path = _recorded(run_id, lab)
    _, bars = read_bars(bars_path)
    tr = trade_returns(trades_path)
    reruns = dict(reruns or {})
    for v in reruns:
        if v not in RERUN_VARIANTS:
            raise Refused(f"--rerun takes {', '.join(RERUN_VARIANTS)}; {v!r} is not one. Nothing was computed or "
                          "logged.")
        if v in SESSION_HOURS and bars["daily"]:
            raise Refused(f"{v}: daily bars have no time of day, so there is no session to shift. Nothing was "
                          "computed or logged.")
    returns = {v: rerun_returns(Path(p), bars, v) for v, p in reruns.items()}
    for v in ("delayed_entry", "start_shift", *returns):
        log_variant(ev, v, lab)
    table = rows(tr, bars, measure, bar, returns, seed)
    doc = {"schema": SCHEMA, "run_id": ev["run_id"], "measure": measure, "bar": bar, **table,
           "tries": _count_text(ev["study"], lab)}
    if over := records.passed_over(run_id, ev, lab):
        doc["run"] = f"These rows are of {over}"
    return _json_safe(doc)


def _json_safe(v):
    """inf and NaN as null, the way the server's JSON writes them."""
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_json_safe(x) for x in v]
    return v
