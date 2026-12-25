# SPDX-License-Identifier: MIT
"""Descriptive maths on the user's own trades: ranges, bands and the MAE/MFE row.

General maths on the user's own inputs, never advice: no "best exit", no sizing, no verdict word.

- `streak_band`: the losing-streak and time-underwater band, measured in trades, from seeded reshuffles
  of the user's own trades (5th to 95th percentile of 1,000, seed 20261109, as the debrief's band).
  Reshuffling breaks loss clustering, so real streaks can run longer than the band.
- `honest_slices`: journal-style slices (weekday, hour, setup, ...) tested by Westfall-Young max-T on a
  Welch statistic with seeded permutations. Weekday slices shuffle whole days; other slices shuffle within
  each day. Slices under 30 trades (or with under 30 in the rest) show "too few" but still count as looked at.
- `mae_mfe`: maximum adverse and favourable excursion per trade from the user's bars, described only.
"""
from __future__ import annotations

import numpy as np

from .util import Refused

BAND_SEED = 20261109
BAND_RESAMPLES = 1000
SLICE_SEED = 20261125
SLICE_PERMUTATIONS = 10000
MIN_SLICE = 30
BAND_LABEL = "a band we drew from reshuffles of your own trades: not a verdict"
CLUSTER_CAVEAT = "Reshuffling breaks loss clustering, so real losing streaks can run longer than this band."


def max_losing_streak(pnl) -> int:
    best = run = 0
    for p in pnl:
        run = run + 1 if p < 0 else 0
        best = max(best, run)
    return best


def longest_underwater(pnl) -> int:
    """Longest run of trades with equity below its earlier peak (the start counts as a peak)."""
    eq = peak = 0.0
    best = run = 0
    for p in pnl:
        eq += p
        if eq < peak:
            run += 1
        else:
            peak, run = eq, 0
        best = max(best, run)
    return best


def streak_band(pnl, seed: int = BAND_SEED, resamples: int = BAND_RESAMPLES) -> dict:
    pnl = np.asarray(pnl, dtype=float)
    if len(pnl) < 30:
        return {"band": None, "text": "No band yet: type your limits, or drop at least 30 trades to draw one."}
    rng = np.random.default_rng(seed)
    ls, uw = np.empty(resamples), np.empty(resamples)
    for i in range(resamples):
        p = rng.permutation(pnl)
        ls[i], uw[i] = max_losing_streak(p), longest_underwater(p)
    obs_ls, obs_uw = max_losing_streak(pnl), longest_underwater(pnl)
    b = {"losing_streak": {"observed": obs_ls, "p5": float(np.percentile(ls, 5)), "p95": float(np.percentile(ls, 95))},
         "underwater": {"observed": obs_uw, "p5": float(np.percentile(uw, 5)), "p95": float(np.percentile(uw, 95))},
         "seed": seed, "resamples": resamples, "unit": "trades"}
    lines = []
    for key, name in (("losing_streak", "Longest losing streak"), ("underwater", "Longest time underwater")):
        x = b[key]
        where = "outside your band" if not (x["p5"] <= x["observed"] <= x["p95"]) else "inside your band"
        lines.append(f"{name}: {x['observed']} trades; {BAND_LABEL} runs {x['p5']:g} to {x['p95']:g}; {where}.")
    return {"band": b, "text": " ".join(lines) + " " + CLUSTER_CAVEAT}


# ---- honest slices ----

def _welch(x: np.ndarray, mask: np.ndarray) -> float:
    a, b = x[mask], x[~mask]
    va, vb = a.var(ddof=1), b.var(ddof=1)
    den = np.sqrt(va / len(a) + vb / len(b))
    return 0.0 if den == 0 else float((a.mean() - b.mean()) / den)


def _welch_all(x, labels, cats):
    return np.array([_welch(x, labels == c) for c in cats])


