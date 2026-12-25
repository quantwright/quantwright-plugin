# SPDX-License-Identifier: MIT
"""SIM-PLANTED, worked example: a planted edge. Synthetic, not real prices.

Every step is shown here. faded.py is this file with some steps left for you to write (TODO(human)).

  0. Guess first:   qwk learn commit SIM-PLANTED "<your guess>" <confidence 0-100>
  1. Build:         qwk sim --seed 1101 --edge 0.1 --bars 2000 --out lab/SIM-PLANTED/market
  2. Run:           PYTHONPATH=<kit folder> python3 lab/SIM-PLANTED/worked.py
  3. One look:      the same qwk sim line with --holdout, then run this file again
  4. Reveal:        qwk learn reveal SIM-PLANTED
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from labdata import LABEL, case, cut, lab_doc, load, todo  # noqa: E402,F401  (todo marks the blanks in faded.py)

import numpy as np  # noqa: E402
from quantwright import stats  # noqa: E402

CASE = case("SIM-PLANTED")
WARMUP = lab_doc()["warmup"]      # the first 41 bars only feed the rule's lookback
YEAR = lab_doc()["annualise"]     # 252 bars to a year, to annualise a per-bar Sharpe
Z95 = stats.normal_inv_cdf(0.975)


def summary(pnl: np.ndarray) -> dict:
    """The kit's own statistics for one window of the rule's per-bar returns."""
    s = stats.per_trade_summary(list(pnl))
    sr, n = s["sharpe_per_trade"], s["n"]
    # The Sharpe's standard error, from the same formula as the kit's probabilistic Sharpe (it allows for skew and tails).
    se = math.sqrt(max(1 - s["skew"] * sr + (s["excess_kurtosis"] + 2) / 4 * sr * sr, 1e-9) / (n - 1))
    return {"bars": n, "sharpe": sr * math.sqrt(YEAR), "low": (sr - Z95 * se) * math.sqrt(YEAR),
            "high": (sr + Z95 * se) * math.sqrt(YEAR), "psr": s["psr"]}


def figures(close: np.ndarray, visible_end: int) -> dict:
    # Step 1: each bar's return, in log points: r[t] = ln(close[t] / close[t-1]).
    r = np.full(len(close), np.nan)
    r[1:] = np.log(close[1:] / close[:-1])
    # Step 2: the rule's position for bar t, from closes before t only: +1 after an up day, -1 after a down day.
    t = np.arange(WARMUP, len(close))
    pos = np.sign(close[t - 1] - close[t - 2])  # faded: the position for each bar t, using close[t-1] and close[t-2] only.
    # Step 3: what the rule earns on bar t: its position times the bar's return.
    pnl = pos * r[t]  # faded: the rule's return on each bar t, from pos and r.
    # Step 4: one rule, fixed in advance, so no deflation is needed. Read the visible bars, the hold-out, and all of them.
    out = {"visible": summary(pnl[t < visible_end])}
    if len(close) > visible_end:
        out["holdout"] = summary(pnl[t >= visible_end])
        out["all"] = summary(pnl)  # faded: the summary over every bar after the warm-up.
    return out


def main() -> None:
    close, looked = load(CASE, Path(__file__).resolve().parent / "market")
    f = figures(close, cut(CASE))
    print(f"SIM-PLANTED, the one-day trend rule ({LABEL}). Annualised Sharpe, gross, with its 95% range.")
    for name, s in f.items():
        print(f"  {name:8} {s['bars']:5d} bars  Sharpe {s['sharpe']:6.3f}  range {s['low']:6.3f} to {s['high']:6.3f}"
              f"  probabilistic Sharpe {s['psr']:.4f}")
    if not looked:
        print("Next: take your one hold-out look (the case's holdout line in cases.json), then run this file again.")
    print("Then compare with the answer: qwk learn reveal SIM-PLANTED")


if __name__ == "__main__":
    main()
