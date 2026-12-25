# SPDX-License-Identifier: MIT
"""KA 7: a run that tried several settings itself says how many (`tries` in results.json) and counts that many."""
from __future__ import annotations

import json
import sys

import pytest

import ka_fixtures as ka
from quantwright import records
from quantwright.lab import band, graph, ideas

RUNNER = "import json, sys\njson.dump(json.loads(sys.argv[1]), open('results.json', 'w'))\n"


def _run(root, tmp_path, study="s", **results):
    code, out = ka.cli_run(["run", "--study", study, "--", sys.executable, "bt.py", json.dumps({"net": 0.1, **results})], tmp_path)
    assert code == 0, out
    return out


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = ka.lab(tmp_path)
    monkeypatch.chdir(r)
    (r / "bt.py").write_text(RUNNER)
    return r


def test_a_declared_500_counts_500_everywhere_and_once(root, tmp_path):
    out = _run(root, tmp_path, tries=500)
    assert "500 settings tried in this run" in out and "version 1 of study 's', 500 tries so far" in out
    assert records.logged_tries("s", root) == graph.tries(root) == ideas.study_tries(root, "s") == 500
    assert "500 logged" in band.band(root)
    again = _run(root, tmp_path, tries=500)
    assert "not a new try" in again and records.logged_tries("s", root) == 500
    _run(root, tmp_path, net=0.2)  # no key: one
    assert records.logged_tries("s", root) == 501 and records.logged_versions("s", root) == 2


@pytest.mark.parametrize("bad", ["many", 0, -4, 1.5, 10**9, True, [3]])
def test_a_number_that_cannot_be_read_counts_one_and_is_said(root, tmp_path, bad):
    out = _run(root, tmp_path, tries=bad)
    assert "tries not read" in out and "counts as 1" in out and "net +10.0%" in out
    assert records.logged_tries("s", root) == 1


def test_the_same_search_declared_both_ways_counts_once(root, tmp_path):
    _run(root, tmp_path, tries=40)
    code, out = ka.cli_run(["tries-declared", "40", "--study", "s"], tmp_path)
    assert code == 0 and "N used: 40" in out
    code, out = ka.cli_run(["tries-declared", "60", "--study", "s"], tmp_path)
    assert code == 0 and "N used: 60 (60 typed by you (40 logged" in out  # up, and it says which one is used
    code, out = ka.cli_run(["tries-declared", "5", "--study", "s"], tmp_path)
    assert code == 0 and "N used: 60" in out  # never down


def test_the_card_uses_it(root, tmp_path):
    bars = ka.daily_bars()
    t = ka.write(tmp_path / "t.csv", ka.swing_trades(bars))
    rid = records.record("sweep", "s", trades=t, capital=ka.CAP, lab=root, tries=500)
    c = ka.card([rid], tmp_path)
    one = ka.card(["--trades", t, "--capital", ka.CAP, "--tries-declared", "1", "--study", "other"], tmp_path)
    assert c["tries"]["n"] == 500 and c["metrics"]["dsr"] < one["metrics"]["dsr"]


def test_the_band_counts_runs_as_the_card_does(root, tmp_path):
    for net in (0.1, 0.2, 0.3):
        code, _ = ka.cli_run(["run", "--study", "s", "--label", "same label", "--", sys.executable, "bt.py", json.dumps({"net": net})], tmp_path)
        assert code == 0
    assert records.logged_tries("s", root) == 3 == graph.tries(root)


def test_our_own_checks_count_nothing_and_old_ones_keep_their_count(root):
    from quantwright import robustness
    rid = records.record("v1", "s", lab=root)
    ev = records.find(rid, root)
    assert robustness.log_variant(ev, "delayed_entry", root) and not robustness.log_variant(ev, "delayed_entry", root)
    assert records.logged_tries("s", root) == 1 == graph.tries(root)
    graph.append(root, "version", {"v": 1, "by": records.BY, "kind": "robust", "study": "s", "label": "v1 (old)", "run_key": "k|robust:x",
                                   "run_id": "run-old"})  # as the kit logged them before
    assert records.logged_tries("s", root) == 2 == graph.tries(root)
