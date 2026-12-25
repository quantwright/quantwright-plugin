# SPDX-License-Identifier: MIT
"""Exact statistics, ported from the server's lib/deflatedSharpe.ts.

Same formulas and constants as the server, so the kit and the server agree to 1e-9 on the same
inputs. Pure Python plus numpy where noted.
"""
from __future__ import annotations

import math
from typing import Sequence

EULER = 0.5772156649


def normal_cdf(x: float) -> float:
    """Abramowitz-Stegun 7.1.26 as in the server's `normalCdf` (max error about 1e-7 against the true CDF)."""
    a1, a2, a3, a4, a5 = 0.254829592, -0.284496736, 1.421413741, -1.453152027, 1.061405429
    p = 0.3275911
    sign = -1 if x < 0 else 1
    ax = abs(x) / math.sqrt(2)
    t = 1.0 / (1.0 + p * ax)
    y = 1.0 - ((((a5 * t + a4) * t + a3) * t + a2) * t + a1) * t * math.exp(-ax * ax)
    return 0.5 * (1.0 + sign * y)


_A = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
      1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
_B = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
      6.680131188771972e+01, -1.328068155288572e+01]
_C = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
      -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
_D = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]


def normal_inv_cdf(p: float) -> float:
    """Acklam's rational approximation, as the server's `normalInvCdf`."""
    if p <= 0:
        return -math.inf
    if p >= 1:
        return math.inf
    a, b, c, d = _A, _B, _C, _D
    plow = 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p <= 1 - plow:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)
    q = math.sqrt(-2 * math.log(1 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)


def skewness(v: Sequence[float]) -> float:
    n = len(v)
    if n < 3:
        return 0.0
    m = sum(v) / n
    m2 = sum((x - m) ** 2 for x in v) / n
    m3 = sum((x - m) ** 3 for x in v) / n
    return 0.0 if m2 == 0 else m3 / m2 ** 1.5


def excess_kurtosis(v: Sequence[float]) -> float:
    n = len(v)
    if n < 4:
        return 0.0
    m = sum(v) / n
    m2 = sum((x - m) ** 2 for x in v) / n
    m4 = sum((x - m) ** 4 for x in v) / n
    return 0.0 if m2 == 0 else m4 / (m2 * m2) - 3


def probabilistic_sharpe(sr: float, n: int, skew: float, kurt: float, benchmark: float = 0.0) -> float:
    if n < 2:
        return 0.0
    denom = max(1 - skew * sr + ((kurt + 2) / 4) * sr * sr, 1e-9)
    return normal_cdf((sr - benchmark) * math.sqrt((n - 1) / denom))


def expected_max_sharpe(num_trials: float, trial_sharpe_variance: float) -> float:
    if num_trials <= 1:
        return 0.0
    sd = math.sqrt(trial_sharpe_variance)
    a = (1 - EULER) * normal_inv_cdf(1 - 1 / num_trials)
    b = EULER * normal_inv_cdf(1 - 1 / (num_trials * math.e))
    return max(0.0, sd * (a + b))


def deflated_sharpe(sr: float, n: int, skew: float, kurt: float, num_trials: float = 1,
                    trial_sharpe_variance: float = 1.0) -> float:
    bench = expected_max_sharpe(num_trials, trial_sharpe_variance) if num_trials > 1 else 0.0
    return probabilistic_sharpe(sr, n, skew, kurt, bench)


def min_track_record_length(sr: float, skew: float, kurt: float, benchmark: float = 0.0,
                            confidence: float = 0.95) -> float:
    if sr <= benchmark:
        return math.inf
    z = normal_inv_cdf(confidence)
    denom = max(1 - skew * sr + ((kurt + 2) / 4) * sr * sr, 1e-9)
    d = sr - benchmark
    return 1 + denom * (z / d) * (z / d)


def per_trade_summary(returns: Sequence[float], num_trials: float = 1) -> dict | None:
    """The server's `summarizeConfidence` core: per-trade Sharpe, PSR and DSR at N."""
    n = len(returns)
    if n < 2:
        return None
    m = sum(returns) / n
    var = sum((r - m) ** 2 for r in returns) / (n - 1)
    sd = math.sqrt(var)
    if sd == 0:
        return None
    sr = m / sd
    sk, ku = skewness(returns), excess_kurtosis(returns)
    psr = probabilistic_sharpe(sr, n, sk, ku, 0)
    tsv = (1 + 0.5 * sr * sr) / n
    dsr = deflated_sharpe(sr, n, sk, ku, num_trials, tsv) if num_trials > 1 else psr
    return {"sharpe_per_trade": sr, "n": n, "skew": sk, "excess_kurtosis": ku, "psr": psr, "dsr": dsr,
            "trial_sharpe_variance": tsv}


def combined_n(counted_per_rule: Sequence[int], weight_sets: int) -> int:
    """N for a combination's deflated Sharpe.

    The sum of each rule's tries (max(typed, logged) per rule), plus one for every weight set tried after
    the first (rules with 10, 25 and 40 tries give N = 75, and 76 after a second weight set).
    """
    if int(weight_sets) != weight_sets or weight_sets < 1:
        raise ValueError("a combination has at least one weight set")
    if any(int(c) != c or c < 0 for c in counted_per_rule):
        raise ValueError("each rule's tries must be a whole number, 0 or more")
    return int(sum(counted_per_rule)) + int(weight_sets) - 1


def annualised_sharpe(daily: Sequence[float], periods: int = 252) -> float | None:
    """None too when a day lost the whole account: after that there are no returns to speak of."""
    n = len(daily)
    if n < 2 or min(daily) <= -1:
        return None
    m = sum(daily) / n
    sd = math.sqrt(sum((r - m) ** 2 for r in daily) / (n - 1))
    return None if sd == 0 else m / sd * math.sqrt(periods)


def drawdown_path(equity: Sequence[float]) -> list[float]:
    out, peak = [], -math.inf
    for v in equity:
        peak = max(peak, v)
        out.append(v / peak - 1.0 if peak > 0 else 0.0)
    return out


PBO_BLOCKS, PBO_MIN_VERSIONS, PBO_MIN_DAYS = 16, 11, 10  # as the app's lib/pbo.ts (the paper's S = 16 and its section 4)
PBO_NEEDS = f"needs at least {PBO_MIN_VERSIONS} versions over the same {PBO_BLOCKS * PBO_MIN_DAYS} days or more"


def pbo_cscv(matrix, partitions: int = PBO_BLOCKS) -> float | None:
    """Probability of backtest overfitting by CSCV (Bailey, Borwein, Lopez de Prado, Zhu 2017), as the app computes it.

    `matrix` is T x K (rows = days, columns = versions). The T mod S oldest rows are dropped so the S blocks are equal;
    every half/half combination picks the in-sample best version by Sharpe and reads its out-of-sample rank. Returns
    the share of combinations where that rank is at or below the median. None under 11 versions or 10 days a block:
    with few versions the rank has too few steps to mean anything.
    """
    import itertools

    import numpy as np

    m = np.asarray(matrix, dtype=float)
    t, k = m.shape
    per = t // partitions
    if k < PBO_MIN_VERSIONS or partitions % 2 or per < PBO_MIN_DAYS:
        return None
    x = m[t - per * partitions:].reshape(partitions, per, k)
    sums, squares = x.sum(axis=1), (x * x).sum(axis=1)
    half = partitions // 2
    ins = np.zeros((math.comb(partitions, half), partitions))
    ins[np.arange(len(ins))[:, None], list(itertools.combinations(range(partitions), half))] = 1.0
    n = per * half

    def perf(pick):
        out = np.empty((len(pick), k))
        with np.errstate(all="ignore"):  # inf x 0 below, and matmul's false warnings on macOS
            for j in range(k):  # version by version, so two equal versions get equal figures and tie
                a = pick @ sums[:, j]
                sd = np.sqrt(np.maximum((pick @ squares[:, j] - a * a / n) / (n - 1), 0.0))
                flat = np.where(a == 0, 0.0, np.sign(a) * np.inf)  # no spread at all: the app's rule
                out[:, j] = np.divide(a / n, sd, out=flat, where=sd > 0)
        return out

    best = perf(ins).argmax(axis=1)
    oos = perf(1.0 - ins)
    mine = oos[np.arange(len(oos)), best][:, None]
    rank = (oos < mine).sum(axis=1) + ((oos == mine).sum(axis=1) + 1) / 2
    return float((2 * rank <= k + 1).mean())
