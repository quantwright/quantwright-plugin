# SPDX-License-Identifier: MIT
"""Data-snooping tests for a grid of versions, and the mechanism-tied negative control.

Information only: nothing here changes a grade.

Input: a T x K matrix, one row per period and one column per version of the grid (one rule at each setting tried).
For the reality check, SPA and Romano-Wolf each cell is the version's performance over a benchmark (its return when
the benchmark is cash at 0); the question is whether any version beats 0. For the Model Confidence Set each cell is a
loss (lower is better; for returns, pass -returns).

All four resampling tests use one stationary bootstrap of the rows (the same rows for every column, so the
versions' correlation is kept), with a fixed seed and a stated mean block length.

- Politis, D. N. & Romano, J. P. (1994). "The Stationary Bootstrap." JASA 89(428), 1303-1313.
  Blocks start at a uniform random row and have geometric length with mean `block`; rows wrap round.
  The draws, in this order: starts = rng.integers(0, T, (B, T)), then u = rng.random((B, T)); a new block starts
  at row t when u[b, t] < 1/block (always at t = 0). rng = numpy.random.default_rng(seed).
- White, H. (2000). "A Reality Check for Data Snooping." Econometrica 68(5), 1097-1126.
- Hansen, P. R. (2005). "A Test for Superior Predictive Ability." Journal of Business & Economic Statistics 23(4),
  365-380. The consistent p-value, with the lower and upper ones beside it.
- Romano, J. P. & Wolf, M. (2005). "Stepwise Multiple Testing as Formalized Data Snooping." Econometrica 73(4),
  1237-1282; adjusted p-values as in Romano & Wolf (2016), Statistics & Probability Letters 113, 38-40.
- Hansen, P. R., Lunde, A. & Nason, J. M. (2011). "The Model Confidence Set." Econometrica 79(2), 453-497
  (the T_max statistic and its elimination rule).
- Harvey, C. R. & Liu, Y. (2015). "Backtesting." Journal of Portfolio Management 42(1), 13-28: the haircut Sharpe
  ratio implied by a multiple-testing adjusted p-value. Adjustments: Bonferroni; Holm, S. (1979), Scandinavian
  Journal of Statistics 6(2), 65-70; BHY, Benjamini, Y. & Yekutieli, D. (2001), Annals of Statistics 29(4),
  1165-1188.
- Lipsitch, M., Tchetgen Tchetgen, E. & Cohen, T. (2010). "Negative Controls: A Tool for Detecting Confounding and
  Bias in Observational Studies." Epidemiology 21(3), 383-388.

p-values from the bootstrap are the share of draws at or above the observed statistic (a tie counts against the
claim). Everything is numpy only.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from . import cardrows, stats

DEFAULT_DRAWS = 1000
DEFAULT_BLOCK = 10.0
DEFAULT_SEED = 7
MIN_PERIODS = 20
CONTROL_Z = 1.645  # one-sided 5%: the shuffled signal "still shows an edge" at or above this median t
METHODS = ("bonferroni", "holm", "bhy")
NAMES = {"bonferroni": "Bonferroni", "holm": "Holm", "bhy": "BHY"}
INFO = "Information only: these methods haven't been independently reviewed. They change no grade."


# ---------- input and the bootstrap ----------

def _matrix(x, min_cols: int = 1) -> np.ndarray:
    m = np.asarray(x, dtype=float)
    if m.ndim == 1:
        m = m[:, None]
    if m.ndim != 2:
        raise ValueError("the grid must be a T x K matrix (rows are periods, columns are versions)")
    t, k = m.shape
    if t < MIN_PERIODS:
        raise ValueError(f"the grid has {t} periods; these tests need at least {MIN_PERIODS}")
    if k < min_cols:
        raise ValueError(f"the grid has {k} versions; this test needs at least {min_cols}")
    if not np.isfinite(m).all():
        raise ValueError("the grid has a missing or infinite value")
    if (m.std(axis=0) == 0).any():
        raise ValueError("a version has no spread (every period the same), so there is nothing to test")
    return m


def stationary_bootstrap_indices(t: int, draws: int, block: float, rng: np.random.Generator) -> np.ndarray:
    """B x T row indices of the stationary bootstrap (Politis & Romano 1994), in the draw order the module states."""
    if block < 1:
        raise ValueError("the mean block length is at least 1 period")
    starts = rng.integers(0, t, size=(draws, t))
    u = rng.random((draws, t))
    new = u < 1.0 / block
    new[:, 0] = True
    pos = np.arange(t)
    last = np.maximum.accumulate(np.where(new, pos, 0), axis=1)  # where the current block started
    return (np.take_along_axis(starts, last, axis=1) + pos - last) % t


def bootstrap_means(x: np.ndarray, idx: np.ndarray) -> np.ndarray:
    """B x K: each column's mean over each draw's rows (counts @ x / T, so no B x T x K array is built)."""
    draws, t = idx.shape
    counts = np.bincount((idx + np.arange(draws)[:, None] * t).ravel(), minlength=draws * t).reshape(draws, t)
    with np.errstate(all="ignore"):  # macOS's BLAS raises false divide and overflow flags on finite numbers
        return counts @ x / t


def _boot(x, draws: int, block: float, seed: int, min_cols: int = 1):
    m = _matrix(x, min_cols)
    if int(draws) != draws or draws < 1:
        raise ValueError("draws is a whole number, 1 or more")
    idx = stationary_bootstrap_indices(len(m), int(draws), float(block), np.random.default_rng(seed))
    return m, m.mean(axis=0), bootstrap_means(m, idx)


def _settings(draws, block, seed) -> dict:
    return {"draws": int(draws), "block": float(block), "seed": int(seed), "bootstrap": "stationary (Politis-Romano)"}


def _omega(t: int, dbar: np.ndarray, means: np.ndarray) -> np.ndarray:
    """Each version's spread of sqrt(T) * mean, from the bootstrap: sqrt(mean_b (sqrt(T) (m*_b - dbar))^2)."""
    return np.sqrt(((np.sqrt(t) * (means - dbar)) ** 2).mean(axis=0))


