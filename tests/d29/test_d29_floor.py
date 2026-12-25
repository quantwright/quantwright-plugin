# SPDX-License-Identifier: MIT
"""The floor on a passed check. Behaviour tests on the Sim market and a flat series."""
import io
import numpy as np
import pytest
from quantwright import cli, floor, sim


def test_at_1b_68_the_command_prints_the_line_and_exits(tmp_path):
    sim.build(11, tmp_path / "m", 1400)
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["floor", "look-ahead", str(tmp_path / "m" / "bars.parquet"), "--seed-id", "s9", "-k", "4"],
                    cli.Deps(out=out, err=err))
    assert code == 0 and "smallest effect it could have caught" in out.getvalue() and "seed s9" in out.getvalue()


def test_at_1b_68_a_pass_prints_the_smallest_effect_it_could_have_caught():
    close = sim.market(7, 900)["close"]
    r = floor.look_ahead_floor(close, floor.seed_from_id("s1"), k_runs=10)
    code, text = floor.render(r, "s1")
    assert code == 0 and text.startswith("smallest effect it could have caught: 1 bar(s)") and "K=10" in text


def test_at_1b_68_the_same_seed_id_gives_the_same_result():
    close = sim.market(7, 900)["close"]
    a = floor.look_ahead_floor(close, floor.seed_from_id("s1"), k_runs=10)
    assert a == floor.look_ahead_floor(close, floor.seed_from_id("s1"), k_runs=10)


def test_at_1b_68_a_check_that_misses_a_planted_edge_exits_2_with_the_blind_text():
    close = np.full(900, 100.0)  # a flat series: no planted look-ahead can show
    code, text = floor.render(floor.look_ahead_floor(close, 1, k_runs=5), "s1")
    assert code == 2 and text.startswith("not checked (blind): this data can't show a look-ahead problem of size 5")


def test_at_1b_68_edge_floor_ladder_and_blind():
    rng = np.random.default_rng(3)
    pnl = rng.standard_normal(400)
    found = lambda x: x.mean() / (x.std(ddof=1) / np.sqrt(len(x))) > 2.0
    r = floor.edge_floor(pnl, found, 5, k_runs=20)
    assert r["smallest"] in (0.1, 0.25, 0.5) and not r["blind"]
    assert floor.edge_floor(pnl, lambda x: False, 5, k_runs=20)["blind"]


def test_at_1b_68_must_fail_a_floor_that_always_reports_the_smallest_size(monkeypatch):
    """Planted defect: a floor that never runs the check. The blind series must then be caught and is not."""
    monkeypatch.setattr(sim, "truncation_check", lambda *a, **k: [1])
    assert not floor.look_ahead_floor(np.full(900, 100.0), 1, k_runs=3)["blind"]  # the defect: a flat series passes
    monkeypatch.undo()
    assert floor.look_ahead_floor(np.full(900, 100.0), 1, k_runs=3)["blind"]
