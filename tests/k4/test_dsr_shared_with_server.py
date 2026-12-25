# SPDX-License-Identifier: MIT
"""The DSR vectors the server's tests read are the kit's own, byte for byte.

tests/k4/dsr_shared_with_server.json lists the files and their sha256. The server copies them (tests/fixtures/dsr/copy.mjs) and its
tests/dsrVectors.test.ts checks its copy against this list and `lib/deflatedSharpe.ts` against the values at 1e-9. Here the
kit's side: every listed file is shipped, unchanged since listed, and the kit's own stats recompute it to the same 1e-9.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from quantwright import vectors

VECTORS = Path(__file__).resolve().parents[2] / "vectors"
SHARED = json.loads((Path(__file__).parent / "dsr_shared_with_server.json").read_text())["files"]


def test_the_shared_set_is_the_dsr_set_and_unchanged():
    assert sorted(SHARED) == ["dsr-n1.json", "dsr-n10.json", "dsr-n100.json", "expected-max.json", "mintrl.json", "normal-cdf.json"]
    for name, digest in SHARED.items():
        assert hashlib.sha256((VECTORS / name).read_bytes()).hexdigest() == digest, f"{name} changed: update tests/k4/dsr_shared_with_server.json and copy it to the server"


def test_the_kit_recomputes_each_shared_vector_within_its_tolerance():
    for name in SHARED:
        v = json.loads((VECTORS / name).read_text())
        got = vectors.compute(v["statistic"], v["input"])
        for key, want in v["expected"].items():
            have = got[key]
            pairs = zip(have, want) if isinstance(want, list) else [(have, want)]
            assert all(abs(a - b) <= v["tolerance"] for a, b in pairs), f"{name}.{key}"
