# SPDX-License-Identifier: MIT
"""A slow loop reference for every grid test, written from the papers' definitions, against the
fast numpy version on fixed Sim grids and seeds. Romano-Wolf's reference is the 2005 stepwise rejection (sets of
versions rejected step by step), not the adjusted-p form the fast version uses."""
from __future__ import annotations

import math

import numpy as np
import pytest

from quantwright import snooping, stats


def ref_indices(t, draws, block, seed):
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, t, size=(draws, t)).tolist()
    u = rng.random((draws, t)).tolist()
    out = []
    for b in range(draws):
        row = []
        for i in range(t):
            row.append(starts[b][i] if i == 0 or u[b][i] < 1.0 / block else (row[-1] + 1) % t)
        out.append(row)
    return out


def ref_means(x, idx):
    k = len(x[0])
    return [[sum(x[i][j] for i in row) / len(row) for j in range(k)] for row in idx]


def ref_boot(x, draws, block, seed):
    x = np.asarray(x, dtype=float).tolist()
    t, k = len(x), len(x[0])
    dbar = [sum(r[j] for r in x) / t for j in range(k)]
    return x, dbar, ref_means(x, ref_indices(t, draws, block, seed))


def ref_omega(t, dbar, m):
    return [math.sqrt(sum((math.sqrt(t) * (row[j] - dbar[j])) ** 2 for row in m) / len(m)) for j in range(len(dbar))]


def ref_reality_check(x, draws, block, seed):
    x, dbar, m = ref_boot(x, draws, block, seed)
    t = len(x)
    stat = math.sqrt(t) * max(dbar)
    hits = sum(1 for row in m if max(math.sqrt(t) * (row[j] - dbar[j]) for j in range(len(dbar))) >= stat)
    return stat, hits / draws


def ref_spa(x, draws, block, seed):
    x, dbar, m = ref_boot(x, draws, block, seed)
    t, k = len(x), len(dbar)
    w = ref_omega(t, dbar, m)
    ts = [math.sqrt(t) * dbar[j] / w[j] for j in range(k)]
    stat = max(max(ts), 0.0)
    thr = -math.sqrt(2 * math.log(math.log(t)))
    mus = {"lower": [max(d, 0.0) for d in dbar], "consistent": [dbar[j] if ts[j] >= thr else 0.0 for j in range(k)],
           "upper": list(dbar)}
    out = {}
    for name, mu in mus.items():
        hits = 0
        for row in m:
            tb = max(max(math.sqrt(t) * (row[j] - mu[j]) / w[j] for j in range(k)), 0.0)
            hits += tb >= stat
        out[name] = hits / draws
    return stat, out


def ref_romano_wolf_stands(x, alpha, draws, block, seed):
    """Romano & Wolf (2005), stepwise: reject every active version whose t beats the max over the active set in all
    but at most alpha * B draws; drop the rejected ones; repeat until a step rejects nothing."""
    x, dbar, m = ref_boot(x, draws, block, seed)
    t, k = len(x), len(dbar)
    w = ref_omega(t, dbar, m)
    ts = [math.sqrt(t) * dbar[j] / w[j] for j in range(k)]
    tb = [[math.sqrt(t) * (row[j] - dbar[j]) / w[j] for j in range(k)] for row in m]
    active, stands = set(range(k)), set()
    while active:
        mx = [max(r[j] for j in active) for r in tb]
        new = {j for j in active if sum(1 for v in mx if v >= ts[j]) <= alpha * draws}
        if not new:
            break
        stands |= new
        active -= new
    return sorted(stands)


def ref_mcs(losses, draws, block, seed):
    x, lbar, m = ref_boot(losses, draws, block, seed)
    k = len(lbar)
    alive, p_out, running = list(range(k)), [1.0] * k, 0.0
    while len(alive) > 1:
        mean_l = sum(lbar[j] for j in alive) / len(alive)
        d = {j: lbar[j] - mean_l for j in alive}
        db = [{j: row[j] - sum(row[i] for i in alive) / len(alive) for j in alive} for row in m]
        sd = {}
        for j in alive:
            v = sum((r[j] - d[j]) ** 2 for r in db) / len(db)
            sd[j] = math.sqrt(v) if v > 0 else math.inf
        ti = {j: d[j] / sd[j] for j in alive}
        tmax = max(ti.values())
        p = sum(1 for r in db if max((r[j] - d[j]) / sd[j] for j in alive) >= tmax) / draws
        running = max(running, p)
        worst = max(alive, key=lambda j: (ti[j], -alive.index(j)))
        p_out[worst] = running
        alive.remove(worst)
    return p_out


def grid(seed, t=60, k=4, planted=None, mean=0.4):
    x = np.random.default_rng(seed).normal(0.0, 1.0, (t, k))
    if planted is not None:
        x[:, planted] += mean
    return x


CASES = [(501, None, 7.0), (502, 1, 3.0), (503, 3, 1.0), (504, 0, 12.5)]


@pytest.mark.parametrize("seed,planted,block", CASES)
def test_bootstrap_indices_match_the_loop(seed, planted, block):
    fast = snooping.stationary_bootstrap_indices(60, 50, block, np.random.default_rng(seed))
    assert fast.tolist() == ref_indices(60, 50, block, seed)


