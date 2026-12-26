# SPDX-License-Identifier: MIT
"""Matched entries for trades that were open together: they are moved together. One start bar for the group's first entry that
has a regime, in that regime, and every other trade of the group as far from it as in the run. fixtures/robustness-groups-vectors.json holds the figures
for the app's own test (tests/robustnessRegimes.test.ts there), worked out by `by_hand` below, which shares no code with either."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from quantwright import robustness

KC = Path(__file__).resolve().parents[1] / "kc"
sys.path.insert(0, str(KC))
from test_kill7_regimes import daily_bars  # noqa: E402

FILE = KC / "fixtures" / "robustness-groups-vectors.json"
SEED, DRAWS = 20261203, 1000
COST = 0.0006


def groups_by_hand(spans):
    """The trades' groups, from the bars alone: two trades belong together when one opens while the other is open, or on the same bar."""
    group = list(range(len(spans)))
    changed = True
    while changed:
        changed = False
        for a, (i, x) in enumerate(spans):
            for b, (j, y) in enumerate(spans):
                if group[a] != group[b] and (i == j or i < j < x or j < i < y):
                    group[a] = group[b] = min(group[a], group[b])
                    changed = True
    return group


def by_hand(o, c, trades, cell, measure, seed=SEED, draws=DRAWS):
    """trades: [(entry bar, side, cost, [(bars held, share)])]. Everything is looped; nothing is taken from the kit but the measure."""
    spans = [(i, i + max(h for h, _ in parts)) for i, _, _, parts in trades]
    group = groups_by_hand(spans)
    names = sorted(set(group))  # in the order of each group's first trade in the list

    def ret(j, side, cost, parts):
        return side * sum(w * ((o[j + h] if h else c[j]) / o[j] - 1) for h, w in parts) - cost

    def fits(js, members, start):
        end = max(spans[k][1] for k in members)
        return [j for j in js if j + end - start < len(o) and all(j + spans[k][0] - start >= 0 for k in members) and all(
            o[j + spans[k][0] - start] > 0 and all((o[j + spans[k][0] - start + h] if h else c[j + spans[k][0] - start]) > 0 for h, _ in trades[k][3]) for k in members)]
    moved = []
    for g in names:
        members = [k for k in range(len(trades)) if group[k] == g]
        start = min((spans[k][0] for k in members if cell[spans[k][0]] is not None), default=None)
        js = [] if start is None else fits([j for j in range(len(o)) if cell[j] == cell[start]], members, start)
        if js:
            moved.append((g, start, js))
    kept = [k for k in range(len(trades)) if group[k] in {g for g, _, _ in moved}]
    v = robustness.measure_value([ret(spans[k][0], *trades[k][1:]) for k in kept], measure)
    rng, base = np.random.default_rng(seed), []
    for _ in range(draws):
        to = {g: js[int(rng.random() * len(js))] - start for g, start, js in moved}
        base.append(robustness.measure_value([ret(spans[k][0] + to[group[k]], *trades[k][1:]) for k in kept], measure))
    base = sorted(b for b in base if not math.isnan(b))
    at = {p: base[max(0, math.ceil(len(base) * p / 100) - 1)] for p in (5, 50, 95)}
    return {"trades": len(kept), "groups": len(moved), "no_regime": len(trades) - len(kept), "value": v, "baseline_p5": at[5], "baseline_p50": at[50], "baseline_p95": at[95],
            "percentile": 100 * (sum(b < v and not math.isclose(b, v, rel_tol=1e-9, abs_tol=1e-9) for b in base) + 0.5 * sum(math.isclose(b, v, rel_tol=1e-9, abs_tol=1e-9) for b in base)) / len(base)}


def market():
    bars = daily_bars()
    t = np.array([np.datetime64(b["date"], "ns").astype(np.int64) for b in bars])
    b = {"t": t, "open": np.array([b["open"] for b in bars]), "close": np.array([b["close"] for b in bars])}
    return b, [None if v is None or w is None else (v, w) for v, w in zip(*robustness.day_regimes(b))]