# ---------- the four tests ----------

def reality_check(d, *, draws: int = DEFAULT_DRAWS, block: float = DEFAULT_BLOCK, seed: int = DEFAULT_SEED) -> dict:
    """White's Reality Check (White 2000). V = max_k sqrt(T) dbar_k; V*_b = max_k sqrt(T) (dbar*_bk - dbar_k);
    p = share of draws with V*_b >= V. Null: no version has a mean above 0."""
    x, dbar, means = _boot(d, draws, block, seed)
    t = len(x)
    stat = float(np.sqrt(t) * dbar.max())
    boot = np.sqrt(t) * (means - dbar).max(axis=1)
    return {"method": "White's Reality Check", "statistic": stat, "p_value": float((boot >= stat).mean()),
            "best": int(np.argmax(dbar)), "versions": x.shape[1], "periods": t, **_settings(draws, block, seed)}


def spa(d, *, draws: int = DEFAULT_DRAWS, block: float = DEFAULT_BLOCK, seed: int = DEFAULT_SEED) -> dict:
    """Hansen's test for superior predictive ability (Hansen 2005), studentized.

    T_SPA = max(max_k sqrt(T) dbar_k / w_k, 0), with w_k from the bootstrap (`_omega`). Draws are recentred at mu:
    T*_b = max(max_k sqrt(T) (dbar*_bk - mu_k) / w_k, 0). Consistent: mu_k = dbar_k when
    sqrt(T) dbar_k / w_k >= -sqrt(2 log log T), else 0 (a clearly poor version stops inflating the p-value).
    Lower: mu_k = max(dbar_k, 0). Upper: mu_k = dbar_k (the Reality Check's centring, studentized).
    """
    x, dbar, means = _boot(d, draws, block, seed)
    t = len(x)
    w = _omega(t, dbar, means)
    tstat = np.sqrt(t) * dbar / w
    stat = float(max(tstat.max(), 0.0))
    keep = tstat >= -math.sqrt(2 * math.log(math.log(t)))
    out = {}
    for name, mu in (("lower", np.maximum(dbar, 0.0)), ("consistent", np.where(keep, dbar, 0.0)), ("upper", dbar)):
        tb = np.maximum((np.sqrt(t) * (means - mu) / w).max(axis=1), 0.0)
        out[name] = float((tb >= stat).mean())
    return {"method": "Hansen's SPA", "statistic": stat, "p_value": out["consistent"], "p_lower": out["lower"],
            "p_upper": out["upper"], "best": int(np.argmax(tstat)), "versions": x.shape[1], "periods": t,
            **_settings(draws, block, seed)}


