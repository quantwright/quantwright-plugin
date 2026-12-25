# SPDX-License-Identifier: MIT
"""A 50-seed close[t+1] refusal test of `qwk floor look-ahead`. On each of 50 Sim markets the planted
one-bar look-ahead (the rule reads close[t+1] at t) is caught, the clean rule is not flagged, and the floor printed is
1 bar. The red team stays in the app's harness."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli, floor, sim

SEEDS = range(20261201, 20261251)


def _bars(p: Path, seed: int) -> tuple[Path, np.ndarray]:
    m = sim.market(seed, 600)
    rows = ["session_date,open,high,low,close,volume"]
    rows += [f"{d},{float(o)!r},{float(h)!r},{float(lo)!r},{float(c)!r},{float(v)!r}" for d, o, h, lo, c, v in
             zip(m["session_date"], m["open"], m["high"], m["low"], m["close"], m["volume"])]
    p.write_text("\n".join(rows) + "\n")
    return p, m["close"]


def _floor(bars: Path, home: Path):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["floor", "look-ahead", str(bars), "--seed-id", "p31", "-k", "3"], cli.Deps(home=home, out=out, err=err))
    return code, out.getvalue() + err.getvalue()


def test_the_close_t_plus_1_leak_is_refused_on_50_seeds_and_the_clean_rule_passes(tmp_path):
    caught = 0
    for seed in SEEDS:
        bars, close = _bars(tmp_path / f"b{seed}.csv", seed)
        assert sim.truncation_check(sim.leaky_rule, close), seed  # the close[t+1] rule is refused
        assert not sim.truncation_check(sim.clean_rule, close), seed  # the same rule without it is not
        code, text = _floor(bars, tmp_path / "home")
        assert code == 0 and text.startswith("smallest effect it could have caught: 1 bar(s) (caught in 100% of runs"), \
            (seed, text)
        caught += 1
    assert caught == 50


def test_must_fail_a_check_that_never_looks_ahead_is_blind_on_every_seed(tmp_path, monkeypatch):
    """Planted defect: a look-ahead check that finds nothing. The floor must then say it is blind (exit 2)."""
    monkeypatch.setattr(sim, "truncation_check", lambda *a, **k: [])
    for seed in list(SEEDS)[:5]:
        bars, _ = _bars(tmp_path / f"b{seed}.csv", seed)
        code, text = _floor(bars, tmp_path / "home")
        assert code == 2 and text.startswith("not checked (blind)"), (seed, text)