@pytest.mark.parametrize("seed,planted,block", CASES)
def test_reality_check_and_spa_match_the_loop(seed, planted, block):
    x = grid(seed, planted=planted)
    kw = {"draws": 120, "block": block, "seed": seed + 1}
    stat, p = ref_reality_check(x, **kw)
    rc = snooping.reality_check(x, **kw)
    assert rc["statistic"] == pytest.approx(stat, abs=1e-12) and rc["p_value"] == p
    stat, ps = ref_spa(x, **kw)
    s = snooping.spa(x, **kw)
    assert s["statistic"] == pytest.approx(stat, abs=1e-9)
    assert (s["p_lower"], s["p_value"], s["p_upper"]) == (ps["lower"], ps["consistent"], ps["upper"])


@pytest.mark.parametrize("seed,planted,block", CASES)
def test_romano_wolf_adjusted_p_agrees_with_the_2005_stepwise_rejections(seed, planted, block):
    x = grid(seed, k=6, planted=planted)
    x[:, 5] += 0.25  # a second, weaker edge, so the steps go past the first
    kw = {"draws": 150, "block": block, "seed": seed + 2}
    rw = snooping.romano_wolf(x, **kw)
    for alpha in (0.01, 0.05, 0.1, 0.2, 0.5):
        got = [j for j, p in enumerate(rw["p_adjusted"]) if p <= alpha]
        assert got == ref_romano_wolf_stands(x, alpha, **kw), alpha


@pytest.mark.parametrize("seed,planted,block", CASES)
def test_model_confidence_set_matches_the_loop(seed, planted, block):
    losses = -grid(seed, k=5, planted=planted)
    kw = {"draws": 120, "block": block, "seed": seed + 3}
    assert snooping.model_confidence_set(losses, **kw)["p_mcs"] == ref_mcs(losses, **kw)


def test_p_value_adjustments_by_hand():
    p = [0.01, 0.04, 0.03, 0.005]
    assert snooping.adjust_pvalues(p, "bonferroni") == pytest.approx([0.04, 0.16, 0.12, 0.02], abs=1e-15)
    # Holm: sorted .005 .01 .03 .04 -> 4(.005)=.02, 3(.01)=.03, 2(.03)=.06, max(.06, 1(.04))=.06
    assert snooping.adjust_pvalues(p, "holm") == pytest.approx([0.03, 0.06, 0.06, 0.02], abs=1e-15)
    # BHY: c(4) = 25/12, K c = 25/3; .005*25/3 = .0416667, .01*25/3/2 = .0416667, .03*25/3/3 = .0833333,
    # .04*25/3/4 = .0833333; running min from the top
    c = 25 / 3
    assert snooping.adjust_pvalues(p, "bhy") == pytest.approx([0.005 * c, 0.01 * c, 0.01 * c, 0.005 * c], abs=1e-15)


def test_haircut_sharpe_by_hand():
    x = grid(77, t=120, k=3)
    x[:, 1] += 0.3
    sr = x.mean(axis=0) / x.std(axis=0, ddof=1)
    p = [0.5 * math.erfc(v * math.sqrt(120) / math.sqrt(2)) for v in sr]
    h = snooping.haircut_sharpe(x)
    assert h["best"] == 1 and h["sharpe"] == pytest.approx(sr[1], abs=1e-15)
    pb = min(3 * p[1], 1.0)
    assert h["bonferroni"]["p_adjusted"] == pytest.approx(pb, rel=1e-12)
    assert h["bonferroni"]["sharpe"] == pytest.approx(-stats.normal_inv_cdf(pb) / math.sqrt(120), rel=1e-12)
    assert h["holm"]["sharpe"] == h["bonferroni"]["sharpe"]  # the best version's Holm p is the Bonferroni one
    assert 0 < h["bonferroni"]["haircut"] < 1


def test_one_version_has_no_haircut():
    h = snooping.haircut_sharpe(grid(78, t=200, k=1, planted=0, mean=0.2))
    for m in snooping.METHODS:
        assert h[m]["sharpe"] == pytest.approx(h["sharpe"], rel=1e-8)
        assert abs(h[m]["haircut"]) < 1e-8


@pytest.mark.parametrize("seed", [609, 621])
def test_romano_wolf_holds_its_order_where_a_later_raw_p_is_smaller(seed):
    """Two near-equal edges: a less significant version's raw p can come out below a more significant one's. The
    adjusted p-values never fall along the order, and match the 2005 stepwise rejections at every level."""
    x = grid(seed, t=60, k=5)
    x[:, 0] += 0.25
    x[:, 1] += 0.25
    kw = {"draws": 150, "block": 3.0, "seed": seed}
    rw = snooping.romano_wolf(x, **kw)
    by_t = [rw["p_adjusted"][j] for j in np.argsort(-np.array(rw["t"]), kind="stable")]
    assert by_t == sorted(by_t)
    for alpha in np.arange(0.01, 0.51, 0.01):
        got = [j for j, p in enumerate(rw["p_adjusted"]) if p <= alpha]
        assert got == ref_romano_wolf_stands(x, alpha, **kw), alpha