def romano_wolf(d, *, alpha: float = 0.05, draws: int = DEFAULT_DRAWS, block: float = DEFAULT_BLOCK,
                seed: int = DEFAULT_SEED) -> dict:
    """Romano-Wolf stepdown (Romano & Wolf 2005), studentized, one adjusted p-value per version.

    t_k = sqrt(T) dbar_k / w_k; t*_bk = sqrt(T) (dbar*_bk - dbar_k) / w_k. With the versions in order of falling
    t_k, version j's raw p = share of draws where the max of t*_b over versions j..K is >= t_j; the adjusted p is
    the running max of the raw ones (Romano & Wolf 2016). A version stands when its adjusted p <= alpha; the
    familywise error is controlled at alpha. The first adjusted p is the studentized Reality Check.
    """
    x, dbar, means = _boot(d, draws, block, seed)
    t, k = x.shape
    w = _omega(t, dbar, means)
    tstat = np.sqrt(t) * dbar / w
    tb = np.sqrt(t) * (means - dbar) / w
    order = np.argsort(-tstat, kind="stable")
    suffix_max = np.maximum.accumulate(tb[:, order][:, ::-1], axis=1)[:, ::-1]
    raw = (suffix_max >= tstat[order][None, :]).mean(axis=0)
    adj = np.empty(k)
    adj[order] = np.maximum.accumulate(raw)
    return {"method": "Romano-Wolf stepdown", "t": tstat.tolist(), "p_adjusted": adj.tolist(), "alpha": alpha,
            "stands": [int(j) for j in range(k) if adj[j] <= alpha], "versions": k, "periods": t,
            **_settings(draws, block, seed)}


def model_confidence_set(losses, *, alpha: float = 0.10, draws: int = DEFAULT_DRAWS, block: float = DEFAULT_BLOCK,
                         seed: int = DEFAULT_SEED) -> dict:
    """The Model Confidence Set (Hansen, Lunde & Nason 2011), T_max statistic, on losses (lower is better).

    In the set M still alive: d_i = Lbar_i - mean_{j in M} Lbar_j, var_i = mean_b (d*_bi - d_i)^2,
    t_i = d_i / sqrt(var_i), T_max = max_i t_i, T*_b = max_i (d*_bi - d_i) / sqrt(var_i),
    p_M = share of draws with T*_b >= T_max. The version with the largest t_i goes; its MCS p-value is the running
    max of p_M so far; the last one standing has p = 1. The set at level 1 - alpha keeps every version with p >= alpha.
    The same bootstrap draws serve every step.
    """
    x, lbar, means = _boot(losses, draws, block, seed, min_cols=2)
    k = x.shape[1]
    alive, p_mcs, running, eliminated = list(range(k)), np.ones(k), 0.0, []
    while len(alive) > 1:
        a = np.array(alive)
        d = lbar[a] - lbar[a].mean()
        db = means[:, a] - means[:, a].mean(axis=1, keepdims=True)
        var = ((db - d) ** 2).mean(axis=0)
        sd = np.sqrt(np.where(var > 0, var, np.inf))
        ti = d / sd
        p = float((((db - d) / sd).max(axis=1) >= ti.max()).mean())
        running = max(running, p)
        worst = int(a[int(np.argmax(ti))])
        p_mcs[worst] = running
        eliminated.append(worst)
        alive.remove(worst)
    return {"method": "Model Confidence Set", "p_mcs": p_mcs.tolist(), "alpha": alpha,
            "kept": [int(j) for j in range(k) if p_mcs[j] >= alpha], "eliminated_in_order": eliminated,
            "versions": k, "periods": len(x), **_settings(draws, block, seed)}


# ---------- the haircut Sharpe (Harvey & Liu 2015) ----------