def a_run():
    """Adds to a winner and to a loser, a long beside a short, two on one bar, one closed in parts, one within its bar, and trades alone
    between them. One trade is over before there is a regime (bar 81); the first group starts before that and ends after it. The list is in the
    order the trades closed."""
    out = [(60, 1.0, COST, [(4, 1.0)]), (84, 1.0, COST, [(1, 1.0)])]
    for n, start in enumerate(range(70, 640, 34)):
        side = -1.0 if n % 3 == 2 else 1.0
        out += [(start, side, COST, [(12, 1.0)]), (start + 3, side, 2 * COST, [(9, 1.0)]), (start + 7, -side if n % 2 else side, COST, [(2, 0.25), (8, 0.75)])]
        if n % 4 == 1:
            out += [(start + 7 if n % 2 == 0 else start + 9, side, COST, [(0, 1.0)])]
        out += [(start + 15, side, COST, [(4, 1.0)]), (start + 19, side, COST, [(5, 1.0)])]  # opens where the group closes; then where that one does
        if n % 5 == 0:
            out += [(start + 26, 1.0, COST, [(3, 1.0)]), (start + 26, -1.0, COST, [(6, 1.0)])]
    return sorted(out, key=lambda t: t[0] + max(h for h, _ in t[3]))


def a_run_held_from_before():
    """The first trade is held from bar 20 to bar 230, and the next one enters at 215: by that one the group is placed, with 195 bars before it."""
    return [(215, -1.0, COST, [(6, 1.0)]), (20, 1.0, COST, [(210, 1.0)])] + [t for t in a_run() if t[0] >= 240]


def as_list(o, c, trades):
    """The trade list's columns, a row for each exit."""
    rows = [(i, i + h, side, 100 * w, side * ((o[i + h] if h else c[i]) / o[i] - 1) - cost, cost) for i, side, cost, parts in trades for h, w in parts]
    ei, xi, side, qty, net, cost = (np.array(x) for x in zip(*rows))
    return {"side": side, "qty": qty, "net": net, "cost": cost, "entry_ts": ei, "entry_price": o[ei], "symbol": []}, ei, xi


ZERO = [103, 129, 174, 188, 507]


@pytest.mark.parametrize("measure", robustness.MEASURES)
@pytest.mark.parametrize("name, run, zero", [("matched_entry", a_run, []), ("matched_entry_zero_open", a_run, ZERO), ("matched_entry_held_from_before", a_run_held_from_before, [])])
def test_it_gives_the_figures_worked_out_by_hand(measure, name, run, zero):
    b, cell = market()
    trades = run()
    tr, ei, xi = as_list(b["open"], b["close"], trades)
    b["open"][zero] = 0
    got = robustness.matched_entry(tr, b, ei, xi, cell, measure, SEED, DRAWS)
    want = json.loads(FILE.read_text(encoding="utf-8"))[name][measure]
    assert want["groups"] < want["trades"] and want["no_regime"] == (0 if run is a_run_held_from_before else 1)
    for k, v in want.items():
        assert math.isclose(got[k], v, rel_tol=1e-12, abs_tol=1e-12), k
    assert f"the {want['trades']} trades are {want['groups']} groups here" in got["text"]


def test_the_file_is_what_by_hand_works_out():
    assert close(json.loads(FILE.read_text(encoding="utf-8")), document())


def close(a, b):
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(map(close, a, b))
    return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12) if isinstance(a, float) else a == b


def exits_of(o, c, trades):
    return [{"entryIndex": i, "exitIndex": i + h, "direction": "long" if side > 0 else "short", "entryPrice": float(o[i]), "exitPrice": float(o[i + h] if h else c[i]),
             "size": 100 * w, "grossReturnPct": float(side * ((o[i + h] if h else c[i]) / o[i] - 1)),
             "returnPct": float(side * ((o[i + h] if h else c[i]) / o[i] - 1) - cost)} for i, side, cost, parts in trades for h, w in parts]


