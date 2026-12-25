# SPDX-License-Identifier: MIT
"""Conformance vectors (the qwk implementation's share)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from helpers import same_result
from quantwright import vectors

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "vectors"


def test_shipped_vectors_match_and_regenerate_identically(tmp_path):
    assert vectors.check_dir(SHIPPED) == []
    vectors.generate(tmp_path)
    for p in tmp_path.glob("*.json"):
        assert same_result(p.read_text(), (SHIPPED / p.name).read_text()), p.name


def test_a_vector_edited_by_1e_6_fails_naming_the_statistic(tmp_path):
    vectors.generate(tmp_path)
    p = tmp_path / "dsr-n10.json"
    v = json.loads(p.read_text())
    v["expected"]["dsr"] += 1e-6
    p.write_text(json.dumps(v))
    bad = vectors.check_dir(tmp_path)
    assert len(bad) == 1 and bad[0].startswith("dsr-n10.json: deflated_sharpe.dsr expected")


def test_schema_rejects_a_vector_without_a_seed(tmp_path):
    vectors.generate(tmp_path)
    p = tmp_path / "streak.json"
    v = json.loads(p.read_text())
    del v["seed"]
    p.write_text(json.dumps(v))
    assert any("missing seed" in b for b in vectors.check_dir(tmp_path))


def test_provenance_notice_and_wording():
    prov = json.loads((SHIPPED / "PROVENANCE.json").read_text())["vectors"]
    for p in SHIPPED.glob("*.json"):
        if p.name in ("schema.json", "PROVENANCE.json"):
            continue
        v = json.loads(p.read_text())
        assert set(v["generator"]) <= set(prov[v["id"]]), p.name
    assert (SHIPPED / "DATA-NOTICE.md").exists()
    readme = (SHIPPED / "README.md").read_text().lower()
    for w in ("official", "the standard", "independently verified"):
        assert w not in readme
    for p in SHIPPED.glob("*.json"):
        assert not re.search(r'"symbol"\s*:\s*"(?!SIM-)', p.read_text())


def test_a_break_even_trade_is_neither_a_win_nor_a_loss_and_breaks_a_losing_run():
    from quantwright import analysis
    v = json.loads((Path(__file__).resolve().parents[2] / "vectors" / "streak-zeros.json").read_text())
    r = v["input"]["returns"]
    assert r.count(0.0) == 100
    # Counting a zero as a loss would give 11; the shipped value breaks the run at every zero.
    assert analysis.max_losing_streak(r) == v["expected"]["losing_streak"] == 3
    assert analysis.max_losing_streak([-1, 0, -1, -1]) == 2
    assert analysis.longest_underwater([1, -1, 0, 0, 1, -1]) == 3  # zeros keep the total below its peak: three trades under, then the peak is regained and the run restarts