def adjust_pvalues(p, method: str) -> np.ndarray:
    """Bonferroni: min(K p, 1). Holm: step-down, max_{j<=i} min((K-j+1) p_(j), 1). BHY: step-up,
    min_{j>=i} min(K c(K) p_(j) / j, 1) with c(K) = sum_{i<=K} 1/i (Benjamini & Yekutieli 2001, any dependence)."""
    p = np.asarray(p, dtype=float)
    k = len(p)
    if method == "bonferroni":
        return np.minimum(k * p, 1.0)
    order = np.argsort(p, kind="stable")
    ps, out = p[order], np.empty(k)
    if method == "holm":
        out[order] = np.maximum.accumulate(np.minimum((k - np.arange(k)) * ps, 1.0))
    elif method == "bhy":
        c = float((1.0 / np.arange(1, k + 1)).sum())
        out[order] = np.minimum.accumulate(np.minimum(k * c * ps / np.arange(1, k + 1), 1.0)[::-1])[::-1]
    else:
        raise ValueError(f"unknown adjustment {method}; one of {', '.join(METHODS)}")
    return out


def single_pvalues(returns) -> tuple[np.ndarray, np.ndarray]:
    """Each version's per-period Sharpe (mean / sd, ddof 1) and its one-sided p-value for a mean above 0,
    p = 1 - Phi(SR sqrt(T)) (iid t-ratio; no autocorrelation correction). Phi from erfc, so small p stay exact."""
    x = _matrix(returns)
    sr = x.mean(axis=0) / x.std(axis=0, ddof=1)
    t = sr * math.sqrt(len(x))
    return sr, np.array([0.5 * math.erfc(v / math.sqrt(2)) for v in t])


def haircut_sharpe(returns) -> dict:
    """Harvey & Liu (2015) haircut Sharpe of the grid's best version (the highest Sharpe), per adjustment.

    The best version's p-value is adjusted for all K versions; the haircut Sharpe is the Sharpe that adjusted p
    implies: SR_adj = -Phi^-1(p_adj) / sqrt(T), floored at 0 (a 100% haircut when p_adj >= 0.5). Phi^-1 is the
    server's (Acklam), so K = 1 gives back the Sharpe to about 1e-9. One-sided p-values by our choice.
    Per-period Sharpe: multiply by sqrt(periods a year) to annualise.
    """
    sr, p = single_pvalues(returns)
    t = len(np.asarray(returns))
    best = int(np.argmax(sr))
    out = {"best": best, "sharpe": float(sr[best]), "p_single": p.tolist(), "versions": len(sr), "periods": t}
    for method in METHODS:
        pa = float(adjust_pvalues(p, method)[best])
        ta = -stats.normal_inv_cdf(max(pa, np.finfo(float).tiny)) if pa < 0.5 else 0.0
        adj = max(ta, 0.0) / math.sqrt(t)
        out[method] = {"p_adjusted": pa, "sharpe": adj,
                       "haircut": (1.0 - adj / float(sr[best])) if sr[best] > 0 else None}
    return out


# ---------- the mechanism-tied negative control ----------

def shuffle_holding(signal, rng: np.random.Generator) -> np.ndarray:
    """The signal with its timing broken and its holding pattern kept: the same trades (each nonzero run, with its
    value and length) and the same flat spells (zero runs, lengths kept), each put in a random order and
    interleaved again. Two trades of the same value that land side by side read as one longer trade."""
    s = np.asarray(signal, dtype=float)
    cut = np.flatnonzero(np.diff(s) != 0) + 1
    starts = np.concatenate([[0], cut])
    lengths = np.diff(np.concatenate([starts, [len(s)]]))
    values = s[starts]
    gaps, episodes = [0], []
    for v, n in zip(values, lengths):
        if v == 0:
            gaps[-1] += int(n)
        else:
            episodes.append((v, int(n)))
            gaps.append(0)
    ep = [episodes[i] for i in rng.permutation(len(episodes))]
    gp = [gaps[i] for i in rng.permutation(len(gaps))]
    vals, lens = [0.0], [gp[0]]
    for (v, n), g in zip(ep, gp[1:]):
        vals += [v, 0.0]
        lens += [n, g]
    return np.repeat(np.array(vals), np.array(lens))


def hold_pipeline(asset_returns):
    """The plain pipeline: the position in each period (set before it) times the asset's return in it."""
    a = np.asarray(asset_returns, dtype=float)
    return lambda position: np.asarray(position, dtype=float) * a


