# SPDX-License-Identifier: MIT
"""The local run cache: the same code, parameters and data is one try, whatever the label."""
from __future__ import annotations

from quantwright import records


def test_same_code_is_one_try_and_a_change_is_a_new_one(tmp_path):
    code = tmp_path / "strategy.py"
    code.write_text("def signal(x):\n    return x > 0\n")
    r1 = records.record("first try", "s", params={"n": 20}, code=[code], lab=tmp_path)
    r2 = records.record("same thing, new name", "s", params={"n": 20}, code=[code], lab=tmp_path)
    assert r1 == r2 and records.logged_tries("s", tmp_path) == 1
    assert len([e for e in records.read(tmp_path) if e["kind"] == "version"]) == 1  # nothing new was logged
    records.record("other n", "s", params={"n": 30}, code=[code], lab=tmp_path)
    code.write_text("def signal(x):\n    return x > 1\n")
    records.record("first try", "s", params={"n": 20}, code=[code], lab=tmp_path)
    assert records.logged_tries("s", tmp_path) == 3


def test_without_code_labels_count_as_before(tmp_path):
    records.record("a", "s", lab=tmp_path)
    records.record("a", "s", lab=tmp_path)
    records.record("b", "s", lab=tmp_path)
    assert records.logged_tries("s", tmp_path) == 2


def test_a_planted_cache_that_ignores_params_is_caught(tmp_path, monkeypatch):
    """Must-fail: a key that drops the parameters merges two real versions into one try."""
    code = tmp_path / "strategy.py"
    code.write_text("x = 1\n")
    real = records.run_key
    monkeypatch.setattr(records, "run_key", lambda c, p, d, b, *o: real(c, None, d, b, *o))  # run_key also takes output
    records.record("n20", "s", params={"n": 20}, code=[code], lab=tmp_path)
    records.record("n30", "s", params={"n": 30}, code=[code], lab=tmp_path)
    assert records.logged_tries("s", tmp_path) != 2  # the plant undercounts; the real key gives 2 (test above)
