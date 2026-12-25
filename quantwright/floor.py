# SPDX-License-Identifier: MIT
"""The floor on a passed check: a pass says what it could have caught.

After a check passes ("nothing found"), qwk re-runs the same check K times on the user's own data with a
synthetic effect planted at a ladder of sizes. The smallest size caught in at least 70% of the runs is
printed. If even the largest size is caught in under 70%, the check is blind on this data and exits 2.
It calls the existing checks through their public functions and changes none of them.

`look_ahead_floor` covers the look-ahead check (planted 1, 2 and 5 bars). `edge_floor` is the same method
for a check on trades (a per-trade mean shift of 0.1, 0.25 and 0.5 of the trades' standard deviation): the
check is passed in as a function from per-trade results to "found something".
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from . import sim
from .util import NOT_CHECKED, OK, Refused

K_DEFAULT = 20
SHARE = 0.70
LOOK_AHEAD_BARS = (1, 2, 5)
EDGE_SD = (0.1, 0.25, 0.5)
WINDOW = 600


def seed_from_id(seed_id: str) -> int:
    """The issued seed's id, as the integer that drives every random choice here (so a run reproduces)."""
    return int(hashlib.sha256(seed_id.encode("utf-8")).hexdigest()[:8], 16)


def _planted(rule, k: int):
    """`rule` with a k-bar look-ahead: it reads close[t+k] at t."""
    def leaky(close: np.ndarray) -> np.ndarray:
        return rule(np.concatenate([close[k:], np.full(k, close[-1])]))
    return leaky


def _smallest(rates: dict, sizes) -> tuple:
    for s in sizes:
        if rates[s] >= SHARE:
            return s, rates
    return None, rates


def look_ahead_floor(close, seed: int, k_runs: int = K_DEFAULT, rule=None, sizes=LOOK_AHEAD_BARS) -> dict:
    close = np.asarray(close, dtype=float)
    rule = rule or sim.clean_rule
    rng = np.random.default_rng(seed)
    n = min(WINDOW, len(close))
    caught = {s: 0 for s in sizes}
    for _ in range(k_runs):
        a = int(rng.integers(0, len(close) - n + 1))
        w = close[a:a + n]
        for s in sizes:
            if sim.truncation_check(_planted(rule, s), w):
                caught[s] += 1
    rates = {s: caught[s] / k_runs for s in sizes}
    best, _ = _smallest(rates, sizes)
    return {"check": "look-ahead", "unit": "bar(s)", "k": k_runs, "smallest": best, "rates": rates,
            "largest": sizes[-1], "blind": best is None}


def edge_floor(pnl, check, seed: int, k_runs: int = K_DEFAULT, sizes=EDGE_SD, name: str = "edge") -> dict:
    """`check(pnl) -> True` when it finds the planted effect. Each run resamples the user's trades."""
    pnl = np.asarray(pnl, dtype=float)
    sd = float(pnl.std(ddof=1)) if len(pnl) > 1 else 0.0
    rng = np.random.default_rng(seed)
    caught = {s: 0 for s in sizes}
    for _ in range(k_runs):
        draw = rng.choice(pnl, size=len(pnl), replace=True)
        for s in sizes:
            if check(draw + s * sd):
                caught[s] += 1
    rates = {s: caught[s] / k_runs for s in sizes}
    best, _ = _smallest(rates, sizes)
    return {"check": name, "unit": "of the trades' standard deviation", "k": k_runs, "smallest": best, "rates": rates,
            "largest": sizes[-1], "blind": best is None}


def render(r: dict, seed_id: str) -> tuple[int, str]:
    tail = f"K={r['k']} runs, seed {seed_id}"
    if r["blind"]:
        top = r["rates"][r["largest"]]
        return NOT_CHECKED, (f"not checked (blind): this data can't show a {r['check']} problem of size "
                             f"{r['largest']} (caught in {top:.0%} of runs; {tail}).")
    return OK, (f"smallest effect it could have caught: {r['smallest']} {r['unit']} "
                f"(caught in {r['rates'][r['smallest']]:.0%} of runs; {tail}).")


def add_parsers(sub) -> None:
    f = sub.add_parser("floor", help="what a passed check could have caught on your data (planted effects)")
    fs = f.add_subparsers(dest="fcmd", required=True)
    la = fs.add_parser("look-ahead", help="plant a 1, 2 and 5 bar look-ahead and re-run the look-ahead check")
    la.add_argument("bars", help="your bars file")
    la.add_argument("--seed-id", default="local", help="the seed id from `qwk commitment seed` (default: local)")
    la.add_argument("-k", type=int, default=K_DEFAULT, help="runs per size (default 20)")


def run(a, deps) -> int:
    from .robustness import read_bars
    if a.k < 1:
        raise Refused("-k must be 1 or more. Nothing was run.")
    _, bars = read_bars(Path(a.bars))
    close = bars["close"]
    if len(close) < 100:
        raise Refused(f"{a.bars} has {len(close)} bars; the look-ahead floor needs at least 100. Nothing was run.")
    r = look_ahead_floor(close, seed_from_id(a.seed_id), a.k)
    code, text = render(r, a.seed_id)
    print(text, file=deps.out if code == OK else deps.err)
    return code