def _t(r: np.ndarray) -> float:
    sd = r.std(ddof=1)
    return 0.0 if sd == 0 else float(r.mean() / (sd / math.sqrt(len(r))))


def mechanism_control(signal, pipeline, *, shuffles: int = 200, seed: int = DEFAULT_SEED) -> dict:
    """After Lipsitch et al. 2010: a negative control that breaks the claimed mechanism and keeps everything else.

    `pipeline(signal) -> per-period returns` is the user's own path from signal to returns (positions, holding,
    exits, costs), run unchanged on the real signal and on `shuffles` copies whose timing is shuffled
    (`shuffle_holding`). The shuffled signal should earn nothing. If the typical shuffle's t-ratio is still at or
    above 1.645 (one-sided 5%), something other than the signal's timing earns: market drift, plain exposure, or
    a leak in the pipeline. Then the edge isn't the mechanism. `timing_p` is the share of shuffles that did at
    least as well as the real timing.
    """
    s = np.asarray(signal, dtype=float)
    if len(s) < MIN_PERIODS or not np.isfinite(s).all():
        raise ValueError(f"the signal needs at least {MIN_PERIODS} finite periods")
    if int(shuffles) != shuffles or shuffles < 1:
        raise ValueError("shuffles is a whole number, 1 or more")
    obs = np.asarray(pipeline(s), dtype=float)
    rng = np.random.default_rng(seed)
    means, ts = [], []
    for _ in range(int(shuffles)):
        r = np.asarray(pipeline(shuffle_holding(s, rng)), dtype=float)
        means.append(float(r.mean()))
        ts.append(_t(r))
    means_a = np.array(means)
    control_t = float(np.median(ts))
    return {"method": "mechanism-tied negative control (shuffled signal, holding pattern kept)",
            "observed_mean": float(obs.mean()), "observed_t": _t(obs), "control_mean": float(means_a.mean()),
            "control_t_median": control_t, "timing_p": float((means_a >= obs.mean()).mean()),
            "control_shows_edge": control_t >= CONTROL_Z, "edge_is_not_the_mechanism": control_t >= CONTROL_Z,
            "shuffles": int(shuffles), "seed": int(seed), "periods": len(s)}


# ---------- all of it on one grid ----------

def grid_report(returns, *, draws: int = DEFAULT_DRAWS, block: float = DEFAULT_BLOCK, seed: int = DEFAULT_SEED,
                alpha: float = 0.05, mcs_alpha: float = 0.10) -> dict:
    """Every grid test on one returns matrix, with the same bootstrap draws (MCS on -returns as losses)."""
    x = _matrix(returns, min_cols=2)
    kw = {"draws": draws, "block": block, "seed": seed}
    return {"reality_check": reality_check(x, **kw), "spa": spa(x, **kw),
            "romano_wolf": romano_wolf(x, alpha=alpha, **kw),
            "mcs": model_confidence_set(-x, alpha=mcs_alpha, **kw), "haircut": haircut_sharpe(x)}


# ---------- qwk snooping ----------

def _f(v: float, n: int = 3) -> str:
    return f"{v:.{n}f}"


