# SPDX-License-Identifier: MIT
"""Local walk-forward and purged cross-validation over the versions you logged.

Both re-run the choice you made, honestly: in each window the version with the best Sharpe on the data before it (or
outside it, for purged CV) is chosen, and its Sharpe on the next, unseen window is what counts. Purged CV drops the
training days within `purge_days` before each test fold (trades that span the boundary would leak) and embargoes the
`embargo_days` after it (de Prado, AFML ch. 7). Inputs are the daily returns of each logged version on a common date
grid; nothing here is fitted, and each window is a look, not a new try.

Also the shake-up (visible rank against hidden rank), as a chart series for `qwk card --json`, and the e-value path,
which is the court's (quantwright/court.py; hidden from cards).
"""
from __future__ import annotations

import math

import numpy as np

from . import court, stats
from .util import Refused

MIN_BLOCK_DAYS = 20


def _sr(x, year: int = 252) -> float | None:
    return stats.annualised_sharpe(list(x), year)


def _best(mat: np.ndarray, rows: np.ndarray, year: int = 252) -> tuple[int, float | None]:
    scores = [_sr(mat[rows, j], year) for j in range(mat.shape[1])]
    vals = [(-math.inf if s is None else s) for s in scores]
    j = int(np.argmax(vals))
    return j, scores[j]


def walk_forward(mat: np.ndarray, labels: list[str], windows: int = 4, year: int = 252) -> dict | None:
    """Anchored walk-forward: blocks 0..i-1 in sample, block i out of sample, i = 1..windows."""
    t, k = mat.shape
    if k < 2 or t < (windows + 1) * MIN_BLOCK_DAYS:
        return None
    edges = np.linspace(0, t, windows + 2).astype(int)
    ins, outs, chosen, names = [], [], [], []
    for i in range(1, windows + 1):
        is_rows = np.arange(0, edges[i])
        oos_rows = np.arange(edges[i], edges[i + 1])
        j, s_in = _best(mat, is_rows, year)
        ins.append(_r(s_in))
        outs.append(_r(_sr(mat[oos_rows, j], year)))
        chosen.append(labels[j])
        names.append(f"w{i}")
    return {"x_unit": "Window", "y_unit": "Sharpe", "labels": names, "in_sample": ins, "out_of_sample": outs,
            "chosen": chosen, "method": f"anchored, {windows} windows; the best in-sample version is scored on the "
                                        "next window"}


def purged_cv(mat: np.ndarray, labels: list[str], folds: int = 5, purge_days: int = 5,
              embargo_days: int = 5, year: int = 252) -> dict | None:
    t, k = mat.shape
    if k < 2 or t < folds * MIN_BLOCK_DAYS:
        return None
    if purge_days < 0 or embargo_days < 0 or folds < 2:
        raise Refused("folds must be 2 or more; purge and embargo days 0 or more.")
    out = {"folds": [], "chosen": [], "train_sharpe": [], "test_sharpe": [], "purge_days": purge_days,
           "embargo_days": embargo_days, "x_unit": "Fold", "y_unit": "Sharpe"}
    for f in range(folds):
        test, train = split_rows(t, folds, f, purge_days, embargo_days)
        j, s_tr = _best(mat, train, year)
        out["folds"].append(f"f{f + 1}")
        out["chosen"].append(labels[j])
        out["train_sharpe"].append(_r(s_tr))
        out["test_sharpe"].append(_r(_sr(mat[test, j], year)))
    return out


def split_rows(t: int, folds: int, f: int, purge_days: int, embargo_days: int) -> tuple[np.ndarray, np.ndarray]:
    """(test rows, train rows) of fold f: train drops the purge before the fold and the embargo after it."""
    edges = np.linspace(0, t, folds + 1).astype(int)
    lo, hi = edges[f], edges[f + 1]
    idx = np.arange(t)
    test = (idx >= lo) & (idx < hi)
    train = ~test & ~((idx >= lo - purge_days) & (idx < lo)) & ~((idx >= hi) & (idx < hi + embargo_days))
    return np.where(test)[0], np.where(train)[0]


def shakeup(mat: np.ndarray, labels: list[str], visible_share: float = 0.7) -> dict | None:
    """Rank of each version on the first 70% of dates against its rank on the last 30% (1 = best)."""
    t, k = mat.shape
    cut = int(t * visible_share)
    if k < 2 or cut < MIN_BLOCK_DAYS or t - cut < MIN_BLOCK_DAYS:
        return None

    def ranks(rows):
        s = [(-math.inf if v is None else v) for v in (_sr(mat[rows, j]) for j in range(k))]
        order = sorted(range(k), key=lambda j: (-s[j], j))
        r = [0] * k
        for pos, j in enumerate(order):
            r[j] = pos + 1
        return r
    vis, hid = ranks(np.arange(cut)), ranks(np.arange(cut, t))
    return {"left_unit": "Visible rank (first 70% of dates)", "right_unit": "Hidden rank (last 30% of dates)",
            "items": [{"label": labels[j], "visible_rank": vis[j], "hidden_rank": hid[j]} for j in range(k)]}


# One e-value method everywhere. The sign-test betting e-process that stood here tested "wins no more often than
# it loses", not the mean, and isn't the court's method; the path is now the court's.
evalue_path = court.evalue_path


def _r(x):
    return None if x is None or not math.isfinite(x) else round(float(x), 12)
