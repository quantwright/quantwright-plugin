# SPDX-License-Identifier: MIT
"""SIM-REPLICATE, worked example: does a stated result hold on its synthetic twin? Synthetic, not real prices.

Every step is shown here. faded.py is this file with some steps left for you to write (TODO(human)).

  0. Guess first:   qwk learn commit SIM-REPLICATE "<your guess>" <confidence 0-100>
  1. Build:         qwk sim --seed 1103 --edge 0.05 --bars 2000 --out lab/SIM-REPLICATE/market
  2. Run:           PYTHONPATH=<kit folder> python3 lab/SIM-REPLICATE/worked.py
  3. One look:      the same qwk sim line with --holdout, then run this file again
  4. Reveal:        qwk learn reveal SIM-REPLICATE

The stated result is a textbook value, not a paper's: cases.json says where it comes from.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from labdata import LABEL, case, cut, lab_doc, load, todo  # noqa: E402,F401  (todo marks the blanks in faded.py)

import numpy as np  # noqa: E402
from quantwright import stats  # noqa: E402

CASE = case("SIM-REPLICATE")
WARMUP = lab_doc()["warmup"]
YEAR = lab_doc()["annualise"]
STATED = CASE["stated"]["sharpe_annualised"]   # 0.6338 annualised, gross
Z95 = stats.normal_inv_cdf(0.975)


def figures(close: np.ndarray, visible_end: int) -> dict:
    # Step 1: each bar's return, in log points.
    r = np.full(len(close), np.nan)
    r[1:] = np.log(close[1:] / close[:-1])
    # Step 2: the rule exactly as stated: +1 after an up day, -1 after a down day. Nothing is tuned.
    t = np.arange(WARMUP, len(close))
    pnl = np.sign(close[t - 1] - close[t - 2]) * r[t]
    # Step 3: a replication with nothing to choose uses every bar it has: the visible ones and, after the look, the hold-out.
    s = stats.per_trade_summary(list(pnl))
    sr, n, sk, ku = s["sharpe_per_trade"], s["n"], s["skew"], s["excess_kurtosis"]
    se = math.sqrt(max(1 - sk * sr + (ku + 2) / 4 * sr * sr, 1e-9) / (n - 1))
    # Step 4: test the stated value, not zero. The kit's probabilistic Sharpe with the stated per-bar Sharpe as the bar:
    # near 0 the twin is clearly below the stated value, near 1 clearly above; between 0.025 and 0.975 it holds.
    stated_per_bar = STATED / math.sqrt(YEAR)  # faded: the stated Sharpe, per bar instead of per year.
    p_stated = stats.probabilistic_sharpe(sr, n, sk, ku, stated_per_bar)  # faded: the probabilistic Sharpe with the stated value as the bar.
    # Step 5: and, apart from that, can this one twin tell the rule from no edge at all?
    p_zero = s["psr"]
    return {"bars": n, "with_holdout": len(close) > visible_end, "sharpe": sr * math.sqrt(YEAR),
            "low": (sr - Z95 * se) * math.sqrt(YEAR), "high": (sr + Z95 * se) * math.sqrt(YEAR),
            "p_stated": p_stated, "holds": bool(0.025 <= p_stated <= 0.975), "p_zero": p_zero, "detected": bool(p_zero > 0.95)}


def main() -> None:
    close, looked = load(CASE, Path(__file__).resolve().parent / "market")
    f = figures(close, cut(CASE))
    print(f"SIM-REPLICATE, the one-day trend rule against its stated Sharpe of {STATED} ({LABEL}). Annualised, gross.")
    print(f"  {f['bars']} bars{'' if looked else ' (visible only)'}: Sharpe {f['sharpe']:.3f}, 95% range {f['low']:.3f} "
          f"to {f['high']:.3f}")
    print(f"  against the stated value: probabilistic Sharpe {f['p_stated']:.4f} (holds between 0.025 and 0.975)")
    print(f"  against zero: probabilistic Sharpe {f['p_zero']:.4f} (the bar is 0.95)")
    if not looked:
        print("Next: take your one hold-out look (the case's holdout line in cases.json), then run this file again.")
    print("Then compare with the answer: qwk learn reveal SIM-REPLICATE")


if __name__ == "__main__":
    main()