def render_grid(r: dict, labels: list[str], periods_per_year: float) -> str:
    rc, sp, rw, mc, hc = r["reality_check"], r["spa"], r["romano_wolf"], r["mcs"], r["haircut"]
    k, t = rc["versions"], rc["periods"]

    def pn(v: float) -> str:  # no draw at or above: the p-value is below one draw's share, not 0
        return f"< {1 / rc['draws']:.2g}" if v == 0 else _f(v)

    def pv(v: float) -> str:
        return pn(v) if v == 0 else f"= {pn(v)}"

    ann = math.sqrt(periods_per_year)
    names = lambda idx: ", ".join(labels[i] for i in idx)  # noqa: E731
    lines = [f"Data-snooping checks on {k} versions over {t} periods. {INFO}",
             f"Stationary bootstrap (Politis-Romano): {rc['draws']:,} draws, mean block {rc['block']:g} periods, "
             f"seed {rc['seed']}.",
             f"White's Reality Check: p {pv(rc['p_value'])}, the chance that the best of {k} versions looks this "
             "good when none of them has an edge.",
             f"Hansen's SPA (consistent): p {pv(sp['p_value'])} (lower {pn(sp['p_lower'])}, "
             f"upper {pn(sp['p_upper'])})."]
    if rw["stands"]:
        lines.append(f"Romano-Wolf stepdown at {rw['alpha']:.0%} familywise: {len(rw['stands'])} of {k} versions "
                     "still above zero after allowing for the whole grid: "
                     + ", ".join(f"{labels[i]} (adjusted p {pv(rw['p_adjusted'][i])})" for i in rw["stands"]) + ".")
    else:
        lines.append(f"Romano-Wolf stepdown at {rw['alpha']:.0%} familywise: no version is still above zero after "
                     "allowing for the whole grid.")
    left = (f"{len(mc['kept'])} of {k} versions can't be told apart from the best: {names(mc['kept'])}." if len(mc["kept"]) > 1 else
            f"of {k} versions, only the best itself, {names(mc['kept'])}, is left.")
    lines.append(f"Model Confidence Set at {1 - mc['alpha']:.0%}: {left}")
    adj = ", ".join(f"{NAMES[m]} {_f(hc[m]['sharpe'] * ann, 2)}" for m in METHODS)
    lines.append(f"Haircut Sharpe of the best version ({labels[hc['best']]}), annualised at {periods_per_year:g} "
                 f"periods a year: {_f(hc['sharpe'] * ann, 2)} before; {adj}.")
    return "\n".join(lines)


def render_control(r: dict) -> str:
    lines = [f"Mechanism control: the same signal with its timing shuffled and its holding pattern kept, "
             f"{r['shuffles']} shuffles, seed {r['seed']}. {INFO}",
             f"Real signal: mean {r['observed_mean']:.6g} a period (t {_f(r['observed_t'], 2)}). Shuffled signal: "
             f"mean {r['control_mean']:.6g} (median t {_f(r['control_t_median'], 2)}).",
             f"{_f(r['timing_p'] * 100, 1)}% of the shuffles did at least as well as the real timing."]
    if r["edge_is_not_the_mechanism"]:
        lines.append("The shuffled signal still shows an edge, so the timing may not be what earns it: look for "
                     "market drift, plain exposure or a leak in the pipeline.")
    else:
        lines.append("The shuffled signal shows no clear edge.")
    return "\n".join(lines)


def read_matrix(p: Path) -> tuple[list[str], np.ndarray]:
    """A CSV with a header row of version names and one row of numbers per period."""
    with open(p, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.reader(f) if r]
    if len(rows) < 2:
        raise ValueError(f"{p} has no rows under its header")
    labels = [c.strip() for c in rows[0]]
    try:
        m = np.array([[float(c) for c in r] for r in rows[1:]], dtype=float)
    except ValueError:
        raise ValueError(f"{p} has a cell that isn't a number")
    if m.ndim != 2 or m.shape[1] != len(labels):
        raise ValueError(f"{p}: every row needs one number per version in the header")
    return labels, m


# ---------- qwk snooping pbo: the card's PBO maths on a grid ----------

def pbo_report(m, partitions: int = stats.PBO_BLOCKS) -> dict:
    """stats.pbo_cscv (Bailey, Borwein, Lopez de Prado & Zhu 2015), the maths behind the card's PBO and vectors/pbo.json."""
    m = np.asarray(m, dtype=float)
    if partitions < 2 or partitions % 2:
        raise ValueError("partitions must be an even number, 2 or more")
    pbo = stats.pbo_cscv(m, partitions)
    return {"method": "PBO by CSCV", "pbo": pbo, "partitions": partitions, "versions": int(m.shape[1]),
            "periods": int(m.shape[0]), **({} if pbo is not None else {"note": f"No overfitting figure: it {stats.PBO_NEEDS}; "
            f"this grid has {m.shape[1]} versions over {m.shape[0]}."})}


def render_pbo(r: dict) -> str:
    if r["pbo"] is None:
        return r["note"]
    return (f"Probability of backtest overfitting (CSCV, {r['partitions']} partitions, {r['versions']} versions over "
            f"{r['periods']} periods): {r['pbo']:.0%}. That is the share of in-sample/out-of-sample splits in which the "
            "version best in sample ranked at or below the median out of sample.")


# ---------- qwk snooping erase ----------

