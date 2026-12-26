# SPDX-License-Identifier: MIT
"""Matched entries for trades closed in parts: one start bar per trade, with room for its longest part; the random trade closes the same
shares after the same number of bars as each part did, and pays its cost once (the parts' costs, less their dividends, by their shares)."""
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

COST = 0.0006


def market(seed, n=900):
    g = np.random.default_rng(seed)
    c = 50.0 * np.exp(np.cumsum(0.012 * g.standard_normal(n)))
    o = np.r_[c[0], c[:-1]]
    return {"open": o, "close": c}


def run_of(bars, entries, sides, parts, costs=None):
    """A trade list's columns: each entry closed in `parts` [(bars held, shares)], a row for each."""
    o, out = bars["open"], {k: [] for k in ("entry_ts", "entry_price", "side", "qty", "net", "cost")}
    ei, xi = [], []
    for i, s in zip(entries, sides):
        for (h, q), cost in zip(parts, costs or [COST] * len(parts)):
            for k, v in (("entry_ts", i), ("entry_price", o[i]), ("side", s), ("qty", q), ("net", s * (o[i + h] / o[i] - 1) - cost), ("cost", cost)):
                out[k].append(v)
            ei.append(i)
            xi.append(i + h)
    return {**{k: np.array(v) for k, v in out.items()}, "symbol": []}, np.array(ei), np.array(xi)


def slow(bars, entries, sides, parts, costs, measure, seed, draws, cell):
    o, size = bars["open"], sum(q for _, q in parts)
    longest = max(h for h, _ in parts)
    rng, base = np.random.default_rng(seed), []

    def whole(j, s):
        return sum(q / size * (s * (o[j + h] / o[j] - 1) - c) for (h, q), c in zip(parts, costs))
    room = {g: [j for j in range(len(o)) if cell[j] == g and j + longest < len(o)] for g in set(cell)}
    for _ in range(draws):
        base.append(robustness.measure_value([whole((js := room[cell[i]])[int(rng.random() * len(js))], s) for i, s in zip(entries, sides)], measure))
    v = robustness.measure_value([whole(i, s) for i, s in zip(entries, sides)], measure)
    return v, 100 * (sum(b < v for b in base) + 0.5 * sum(b == v for b in base)) / len(base)


VECTOR = json.loads((KC / "fixtures" / "robustness-parts-vectors.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("measure", sorted(VECTOR["matched_entry"]))
@pytest.mark.parametrize("case", ["matched_entry", "matched_entry_zero_open"])
def test_it_gives_the_apps_numbers(case, measure):
    """The vector the app's own test reads, made in NumPy with neither the app's nor the kit's code."""
    bars, x = daily_bars(), VECTOR["exits"]
    t = np.array([np.datetime64(b["date"], "ns").astype(np.int64) for b in bars])
    b = {"t": t, "open": np.array([b["open"] for b in bars]), "close": np.array([b["close"] for b in bars])}
    cell = [None if v is None or w is None else (v, w) for v, w in zip(*robustness.day_regimes(b))]
    if case == "matched_entry_zero_open":
        b["open"][VECTOR["zero_open"]] = 0
    ei, xi = np.array([r["entryIndex"] for r in x]), np.array([r["exitIndex"] for r in x])
    tr = {"side": np.array([1.0 if r["direction"] == "long" else -1.0 for r in x]), "qty": np.array([r.get("size", math.nan) for r in x]),
          "net": np.array([r["returnPct"] for r in x]), "cost": np.array([r["grossReturnPct"] - r["returnPct"] for r in x])}
    got = robustness.matched_entry(tr, b, ei, xi, cell, measure, VECTOR["seed"], VECTOR["draws"])
    for k, want in VECTOR[case][measure].items():
        assert math.isclose(got[k], want, rel_tol=1e-12, abs_tol=1e-12), k
    whole, first, _, parts = robustness.in_parts(tr, ei, xi)
    for i, want in enumerate(VECTOR["trades"]):
        assert (first[i], whole["side"][i], [h for h, _ in parts[i]]) == (want["entry"], want["side"], [p["held"] for p in want["parts"]])
        assert np.allclose([whole["net"][i], whole["cost"][i], *(w for _, w in parts[i])], [want["net"], want["cost"], *(p["share"] for p in want["parts"])],
                           rtol=0, atol=1e-15)


@pytest.mark.parametrize("measure", ["expectancy", "sharpe", "win_rate"])
def test_it_equals_the_slow_reference(measure):
    bars = market(1)
    cell = [("low", "up") if (j // 90) % 2 else ("high", "down") for j in range(900)]
    entries, sides = list(range(100, 860, 19)), [1.0 if k % 3 else -1.0 for k in range(40)]
    parts, costs = [(3, 1.0), (12, 3.0), (19, 2.0)], [0.001, 0.0004, -0.002]  # the last one was paid a dividend
    tr, ei, xi = run_of(bars, entries, sides, parts, costs)
    got = robustness.matched_entry(tr, bars, ei, xi, cell, measure, seed=5, draws=150)
    v, pct = slow(bars, entries, sides, parts, costs, measure, 5, 150, cell)
    assert got["trades"] == 40 and math.isclose(got["value"], v, rel_tol=1e-9) and math.isclose(got["percentile"], pct, abs_tol=1e-9)
    assert "the 120 rows of the trade list are 40 trades" in got["text"]


def test_runs_without_skill_are_ranked_evenly_whatever_the_parts():
    """One in five lies in the outer tenths. With every part drawn on its own it was about two in five: half as many real choices."""
    parts, ranks = [(8, 1.0), (12, 1.0)], []
    for s in range(200):
        bars, g = market(100 + s), np.random.default_rng(s)
        entries = sorted(g.choice(np.arange(5, 850), 30, replace=False).tolist())
        tr, ei, xi = run_of(bars, entries, g.choice([-1.0, 1.0], 30), parts)
        ranks.append(robustness.matched_entry(tr, bars, ei, xi, [("low", "up")] * 900, "expectancy", seed=s, draws=60)["percentile"])
    outer = np.mean([r < 10 or r > 90 for r in ranks])
    assert abs(np.mean(ranks) - 50) < 7 and outer < 0.29, (np.mean(ranks), outer)  # standard errors: 2.0 and 0.03


def test_a_run_without_parts_is_the_same_as_before():
    """The figures from before parts were known; the last digit of a sum differs between processors."""
    bars = market(1)
    entries, sides = list(range(100, 860, 19)), [1.0 if k % 3 else -1.0 for k in range(40)]
    tr, ei, xi = run_of(bars, entries, sides, [(7, 2.0)])
    got = robustness.matched_entry(tr, bars, ei, xi, [("low", "up")] * 900, "sharpe", seed=5, draws=150)
    assert {k: got[k] for k in GOLD} == pytest.approx(GOLD, rel=1e-12, abs=1e-14) and "groups" not in got and not {"parts", "together"} & set(got["text"].split())


GOLD = {'trades': 40, 'no_regime': 0, 'seed': 5, 'logged': False, 'value': -0.06745702558013494, 'baseline_p5': -0.26901745125105214, 'baseline_p50': -0.07493152381603667,
        'baseline_p95': 0.17838298325939553, 'difference': 0.007474498235901725, 'percentile': 53.333333333333336, 'draws': 150}