def document():
    b, cell = market()
    trades, held, o, c = a_run(), a_run_held_from_before(), b["open"], b["close"]
    exits = exits_of(o, c, trades)
    holes = o.copy()
    holes[ZERO] = 0
    # A trade's own figure is the run's, whatever the bars say afterwards; none of the entries or exits is on a bar set to 0.
    assert not {x[k] for x in exits for k in ("entryIndex", "exitIndex")} & set(ZERO)
    return {"_source": "tests/ka/test_ka30_open_together.py document(), on the bars of tests/kc/test_kill7_regimes.py daily_bars()", "seed": SEED, "draws": DRAWS, "exits": exits, "zero_open": ZERO,
            "matched_entry": {m: by_hand(o, c, trades, cell, m) for m in robustness.MEASURES},
            "matched_entry_zero_open": {m: by_hand(holes, c, trades, cell, m) for m in robustness.MEASURES},
            "exits_held_from_before": exits_of(o, c, held),
            "matched_entry_held_from_before": {m: by_hand(o, c, held, cell, m) for m in robustness.MEASURES}}


@pytest.mark.parametrize("spans, want", [
    ([(5, 9), (9, 12), (12, 12), (13, 15)], [[0], [1], [2], [3]]),
    ([(5, 9), (8, 12), (11, 14), (14, 16)], [[0, 1, 2], [3]]),
    ([(20, 30), (5, 12), (22, 24), (6, 8), (29, 40)], [[0, 2, 4], [1, 3]]),
    ([(5, 5), (5, 9), (5, 5)], [[0, 1, 2]]),
    ([], []),
])
def test_which_trades_are_one_group(spans, want):
    assert robustness.open_groups([i for i, _ in spans], [x for _, x in spans]) == want


@pytest.mark.parametrize("chains, computed", [(9, False), (10, True)])
def test_under_ten_groups_there_is_no_baseline_however_many_trades(chains, computed):
    b, cell = market()
    trades = [(i, 1.0, COST, [(12, 1.0)]) for n in range(chains) for i in range(100 + 50 * n, 110 + 50 * n, 2)]
    tr, ei, xi = as_list(b["open"], b["close"], trades)
    got = robustness.matched_entry(tr, b, ei, xi, cell, "net_return", SEED, 50)
    assert got["trades"] == 5 * chains and got["groups"] == chains and ("percentile" in got) == computed
    if not computed:
        assert got["value"] is None and got["text"] == (
            "Too few separate groups (fewer than 10: 9). Trades that were open together can only be moved together, and the 45 trades are 9 groups here, "
            "which leaves too few places to compare with.")


def test_a_set_that_lands_where_the_run_was_is_a_tie():
    """One bar only to start on for every trade, so each set is the run again; its figure is off by a rounding only, and every set ties."""
    b, _ = market()
    trades = [(100 + 9 * n, 1.0, COST, [(5, 1.0)]) for n in range(12)]
    cell = [None] * len(b["open"])
    for i, *_ in trades:
        cell[i] = i
    tr, ei, xi = as_list(b["open"], b["close"], trades)
    for off in (0.0, 1e-13, -1e-13):
        got = robustness.matched_entry({**tr, "net": tr["net"] + off}, b, ei, xi, cell, "net_return", SEED, 50)
        assert got["percentile"] == 50.0


def test_a_rule_without_skill_that_adds_to_a_winner_is_no_longer_ranked_high():
    """Prices without any drift; random starts, and up to four more trades as the price rises. One in twenty may reach 95. Placed one by one, 1 in 13 did."""
    high = []
    for s in range(150):
        g = np.random.default_rng([11, s])
        c = 100 * np.exp(np.cumsum(0.012 * g.standard_normal(700)))
        o, trades, i = np.r_[100.0, c[:-1]], [], 0
        while (i := i + int(g.integers(3, 25))) < 640:
            entries, end = [i], i + 25
            for k in range(i, end):
                if len(entries) < 5 and c[k] > 1.02 * o[entries[-1]]:
                    entries.append(k + 1)
            trades += [(e, 1.0, 0.0, [(end - e, 1.0)]) for e in entries if e < end]
            i = end
        tr, ei, xi = as_list(o, c, trades)
        high.append(robustness.matched_entry(tr, {"open": o, "close": c}, ei, xi, [("low", "up")] * 700, "net_return", seed=s, draws=100)["percentile"] >= 95)
    assert np.mean(high) <= 0.05


if __name__ == "__main__":
    FILE.write_text(json.dumps(document(), separators=(",", ":")) + "\n", encoding="utf-8")
