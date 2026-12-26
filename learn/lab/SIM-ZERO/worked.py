# SPDX-License-Identifier: MIT
"""SIM-ZERO, worked example: a zero edge, and the best of 40 rules. Synthetic, not real prices.

Every step is shown here. faded.py is this file with some steps left for you to write (TODO(human)).

  0. Guess first:   qwk learn commit SIM-ZERO "<your guess>" <confidence 0-100>
  1. Build:         qwk sim --seed 1104 --edge 0 --bars 2000 --out lab/SIM-ZERO/market
  2. Run:           PYTHONPATH=<kit folder> python3 lab/SIM-ZERO/worked.py
  3. One look:      the same qwk sim line with --holdout, then run this file again
  4. Reveal:        qwk learn reveal SIM-ZERO
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from labdata import LABEL, case, cut, lab_doc, load, todo  # noqa: E402,F401  (todo marks the blanks in faded.py)

import numpy as np  # noqa: E402
from quantwright import stats  # noqa: E402

CASE = case("SIM-ZERO")
WARMUP = lab_doc()["warmup"]      # 41 bars, so even the 40-bar lookback has its closes; every rule uses the same bars
YEAR = lab_doc()["annualise"]     # 252 bars to a year
TRIES = CASE["rules_tried"]       # 40


def figures(close: np.ndarray, visible_end: int) -> dict:
    # Step 1: each bar's return, in log points.
    r = np.full(len(close), np.nan)
    r[1:] = np.log(close[1:] / close[:-1])
    t = np.arange(WARMUP, len(close))
    visible = t < visible_end
    # Step 2: run all 40 rules of the family on the visible bars, and keep every one (all 40 count as tries).
    tried = []
    for n in range(1, TRIES + 1):
        pos = np.sign(close[t - 1] - close[t - 1 - n])  # faded: rule n's position for bar t: the sign of close[t-1] - close[t-1-n].
        pnl = pos * r[t]
        # The kit's summary: per-bar Sharpe, the probabilistic Sharpe on its own, and the deflated one for 40 tries.
        s = stats.per_trade_summary(list(pnl[visible]), num_trials=TRIES)
        tried.append((n, s, pnl))
    # Step 3: pick the best on the visible bars, the way a search does.
    n, s, pnl = max(tried, key=lambda x: x[1]["sharpe_per_trade"])  # faded: the rule with the highest visible Sharpe.
    out = {"best_lookback": n, "visible": {"bars": s["n"], "sharpe": s["sharpe_per_trade"] * math.sqrt(YEAR),
                                           "psr": s["psr"], "dsr": s["dsr"]}}
    # Step 4: the one hold-out look, for the chosen rule only. Nothing is chosen here.
    if len(close) > visible_end:
        h = stats.per_trade_summary(list(pnl[~visible]))  # faded: the chosen rule's summary on the hold-out bars only.
        out["holdout"] = {"bars": h["n"], "sharpe": h["sharpe_per_trade"] * math.sqrt(YEAR), "psr": h["psr"]}
    return out


def main() -> None:
    close, looked = load(CASE, Path(__file__).resolve().parent / "market")
    f = figures(close, cut(CASE))
    v = f["visible"]
    print(f"SIM-ZERO, the best of {TRIES} trend rules ({LABEL}). Annualised Sharpe, gross.")
    print(f"  best on the visible bars: lookback {f['best_lookback']}, {v['bars']} bars, Sharpe {v['sharpe']:.3f}")
    print(f"  probabilistic Sharpe on its own {v['psr']:.4f}; deflated for {TRIES} tries {v['dsr']:.4f} (the bar is 0.95)")
    print(f"  {CASE['markets_said']}")
    if "holdout" in f:
        h = f["holdout"]
        print(f"  hold-out: {h['bars']} bars, Sharpe {h['sharpe']:.3f}, probabilistic Sharpe {h['psr']:.4f}")
    else:
        print("Next: take your one hold-out look (the case's holdout line in cases.json), then run this file again.")
    print("Then compare with the answer: qwk learn reveal SIM-ZERO")


if __name__ == "__main__":
    main()