# The erase row's label. None: it matches the app's shared vectors, so it prints no "information only" line. Set it to INFO to put the label back: this is the one place.
ERASE_LABEL: str | None = None


def erase_from_trades(path: Path, measure: str = "sharpe", bar: float = 0.0, multiplier: float | None = None) -> dict:
    """The erase row on a trade list; one entry with all its exits is one trade. Each trade's return is on its notional (net P&L / (entry
    price x quantity x multiplier)), net of the costs already in the trade list (its pnl column, else the prices)."""
    from . import card
    from .data import specs
    from .tradelist import whole
    tr = card.read_trades(path)
    if len(tr["entry_ts"]) == 0:
        raise ValueError(f"{path} has no trades")
    mult = multiplier or (specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0)
    tr = whole(tr, card.net_pnl(tr, None, None, mult))
    notional = tr["entry_price"] * tr["qty"] * mult
    if not (notional > 0).all():
        raise ValueError("a trade has no entry notional (price x quantity x multiplier), so its return can't be read")
    rets = [float(x) for x in tr["net"] / notional]
    row = cardrows.erase_row(rets, measure, bar)
    return {"row": row, "trades": len(rets), "measure": measure, "bar": bar, "direction": cardrows.DIRECTION,
            "information_only": ERASE_LABEL is not None}


def render_erase(res: dict) -> str:
    r, n, measure, bar = res["row"], res["trades"], res["measure"], res["bar"]
    head = f"How much would it take to erase this? {n} trades, measure {measure}, bar {bar:g}."
    lines = [head + (f" {ERASE_LABEL}" if ERASE_LABEL else "")]
    if not r["computed"]:
        lines.append(r["text"])
        return "\n".join(lines)
    lines.append(f"Tries: the deflated Sharpe reaches the luck line at {r['tries']:,} tries." if r["tries"] is not None
                 else f"Tries: the deflated Sharpe stays above the luck line at {cardrows.ERASE_MAX_TRIES:,} tries.")
    lines.append(cardrows.DIRECTION)
    unit = ("The bar is per trade (the mean over the standard deviation of the trades' returns), not annualised. "
            if measure == "sharpe" else "")
    be = r["break_even_cost_bp"]
    lines.append((f"Break-even cost: an extra {be:.1f} bp of notional per round trip, on top of the costs already in "
                  f"your trades, brings the {measure} to the bar. " if math.isfinite(be) else
                  f"Break-even cost: no extra cost up to 1,000,000 bp per round trip brings the {measure} to the bar. ")
                 + unit + "Returns are on each trade's notional.")
    k = r["trades_to_remove"]
    lines.append(f"Best trades: removing the best {k} of {n} trades brings it to the bar; the remaining trades are kept "
                 "as they were (no path effects re-simulated)." if k is not None else
                 f"Best trades: removing best trades (keeping 2 of {n} or more) doesn't bring it to the bar.")
    return "\n".join(lines)