def honest_slices(pnl, labels, days, dimension: str, seed: int = SLICE_SEED,
                  permutations: int = SLICE_PERMUTATIONS) -> dict:
    """Slices of one dimension. `labels` per trade, `days` per trade (the trading day, any sortable key)."""
    x = np.asarray(pnl, dtype=float)
    labels = np.asarray(labels).astype(str)
    days = np.asarray(days).astype(str)
    cats = sorted(set(labels))
    sizes = {c: int((labels == c).sum()) for c in cats}
    tested = [c for c in cats if sizes[c] >= MIN_SLICE and len(x) - sizes[c] >= MIN_SLICE]
    rows = [{"slice": c, "trades": sizes[c], "status": "too few" if c not in tested else "tested"} for c in cats]
    if not tested:
        return {"dimension": dimension, "rows": rows, "looked_at": len(cats), "permutations": 0, "seed": seed}
    t_obs = _welch_all(x, labels, tested)
    rng = np.random.default_rng(seed)
    uniq_days, day_idx = np.unique(days, return_inverse=True)
    if dimension == "weekday":
        day_label = {}
        for d, l in zip(day_idx, labels):
            day_label.setdefault(d, l)
        base = np.array([day_label[d] for d in range(len(uniq_days))])
    groups = [np.where(day_idx == d)[0] for d in range(len(uniq_days))]
    maxt = np.empty(permutations)
    for i in range(permutations):
        if dimension == "weekday":  # shuffle whole days: each day keeps its trades together
            perm = base[rng.permutation(len(base))][day_idx]
        else:  # shuffle within each day
            perm = labels.copy()
            for g in groups:
                if len(g) > 1:
                    perm[g] = labels[g][rng.permutation(len(g))]
        maxt[i] = np.max(np.abs(_welch_all(x, perm, tested)))
    for r in rows:
        if r["status"] == "tested":
            k = tested.index(r["slice"])
            r["welch_t"] = float(t_obs[k])
            r["mean_in"] = float(x[labels == r["slice"]].mean())
            r["mean_rest"] = float(x[labels != r["slice"]].mean())
            r["adjusted_p"] = float((1 + (maxt >= abs(t_obs[k])).sum()) / (permutations + 1))
    return {"dimension": dimension, "rows": rows, "looked_at": len(cats), "permutations": permutations, "seed": seed,
            "note": "Every slice you looked at counts; a filter taken from a slice is a new version (a try)."}


# ---- MAE / MFE ----

def mae_mfe(tr: dict, bars: dict, mult: float = 1.0) -> dict:
    """Per-trade maximum adverse and favourable excursion, in price units (and R when `risk` is given). On daily bars the
    whole entry day and exit day count, because a daily bar doesn't say what came before the entry. `tr` is tradelist.whole's: a trade
    closed in parts is one row, from its entry to its last exit."""
    daily = "ts" not in bars
    bt = bars["session_date"].astype("datetime64[ns]").astype(np.int64) if daily else bars["ts"]
    day = 86400 * 10**9 if daily else 1
    mae, mfe = [], []
    for k in range(len(tr["entry_ts"])):
        sel = (bt >= tr["entry_ts"][k] // day * day) & (bt <= tr["exit_ts"][k])
        if not sel.any():
            raise Refused("A trade has no bars between its entry and exit; MAE/MFE need your bars. Nothing was computed.")
        hi, lo = bars["high"][sel].max(), bars["low"][sel].min()
        e, s = tr["entry_price"][k], tr["side"][k]
        mae.append(float(max(0.0, (e - lo) if s > 0 else (hi - e))))
        mfe.append(float(max(0.0, (hi - e) if s > 0 else (e - lo))))
    out = {"unit": "price", "mae": mae, "mfe": mfe}

    def desc(v):
        v = np.asarray(v)
        return {"mean": float(v.mean()), "median": float(np.median(v)), "p10": float(np.percentile(v, 10)),
                "p90": float(np.percentile(v, 90))}
    out["summary"] = {"mae": desc(mae), "mfe": desc(mfe)}
    if "risk" in tr:
        out["summary_r"] = {"mae": desc(np.array(mae) * tr["qty"] * mult / tr["risk"]),
                            "mfe": desc(np.array(mfe) * tr["qty"] * mult / tr["risk"])}
    parts = "A trade closed in parts is read from its entry to its last exit" + (", and in R at its full size. " if "risk" in tr else ". ")
    out["note"] = (parts if any(len(ks) > 1 for ks in tr.get("rows", [])) else "") + ("Daily bars: the whole entry day and exit day count, so each figure is the largest it can have been. " if daily else "") + \
        "Descriptive only. Each exit rule you then test is one more try: log it with qwk record --trades, same study."
    return out
