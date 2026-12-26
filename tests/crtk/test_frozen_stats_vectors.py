# SPDX-License-Identifier: MIT
"""The kit's frozen statistics on the shared vector (vectors/court-frozen/frozen-stats.json).

The app's frozenFromRun gives the same numbers from the same trades, bars and seed (tests/frozenStatsParity.test.ts there, on a
byte-equal copy of this file). Equal to 1e-9 relative: the two sides run the same operations on the same doubles; the stated
tolerance only allows for the order of a sum."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
from pathlib import Path

import pytest

from quantwright import courtfreeze

ROOT = Path(__file__).resolve().parents[2]
VEC = ROOT / "vectors" / "court-frozen" / "frozen-stats.json"
DATA = json.loads(VEC.read_text())


# The app's tests/frozenStatsParity.test.ts pins the same digest: the two copies are one file.
SHA256 = "2f39b055d15b1eae368a481910527aa48fc8bde612b26a6e07bfdc36522f71a2"


def test_the_vector_file_is_the_one_the_app_has():
    assert hashlib.sha256(VEC.read_bytes()).hexdigest() == SHA256


def _writer():
    spec = importlib.util.spec_from_file_location("frozen_generate", ROOT / "vectors" / "court-frozen" / "generate.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m.write_files


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["id"] for c in DATA["cases"]])
def test_the_kit_gives_the_shared_vectors_frozen_statistics(case, tmp_path):
    tp, bp = tmp_path / "trades.csv", tmp_path / "bars.csv"
    _writer()(case, tp, bp)
    got = courtfreeze.stats_from_files(tp, bp, case["freeze_id"], case["n_eff"], case["block_weeks"])
    want = case["expected"]
    assert got["unit_mode"] == want["unit_mode"]
    tol = DATA["tolerance"]["relative"]
    for k, v in want["stats"].items():
        assert math.isclose(got["stats"][k], v, rel_tol=tol, abs_tol=1e-12), (k, got["stats"][k], v)


def test_the_vector_is_a_real_freeze_not_a_refusal():
    for c in DATA["cases"]:
        s = c["expected"]["stats"]
        assert s["n_bt"] >= 30 and s["b_bt"] >= 5 and s["s2_bt"] > 1e-6
    assert [c["expected"]["unit_mode"] for c in DATA["cases"]] == ["R", "SU", "R", "SU"]
