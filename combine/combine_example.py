# SPDX-License-Identifier: MIT
"""Plain numpy for the combine skill. The one exact piece, the combined number of tries N, is also in qwk.

Weights are the user's own, equal, or inverse volatility. A search over weights counts every set it tries.
"""
from __future__ import annotations

import numpy as np


def combined_n(counted_per_rule: list[int], combination_tries: int) -> int:
    """N for the combined deflated Sharpe: the rules' counted tries plus the combination's own tries beyond its
    first weight set. Rules with 10, 25 and 40 tries give N = 75, and 76 after a second weight set (as qwk computes it)."""
    if combination_tries < 1:
        raise ValueError("a combination counts at least one try")
    return int(sum(counted_per_rule)) + int(combination_tries) - 1


def align(returns: dict[str, dict[str, float]]) -> tuple[list[str], np.ndarray]:
    """Daily returns per rule keyed by date string. Keep only the dates every rule has."""
    shared = sorted(set.intersection(*(set(r) for r in returns.values())))
    if len(shared) < 60:
        print(f"Only {len(shared)} shared days: under 60, a correlation can be far off by chance.")
    return shared, np.array([[returns[k][d] for d in shared] for k in returns])


def stated_weights(weights: list[float]) -> np.ndarray:
    w = np.array(weights, dtype=float)
    if abs(w.sum() - 1.0) > 1e-9:
        print(f"Weights add to {w.sum():g}, not 1; used as they are.")
    return w


def inverse_vol_weights(matrix: np.ndarray) -> np.ndarray:
    """Each weight proportional to 1 / the rule's own daily standard deviation (ddof=1), summing to 1."""
    inv = 1.0 / matrix.std(axis=1, ddof=1)
    return inv / inv.sum()


def correlation(matrix: np.ndarray) -> np.ndarray:
    return np.corrcoef(matrix)


def max_drawdown(daily: np.ndarray) -> tuple[float, int]:
    """Max drawdown of compounded daily returns (a fraction, negative) and its longest duration in days."""
    eq = np.cumprod(1.0 + daily)
    peak = np.maximum.accumulate(np.concatenate([[1.0], eq]))[1:]
    dd = eq / peak - 1.0
    longest = run = 0
    for v in dd:
        run = run + 1 if v < 0 else 0
        longest = max(longest, run)
    return float(dd.min()), longest


def combine(matrix: np.ndarray, weights: np.ndarray) -> np.ndarray:
    return weights @ matrix
