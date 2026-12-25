# SPDX-License-Identifier: MIT
"""Vectors for the cost ladder, the Monte Carlo percentiles, the prop replay and the Lens's same-bar row,
and the erase row and the noise intervals written by the app's own code. The existing pattern: they
regenerate byte-identical, a 1e-6 edit fails naming the statistic, and every generator parameter has provenance."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from quantwright import vectors

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "vectors"
PY_DIRS = ("card", "prop", "lens")


def test_the_new_vectors_match(tmp_path):
    assert vectors.check_dir(SHIPPED) == []
    for sub in vectors.SUBDIRS:
        assert sorted((SHIPPED / sub).glob("*.json")), sub  # each new folder holds vectors, and check_dir reads it


def test_they_regenerate_byte_identical(tmp_path):
    vectors.generate(tmp_path)
    for sub in PY_DIRS + ("app-shared",):
        mine = sorted(p.name for p in (tmp_path / sub).glob("*.json"))
        assert mine == sorted(p.name for p in (SHIPPED / sub).glob("*.json")), sub
        for name in mine:
            assert (tmp_path / sub / name).read_text() == (SHIPPED / sub / name).read_text(), f"{sub}/{name}"
    assert (tmp_path / "PROVENANCE.json").read_text() == (SHIPPED / "PROVENANCE.json").read_text()


def test_the_app_written_vectors_are_on_the_inputs_shipped_beside_them():
    inp = json.loads((SHIPPED / "app-shared" / "inputs.json").read_text())
    for c in inp["cases"]:
        for sub, stat in (("erase", "erase_row"), ("noise", "noise_intervals")):
            v = json.loads((SHIPPED / sub / f"{c['id']}.json").read_text())
            assert v["statistic"] == stat and v["input"]["returns"] == c["returns"] and v["seed"] == c["seed"]
            assert "the app's code at cc342a72" in v["generator"]["source"]


@pytest.mark.parametrize("rel, key, path", [
    ("card/cost-ladder.json", "cost_ladder.values", ("values", 1)),
    ("card/mc-band.json", "mc_band.p95", ("p95", 5)),
    ("prop/replay.json", "prop_replay.passed", ("passed", 1)),
    ("erase/planted-sharpe.json", "erase_row.breakEvenCostBp", ("breakEvenCostBp",)),
    ("noise/planted-sharpe.json", "noise_intervals.win_rate", ("win_rate", "lo")),
])
def test_a_vector_edited_by_1e_6_fails_naming_the_statistic(tmp_path, rel, key, path):
    shutil.copytree(SHIPPED, tmp_path / "v")
    p = tmp_path / "v" / rel
    v = json.loads(p.read_text())
    node = v["expected"]
    for k in path[:-1]:
        node = node[k]
    node[path[-1]] += 1e-6 * max(1.0, abs(node[path[-1]])) * 2
    p.write_text(json.dumps(v))
    bad = vectors.check_dir(tmp_path / "v")
    assert len(bad) == 1 and bad[0].startswith(f"{p.name}: {key.split('.')[0]}.{key.split('.')[1].split('.')[0]} expected")


def test_every_new_vector_has_its_provenance_and_a_sim_symbol_only():
    prov = json.loads((SHIPPED / "PROVENANCE.json").read_text())["vectors"]
    for sub in vectors.SUBDIRS:
        for p in (SHIPPED / sub).glob("*.json"):
            v = json.loads(p.read_text())
            assert set(v["generator"]) <= set(prov[v["id"]]), p.name
            assert '"symbol"' not in p.read_text()


# ---- the card's noise rows follow the app's regenerated shared vectors ----
# tests/k4l/app_noise_tags_rc2.json is the app's tests/fixtures/noiseTags/vectors.json,
# copied byte for byte. The kit's card tags win_rate, profit_factor and expectancy (the app's sharpe band is on the
# annualised scale; net return and drawdown are not tagged; the kit's card shows neither as a noise row).

def test_the_card_noise_rows_follow_the_app_vectors_at_rc2():
    from quantwright import cardrows
    doc = json.loads((Path(__file__).parent / "app_noise_tags_rc2.json").read_text())
    assert doc["method"]["minTrades"] == cardrows.NOISE_MIN_TRADES and doc["method"]["seed"] == cardrows.NOISE_SEED
    seen = 0
    for v in doc["vectors"]:
        rows = cardrows.noise_block(v["tradeReturns"])["metrics"]
        for e in v["expected"]:
            if e["metric"] not in cardrows.SECONDARY:
                continue
            row, seen = rows[e["metric"]], seen + 1
            assert row["text"] == e["text"], (v["name"], e["metric"])
            if e["interval90"]:
                assert abs(row["lo"] - e["interval90"]["lo"]) < 1e-9 and abs(row["hi"] - e["interval90"]["hi"]) < 1e-9
    assert seen >= 8
