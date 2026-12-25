# SPDX-License-Identifier: MIT
"""The known cases. All-null grids give p-values near uniform over a few hundred seeds; one
planted strong version among nulls is found; the Model Confidence Set keeps the planted best; clearly poor versions
inflate White's p-value but not Hansen's consistent one.

Small samples: at T = 60 with a mean block of 5 the studentized tests reject a little too often (about 15-18% at a
10% level over these seeds; the block bootstrap's variance is biased low when T / block is small). At T = 100, block 2,
they sit at their level, which is what the uniformity test below uses."""
from __future__ import annotations

import numpy as np
import pytest

from quantwright import snooping

SEEDS = range(300)


def _null_ps():
    rc, spa, fwer = [], [], 0
    for s in SEEDS:
        x = np.random.default_rng(10_000 + s).normal(0.0, 1.0, (100, 5))
        kw = {"draws": 199, "block": 2.0, "seed": s}
        rc.append(snooping.reality_check(x, **kw)["p_value"])
        spa.append(snooping.spa(x, **kw)["p_value"])
        fwer += bool(snooping.romano_wolf(x, alpha=0.10, **kw)["stands"])
    return np.array(rc), np.array(spa), fwer / len(SEEDS)


def _ks_uniform(p):
    p = np.sort(p)
    n = len(p)
    return max((np.arange(1, n + 1) / n - p).max(), (p - np.arange(n) / n).max())


def test_all_null_grids_give_p_values_near_uniform_and_hold_the_familywise_rate():
    rc, spa, fwer = _null_ps()
    for p in (rc, spa):  # SPA's consistent p sits a little below White's by design
        assert _ks_uniform(p) < 0.08, _ks_uniform(p)
        assert 0.44 < p.mean() < 0.56
        assert 0.05 < (p <= 0.10).mean() < 0.15
    assert fwer < 0.15  # Romano-Wolf at 10% familywise


def _planted(seed=5, t=250, k=10, j=6, mean=0.35):
    x = np.random.default_rng(seed).normal(0.0, 1.0, (t, k))
    x[:, j] += mean
    return x, j


def test_one_planted_strong_version_among_nulls_is_found():
    x, j = _planted()
    kw = {"draws": 500, "block": 10.0, "seed": 11}
    assert snooping.reality_check(x, **kw)["p_value"] <= 0.01
    s = snooping.spa(x, **kw)
    assert s["p_value"] <= 0.01 and s["best"] == j
    assert snooping.romano_wolf(x, **kw)["stands"] == [j]


def test_the_model_confidence_set_keeps_the_planted_best():
    x, j = _planted()
    mcs = snooping.model_confidence_set(-x, draws=500, block=10.0, seed=11)
    assert j in mcs["kept"] and mcs["p_mcs"][j] == 1.0
    assert len(mcs["kept"]) < 10 and mcs["eliminated_in_order"][-1] != j


def test_clearly_poor_versions_inflate_white_but_not_the_consistent_spa():
    rng = np.random.default_rng(21)
    x = rng.normal(0.0, 1.0, (200, 5))
    x[:, 0] += 0.10
    poor = rng.normal(-1.0, 1.0, (200, 20))
    kw = {"draws": 1000, "block": 5.0, "seed": 3}
    rc_small, rc_big = (snooping.reality_check(m, **kw)["p_value"] for m in (x, np.hstack([x, poor])))
    sp_small, sp_big = (snooping.spa(m, **kw) for m in (x, np.hstack([x, poor])))
    assert rc_small < 0.05 < rc_big and rc_big > rc_small + 0.05
    assert abs(sp_big["p_value"] - sp_small["p_value"]) <= 0.01 and sp_big["p_value"] < 0.05
    assert sp_big["p_upper"] > sp_big["p_value"] + 0.05  # the upper p is the Reality Check's centring
    assert sp_big["p_lower"] <= sp_big["p_value"] <= sp_big["p_upper"]


def test_a_fixed_seed_gives_the_same_answer_and_another_seed_a_different_draw():
    x, _ = _planted(mean=0.1)
    a = snooping.grid_report(x, draws=300, seed=4)
    assert a == snooping.grid_report(x, draws=300, seed=4)
    assert a["romano_wolf"]["p_adjusted"] != snooping.grid_report(x, draws=300, seed=5)["romano_wolf"]["p_adjusted"]


@pytest.mark.parametrize("bad,why", [
    (np.zeros((10, 3)), "at least 20"),
    (np.full((50, 3), np.nan), "missing or infinite"),
    (np.hstack([np.random.default_rng(1).normal(size=(50, 2)), np.ones((50, 1))]), "no spread"),
])
def test_unusable_grids_are_refused(bad, why):
    with pytest.raises(ValueError, match=why):
        snooping.reality_check(bad)


def test_the_mcs_needs_two_versions():
    with pytest.raises(ValueError, match="at least 2"):
        snooping.model_confidence_set(np.random.default_rng(1).normal(size=(50, 1)))