def add_parsers(sub) -> None:
    sn = sub.add_parser("snooping", help="data-snooping checks on a grid of versions, and the mechanism control "
                        "(information only)")
    sns = sn.add_subparsers(dest="scmd", required=True)
    g = sns.add_parser("grid", help="White's Reality Check, Hansen's SPA, Romano-Wolf, the Model Confidence Set "
                       "and the haircut Sharpe")
    src = g.add_mutually_exclusive_group(required=True)
    src.add_argument("--matrix", help="a CSV: a header row of version names, then one row of returns per period")
    src.add_argument("--study", help="the versions you logged in this study (qwk record --trades --capital)")
    g.add_argument("--lab")
    g.add_argument("--capital", type=float)
    g.add_argument("--bars", help="with --study: the bars the versions ran on, for trades held over a day")
    g.add_argument("--draws", type=int, default=DEFAULT_DRAWS)
    g.add_argument("--block", type=float, default=DEFAULT_BLOCK, help="mean block length, in periods")
    g.add_argument("--seed", type=int, default=DEFAULT_SEED)
    g.add_argument("--alpha", type=float, default=0.05, help="Romano-Wolf familywise level")
    g.add_argument("--mcs-alpha", type=float, default=0.10)
    g.add_argument("--periods-per-year", type=float, default=252)
    g.add_argument("--json", action="store_true")
    p = sns.add_parser("pbo", help="the probability of backtest overfitting (CSCV) on a grid of versions")
    psrc = p.add_mutually_exclusive_group(required=True)
    psrc.add_argument("--matrix", help="a CSV: a header row of version names, then one row of returns per period")
    psrc.add_argument("--study", help="the versions you logged in this study (qwk record --trades --capital)")
    p.add_argument("--lab")
    p.add_argument("--capital", type=float)
    p.add_argument("--bars", help="with --study: the bars the versions ran on, for trades held over a day")
    p.add_argument("--partitions", type=int, default=stats.PBO_BLOCKS, help="row blocks for CSCV (even; default 16)")
    p.add_argument("--json", action="store_true")
    e = sns.add_parser("erase", help="how much would it take to erase this: tries to luck, break-even cost, best trades")
    e.add_argument("--trades", required=True, help="your trade list (DATA-CONTRACT.md trades)")
    e.add_argument("--measure", default="sharpe", choices=cardrows.MEASURES, help="the study's measure (default sharpe)")
    e.add_argument("--bar", type=float, default=0.0, help="the bar for that measure, per trade (default 0)")
    e.add_argument("--multiplier", type=float, help="contract multiplier (default: qwk's contract-spec table, else 1)")
    e.add_argument("--json", action="store_true")
    c = sns.add_parser("control", help="the mechanism-tied negative control on your positions and the asset's returns")
    c.add_argument("--file", required=True, help="a CSV with columns position (held in the period, set before it) "
                   "and asset_return")
    c.add_argument("--shuffles", type=int, default=200)
    c.add_argument("--seed", type=int, default=DEFAULT_SEED)
    c.add_argument("--json", action="store_true")


def run(a, deps) -> int:
    from .util import OK, Refused
    try:
        if a.scmd == "erase":
            res = erase_from_trades(Path(a.trades), a.measure, a.bar, a.multiplier)
            print(json.dumps(res, indent=1) if a.json else render_erase(res), file=deps.out)
            return OK
        if a.scmd == "control":
            with open(a.file, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            if not rows or not {"position", "asset_return"} <= set(rows[0]):
                raise Refused(f"{a.file} needs the columns position and asset_return. Nothing was computed.")
            pos = np.array([float(r["position"]) for r in rows])
            res = mechanism_control(pos, hold_pipeline([float(r["asset_return"]) for r in rows]),
                                    shuffles=a.shuffles, seed=a.seed)
            print(json.dumps(res, indent=1) if a.json else render_control(res), file=deps.out)
            return OK
        read = None
        if a.matrix:
            labels, m = read_matrix(Path(a.matrix))
        else:
            from . import card
            variants, read = card._variant_returns(a.study, a.lab, a.capital, card.read_bars(Path(a.bars)) if a.bars else None)
            if len(variants) < 2:
                raise Refused(f"These checks need at least two versions of one rule: {read['text']}. Nothing was computed.")
            labels, m = card.variant_labels(variants), card.variant_matrix(variants)
        if m.ndim != 2 or m.shape[1] < 2:
            raise Refused("These checks need at least two versions of one rule. Nothing was computed.")
        if a.scmd == "pbo":
            res = pbo_report(m, a.partitions)
            _print_grid(a, deps, res, labels, read, render_pbo(res))
            return OK
        res = grid_report(m, draws=a.draws, block=a.block, seed=a.seed, alpha=a.alpha, mcs_alpha=a.mcs_alpha)
    except ValueError as e:
        raise Refused(f"{str(e)[:1].upper()}{str(e)[1:]}. Nothing was computed.")
    _print_grid(a, deps, res, labels, read, render_grid(res, labels, a.periods_per_year))
    return OK


def _print_grid(a, deps, res: dict, labels: list, read: dict | None, text: str) -> None:
    """The figures, and for a study how many of its versions they were made from and how many trades were left out."""
    if a.json:
        print(json.dumps({**res, "labels": labels, **({"versions_read": read["text"]} if read else {})}, indent=1), file=deps.out)
    else:
        print(text + (f"\n{read['text']}." if read and (read["read"] < read["logged"] or read.get("trades_left_out")) else ""), file=deps.out)
