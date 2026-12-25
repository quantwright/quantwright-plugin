# SPDX-License-Identifier: MIT
"""`qwk weights`: the effective number of bets and weights.

Both read one file of daily returns, {rule: {date: return}}, written from the user's cards. The agent never
types a return, an ENB or a weight.

ENB: the participation ratio of the correlation matrix's eigenvalues, (sum of eigenvalues)^2 / (sum of squared
eigenvalues). It is n for n uncorrelated rules and 1 for rules that move together. It uses no weights.

Weights: the caller names the objective ("equal-risk" or "min-variance"). Each distinct
objective and weight set for the same rules is one counted try. The output says it is in-sample arithmetic, lists
the rules in the order given, and never ranks them.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from .util import Refused, iso, lab_dir, utcnow

MIN_SHARED = 60
OBJECTIVES = ("equal-risk", "min-variance")
LABEL = "in-sample arithmetic; not a recommendation"


def load(path: str) -> tuple[list[str], np.ndarray]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise Refused(f"{path} isn't a returns file ({{rule: {{date: return}}}}). Nothing was computed.")
    if not isinstance(raw, dict) or len(raw) < 2 or not all(isinstance(v, dict) for v in raw.values()):
        raise Refused("A returns file holds two or more rules, each {date: return}. Nothing was computed.")
    names = list(raw)
    shared = sorted(set.intersection(*(set(v) for v in raw.values())))
    if len(shared) < 2:
        raise Refused(f"These rules share {len(shared)} day(s), and a correlation needs at least 2. Nothing was computed.")
    m = np.array([[float(raw[k][d]) for d in shared] for k in names])
    if (m.std(axis=1, ddof=1) == 0).any():
        raise Refused("A rule's returns never change, so its correlation isn't defined. Nothing was computed.")
    return names, m


def few_days(m: np.ndarray) -> list[str]:
    n = m.shape[1]
    return [f"Only {n} shared days: under {MIN_SHARED}, a correlation can be far off by chance."] if n < MIN_SHARED else []


def enb(matrix: np.ndarray) -> float:
    ev = np.clip(np.linalg.eigvalsh(np.corrcoef(matrix)), 0.0, None)
    return float(ev.sum() ** 2 / (ev ** 2).sum())


def min_variance(matrix: np.ndarray) -> np.ndarray:
    cov = np.cov(matrix)
    x = np.linalg.solve(cov, np.ones(len(cov)))
    w = x / x.sum()
    if (w < 0).any():
        raise Refused("Minimum variance on these rules needs a negative weight, so no weights were set. "
                      "Nothing was computed.")
    return w


def equal_risk(matrix: np.ndarray, iters: int = 5000, tol: float = 1e-12) -> np.ndarray:
    """Equal risk contributions, by a fixed-point iteration from inverse volatility (long-only)."""
    cov = np.cov(matrix)
    w = 1.0 / np.sqrt(np.diag(cov))
    w /= w.sum()
    for _ in range(iters):
        nw = 1.0 / (cov @ w)
        nw /= nw.sum()
        nw = 0.5 * w + 0.5 * nw
        if np.abs(nw - w).max() < tol:
            return nw
        w = nw
    raise Refused("The equal-risk weights didn't settle. Nothing was computed.")


def _ledger(lab) -> Path:
    return lab_dir(lab) / "combine-weight-sets.jsonl"


def count_try(lab, names: list[str], objective: str, w: np.ndarray) -> int:
    """Log this objective and weight set for these rules once; return the distinct sets tried for them."""
    combo = hashlib.sha256(json.dumps(sorted(names)).encode()).hexdigest()[:16]
    wkey = [round(float(x), 6) for x in w]
    key = hashlib.sha256(json.dumps([objective, dict(zip(names, wkey))], sort_keys=True).encode()).hexdigest()[:16]
    p = _ledger(lab)
    rows = []
    if p.exists():
        rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not any(r["combo"] == combo and r["key"] == key for r in rows):
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"combo": combo, "key": key, "objective": objective, "at": iso(utcnow())}
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
        rows.append(rec)
    return len({r["key"] for r in rows if r["combo"] == combo})


def run_enb(path: str) -> str:
    names, m = load(path)
    return (f"Effective number of bets: {enb(m):.2f} of {len(names)} rules "
            "(1 means they move together; the number of rules means they don't). A described past; not a forecast."
            + "".join(" " + x for x in few_days(m)))


def run_weights(path: str, objective: str, lab=None) -> str:
    if objective not in OBJECTIVES:
        raise Refused(f"The objective is one of {', '.join(OBJECTIVES)}. Nothing was computed.")
    names, m = load(path)
    w = min_variance(m) if objective == "min-variance" else equal_risk(m)
    k = count_try(lab, names, objective, w)
    lines = [f"{objective} weights, {LABEL}:"]
    lines += [f"  {n}: {x:.4f}" for n, x in zip(names, w)]
    lines.append(f"Counted tries for this combination's weights: {k} (distinct objectives and weight sets). "
                 f"Use --weight-sets {k} in `qwk combine n`.")
    lines += [*few_days(m), "A described past; not a forecast."]
    return "\n".join(lines)


# Four more weightings, information only: they
# are in-sample arithmetic shown on request, counted like `calc` and never ranked.
INFO = "Information only: these methods haven't been independently reviewed. In-sample arithmetic, not a recommendation."
METHODS = {"hrp": "hierarchical risk parity", "erc": "equal risk contribution", "lw": "minimum variance on the "
           "Ledoit-Wolf shrunk covariance", "1n": "equal weights (1/N)"}


def ledoit_wolf(matrix: np.ndarray) -> np.ndarray:
    """Ledoit and Wolf (2004): the sample covariance shrunk toward mu*I by the estimated optimal intensity."""
    x = matrix.T - matrix.T.mean(axis=0)            # T x N, centred
    t, n = x.shape
    s = x.T @ x / t
    mu = np.trace(s) / n
    d2 = ((s - mu * np.eye(n)) ** 2).sum()
    b2 = sum(((np.outer(r, r) - s) ** 2).sum() for r in x) / t ** 2
    k = min(b2, d2) / d2 if d2 > 0 else 1.0
    return k * mu * np.eye(n) + (1 - k) * s


def hrp(matrix: np.ndarray) -> np.ndarray:
    """Lopez de Prado (2016): single-linkage tree on sqrt((1 - rho) / 2), its leaf order, then recursive bisection
    with inverse-variance weights inside each half."""
    from scipy.cluster.hierarchy import leaves_list, linkage
    from scipy.spatial.distance import squareform
    cov, corr = np.cov(matrix), np.corrcoef(matrix)
    dist = np.sqrt(np.clip((1.0 - corr) / 2.0, 0.0, None))
    np.fill_diagonal(dist, 0.0)
    order = list(leaves_list(linkage(squareform(dist, checks=False), method="single")))
    w = np.ones(len(cov))

    def cluster_var(idx):
        c = cov[np.ix_(idx, idx)]
        iv = 1.0 / np.diag(c)
        iv /= iv.sum()
        return float(iv @ c @ iv)
    parts = [order]
    while parts:
        parts = [p[i:j] for p in parts for i, j in ((0, len(p) // 2), (len(p) // 2, len(p))) if len(p) > 1]
        for k in range(0, len(parts), 2):
            left, right = parts[k], parts[k + 1]
            vl, vr = cluster_var(left), cluster_var(right)
            a = 1.0 - vl / (vl + vr)
            w[left] *= a
            w[right] *= 1.0 - a
    return w / w.sum()


def run_method(path: str, method: str, lab=None) -> str:
    names, m = load(path)
    if method == "1n":
        w = np.full(len(names), 1.0 / len(names))
    elif method == "erc":
        w = equal_risk(m)
    elif method == "lw":
        cov = ledoit_wolf(m)
        x = np.linalg.solve(cov, np.ones(len(cov)))
        w = x / x.sum()
        if (w < 0).any():
            raise Refused("Minimum variance on the shrunk covariance needs a negative weight, so no weights were set. "
                          "Nothing was computed.")
    else:
        w = hrp(m)
    k = count_try(lab, names, method, w)
    lines = [f"{method} ({METHODS[method]}) weights, {LABEL}:"]
    lines += [f"  {n}: {x:.4f}" for n, x in zip(names, w)]
    lines.append(f"Counted tries for this combination's weights: {k} (distinct objectives and weight sets). "
                 f"Use --weight-sets {k} in `qwk combine n`.")
    lines += [*few_days(m), INFO, "A described past; not a forecast."]
    return "\n".join(lines)
