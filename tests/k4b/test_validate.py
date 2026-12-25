# SPDX-License-Identifier: MIT
"""Local walk-forward, purged CV and the shake-up. Seeded synthetic returns only.
The e-value path is the court's: tests/k4b/test_court.py."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest

from quantwright import card, cli, records, validate


def _sr(x):
    x = np.asarray(x)
    return x.mean() / x.std(ddof=1) * np.sqrt(252)


def _mat(seed=3, t=250):
    rng = np.random.default_rng(seed)
    m = rng.normal(0.0002, 0.01, (t, 3))
    m[: t // 2, 0] += 0.004   # version 0 shines early, then fades
    m[t // 2:, 2] += 0.003    # version 2 shines late
    return m


def test_walk_forward_equals_a_hand_reference():
    m, labs = _mat(), ["a", "b", "c"]
    got = validate.walk_forward(m, labs, windows=4)
    edges = np.linspace(0, 250, 6).astype(int)
    for i in range(1, 5):
        j = int(np.argmax([_sr(m[: edges[i], k]) for k in range(3)]))
        assert got["chosen"][i - 1] == labs[j]
        assert got["in_sample"][i - 1] == pytest.approx(_sr(m[: edges[i], j]), abs=1e-9)
        assert got["out_of_sample"][i - 1] == pytest.approx(_sr(m[edges[i]:edges[i + 1], j]), abs=1e-9)
    assert set(got) >= {"x_unit", "y_unit", "labels", "in_sample", "out_of_sample"}


def test_purged_rows_drop_the_purge_and_the_embargo():
    test, train = validate.split_rows(200, 5, 1, purge_days=5, embargo_days=3)
    assert list(test) == list(range(40, 80))
    assert set(range(35, 40)).isdisjoint(train) and set(range(80, 83)).isdisjoint(train)
    assert {34, 83} <= set(train) and len(train) == 200 - 40 - 5 - 3


def test_a_planted_cv_without_purge_is_caught(monkeypatch):
    """Must-fail: a splitter that keeps the purge days trains on rows next to the test fold."""
    real = validate.split_rows
    monkeypatch.setattr(validate, "split_rows", lambda t, k, f, purge_days, embargo_days: real(t, k, f, 0, 0))
    test, train = validate.split_rows(200, 5, 1, purge_days=5, embargo_days=3)
    assert not set(range(35, 40)).isdisjoint(train)


def test_purged_cv_reports_each_fold():
    r = validate.purged_cv(_mat(), ["a", "b", "c"], folds=5, purge_days=5, embargo_days=5)
    assert r["folds"] == [f"f{i}" for i in range(1, 6)] and len(r["test_sharpe"]) == 5


def test_shakeup_ranks_equal_the_reference():
    m = _mat()
    r = validate.shakeup(m, ["a", "b", "c"])
    cut = int(250 * 0.7)
    vis = np.argsort(-np.array([_sr(m[:cut, k]) for k in range(3)]))
    hid = np.argsort(-np.array([_sr(m[cut:, k]) for k in range(3)]))
    for it in r["items"]:
        j = "abc".index(it["label"])
        assert it["visible_rank"] == list(vis).index(j) + 1 and it["hidden_rank"] == list(hid).index(j) + 1


def test_a_planted_peeking_stake_is_caught(monkeypatch):
    """Must-fail: a stake that looks at the trade it bets on is not an e-process: under the null it explodes."""
    def peeking(per_trade):
        e, path = 1.0, []
        for x in per_trade:
            e *= 1 + 0.5 * (1 if x > 0 else -1) * (1 if x > 0 else -1)
            path.append(e)
        return {"e": path}
    rng = np.random.default_rng(9)
    ends = [peeking(list(rng.choice([-1.0, 1.0], 50)))["e"][-1] for _ in range(200)]
    assert np.mean(ends) > 1.1


def test_card_and_cli_carry_the_series(tmp_path):
    rng = np.random.default_rng(4)
    for k in range(3):
        p = tmp_path / f"t{k}.csv"
        lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"]
        for d in np.busday_offset("2023-01-02", np.arange(220), roll="forward"):
            px = 100 + rng.normal(0.05 * (k == 0), 1)
            lines.append(f"{d}T15:00:00,{d}T16:00:00,long,1,100,{px:.4f},SIMSTOCK")
        p.write_text("\n".join(lines) + "\n")
        records.record(f"v{k}", "s", trades=p, capital=10000, mode=3, lab=tmp_path)
    c = card.from_record("latest", lab=tmp_path)
    assert {"walk_forward", "shakeup"} <= set(c["series"])
    # These two series are not on the card.
    assert not {"evalue_path", "spc"} & set(c["series"])
    out = io.StringIO()
    code = cli.main(["validate", "--study", "s", "--method", "purged-cv", "--lab", str(tmp_path)],
                    cli.Deps(out=out, err=io.StringIO()))
    assert code == 0 and len(json.loads(out.getvalue())["folds"]) == 5
