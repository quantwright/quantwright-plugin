# SPDX-License-Identifier: MIT
"""The mechanism-tied negative control. The signal's timing is shuffled, its holding pattern kept, and
the user's own pipeline runs unchanged. A real mechanism: the control shows no edge. A leaky pipeline "passes" (it
shows an edge on the real signal) and the control flags it, because the shuffled signal earns too."""
from __future__ import annotations

import numpy as np

from quantwright import snooping

T, HOLD = 1500, 5


def _entries(seed):
    return (np.random.default_rng(seed).random(T) < 0.05).astype(float)


def _held(signal):
    """Enter the period after a signal and hold HOLD periods (the rule's holding pattern)."""
    s = np.asarray(signal)
    return np.array([1.0 if s[max(0, t - HOLD):t].any() else 0.0 for t in range(T)])


def clean_pipeline(market):
    return lambda signal: _held(signal) * market


def leaky_pipeline(market):
    """The same rule, but its exit peeks at the period's own return: it is out of every down period."""
    return lambda signal: _held(signal) * np.where(market < 0, 0.0, 1.0) * market


def _market(seed, signal=None, boost=0.0, drift=0.0):
    a = np.random.default_rng(seed).normal(drift, 0.01, T)
    if signal is not None:  # the mechanism: the periods the real signal holds really do go up; no overall drift
        h = _held(signal)
        a += boost * h - boost * h.mean()
    return a


def test_a_real_mechanism_shows_an_edge_and_its_control_shows_none():
    sig = _entries(1)
    res = snooping.mechanism_control(sig, clean_pipeline(_market(2, sig, boost=0.004)), shuffles=200, seed=3)
    assert res["observed_t"] > 3
    assert abs(res["control_t_median"]) < snooping.CONTROL_Z and not res["edge_is_not_the_mechanism"]
    assert res["timing_p"] <= 0.01


def test_a_leaky_pipeline_passes_on_the_real_signal_and_the_control_flags_it():
    sig = _entries(4)  # a signal with no mechanism at all
    res = snooping.mechanism_control(sig, leaky_pipeline(_market(5)), shuffles=200, seed=6)
    assert res["observed_t"] > 3  # it would pass an ordinary test
    assert res["control_t_median"] >= snooping.CONTROL_Z and res["edge_is_not_the_mechanism"]
    assert res["timing_p"] > 0.05  # and the real timing is no better than the shuffled one
    assert "the timing may not be what earns it" in snooping.render_control(res)


def test_plain_exposure_in_a_drifting_market_is_flagged_too():
    sig = np.zeros(T)
    sig[::7] = 1.0  # in the market most of the time
    res = snooping.mechanism_control(sig, clean_pipeline(_market(7, drift=0.002)), shuffles=100, seed=8)
    assert res["observed_t"] > 2 and res["edge_is_not_the_mechanism"]


def test_the_same_pipeline_with_no_mechanism_and_no_leak_is_not_flagged():
    res = snooping.mechanism_control(_entries(9), clean_pipeline(_market(10)), shuffles=200, seed=11)
    assert not res["edge_is_not_the_mechanism"] and abs(res["observed_t"]) < 2.5
    assert "shows no clear edge" in snooping.render_control(res)


def _runs(s):
    s = list(s)
    out, i = [], 0
    while i < len(s):
        j = i
        while j < len(s) and s[j] == s[i]:
            j += 1
        out.append((s[i], j - i))
        i = j
    return out


def test_the_shuffle_keeps_every_trade_and_flat_spell_and_moves_them():
    s = np.zeros(80)
    s[3:6], s[10:12], s[30], s[50:58], s[60:62] = 1, -1, 1, 1, -1
    rng = np.random.default_rng(0)
    seen = set()
    for _ in range(20):
        out = snooping.shuffle_holding(s, rng)
        assert len(out) == len(s) and sorted(out) == sorted(s)
        trades = sorted((v, n) for v, n in _runs(out) if v != 0)
        assert trades == sorted((v, n) for v, n in _runs(s) if v != 0)  # no flat spell of length 0 here, so none merge
        seen.add(tuple(out))
    assert len(seen) > 15 and tuple(s) not in seen


def test_a_fixed_seed_gives_the_same_control():
    sig, m = _entries(12), _market(13)
    a = snooping.mechanism_control(sig, clean_pipeline(m), shuffles=50, seed=1)
    assert a == snooping.mechanism_control(sig, clean_pipeline(m), shuffles=50, seed=1)
