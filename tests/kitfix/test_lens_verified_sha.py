# SPDX-License-Identifier: MIT
"""The lens_verified gate counts only while its evidence names the bytes the kit ships. The
evidence must parse as JSON, and its file_sha256 must equal the SHA-256 of the file its "file" field names (the s01
expected output when it names none). Evidence for an older s01 doesn't pass. It must also say that the
file compiled, on which kit and when (tests/krel/test_krel_gates.py has the red cases)."""
from __future__ import annotations

import hashlib
import json

import pytest

from release.check_gates import LENS_FILE, ROOT, lens_problem

OLD_S01 = "ab51466c1f850e75c7a63ced79a7db5ad82cd8c47b3916c61e5d5e554b1b9294"  # an older s01, at 100% of equity


def sha(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


class Kit:  # the shipped files, in a repository that doesn't hold the commit the evidence names
    root = ROOT

    @staticmethod
    def has(commit):
        return False


def refused(**fields) -> bool:
    ev = {"gate": "lens_verified", "decision": "D9", "file": LENS_FILE, "result": "compiled", "errors": 0, "table_drawn": True,
          "kit_sha": "90cfc49", "checked_on": "2026-12-19", **fields}
    return lens_problem(json.dumps({k: v for k, v in ev.items() if v is not None}), Kit()) is not None


def test_todays_evidence_fails_against_the_new_s01():
    assert sha(LENS_FILE) != OLD_S01
    assert refused(file_sha256=OLD_S01)


def test_a_matching_sha_passes():
    assert not refused(file_sha256=sha(LENS_FILE))


@pytest.mark.parametrize("text", ["x", "{", "[]", "null", "{}", '{"file_sha256": 1}'])
def test_malformed_evidence_fails(text):
    assert lens_problem(text, Kit())


def test_the_file_field_names_the_file_checked():
    s02 = "lens/fixtures/expected/s02_rsi_never.out.pine"
    assert not refused(file=s02, file_sha256=sha(s02))
    assert refused(file=s02, file_sha256=sha(LENS_FILE))
    assert refused(file="lens/fixtures/expected/nowhere.pine", file_sha256=sha(LENS_FILE))


def test_without_a_file_field_the_s01_output_is_checked():
    assert not refused(file=None, file_sha256=sha(LENS_FILE))
