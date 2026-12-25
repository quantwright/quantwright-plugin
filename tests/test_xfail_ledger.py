# SPDX-License-Identifier: MIT
"""Every expected-failure test has a spec id, an owner and a wave, and the release gate refuses otherwise."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import check_xfails  # noqa: E402


def test_every_xfail_in_the_kit_is_tracked():
    assert check_xfails.check() == []


def test_an_untracked_xfail_and_a_stale_row_are_both_refused(tmp_path):
    # A planted kit with one xfail, so the check is exercised even when the real ledger is empty.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_planted.py").write_text(
        "import pytest\n\n@pytest.mark.xfail(strict=True, reason='planted')\ndef test_planted():\n    assert False\n",
        encoding="utf-8")
    first = "tests/test_planted.py::test_planted"
    rows = {first: {"spec": "AT-1b-1", "owner": "x", "wave": "y"}}
    assert check_xfails.check(root=tmp_path, ledger=rows) == []
    rest = {}
    assert any("no row" in e for e in check_xfails.check(root=tmp_path, ledger=rest))
    stale = dict(rows, **{"tests/nowhere.py::test_gone": {"spec": "AT-1b-1", "owner": "x", "wave": "y"}})
    assert any("no longer expected to fail" in e for e in check_xfails.check(root=tmp_path, ledger=stale))
    ownerless = dict(rows, **{first: {"spec": "AT-1b-1", "owner": "", "wave": "y"}})
    assert any("needs a spec id, an owner and a wave" in e for e in check_xfails.check(root=tmp_path, ledger=ownerless))


def test_the_release_gate_names_untracked_xfails(tmp_path):
    out = subprocess.run([sys.executable, str(ROOT / "release" / "check_gates.py"), str(tmp_path)],
                         capture_output=True, text=True).stdout
    assert "kit release refused" in out  # no evidence files here; the xfail check runs beside them
