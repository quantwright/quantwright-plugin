# SPDX-License-Identifier: MIT
"""release/check_wheel.py: futures/ ships in the wheel (setup.py, MANIFEST.in; `qwk session-align` reads
futures/cme_session.py), so a wheel without it is refused. No build here: the check runs on a wheel's file list."""
from __future__ import annotations

import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from release import check_wheel

ROOT = Path(__file__).resolve().parents[2]


def _wheel_names(required: list[str]) -> list[str]:
    return [f"quantwright/_kit/{r}" if r.split("/")[0] in check_wheel.KIT_FOLDERS or r in check_wheel.KIT_FILES else r
            for r in required]


def test_a_wheel_without_futures_is_refused():
    required = check_wheel.runtime_files(ROOT)
    names = _wheel_names(required)
    assert check_wheel.missing_from_wheel(names, required) == []
    without = [n for n in names if not n.startswith("quantwright/_kit/futures/")]
    missing = check_wheel.missing_from_wheel(without, required)
    assert "quantwright/_kit/futures/cme_session.py" in missing and "quantwright/_kit/futures/cme-session.pine" in missing


def test_an_sdist_without_futures_is_refused_and_futures_tests_are_not_required():
    required = check_wheel.runtime_files(ROOT)
    assert not any(r.startswith("futures/tests/") for r in required)
    sdist = [f"quantwright-0/{r}" for r in required if not r.startswith("futures/")]
    assert check_wheel.missing_from_sdist(sdist, required) == ["futures/cme-session.pine", "futures/cme_session.py"]


RULES = check_wheel.leave_out(ROOT)


@pytest.mark.parametrize("where, extra", [("", ""), ("wheel", "quantwright/flexpull.py"), ("sdist", "quantwright/flexpull.py"),
                                          ("sdist", "tests/kb/test_kb_fills_pull.py")])
def test_a_release_built_with_a_file_that_must_not_be_public_is_refused(where, extra, tmp_path, capsys):
    """release.yml runs this check in the job that builds, before anything is uploaded: a tag in the private repository stops here."""
    names = [r for r in check_wheel.runtime_files(ROOT) if not check_wheel.left_out(r, RULES)]
    with zipfile.ZipFile(tmp_path / "quantwright-1-py3-none-any.whl", "w") as z:
        for n in _wheel_names(names) + [extra] * (where == "wheel"):
            z.writestr(n, "x")
    with tarfile.open(tmp_path / "quantwright-1.tar.gz", "w:gz") as t:
        for n in names + [extra] * (where == "sdist"):
            t.addfile(tarfile.TarInfo(f"quantwright-1/{n}"), io.BytesIO())
    code, said = check_wheel.main([str(tmp_path)]), capsys.readouterr().out
    assert (code, extra in said) == ((1, True) if where else (0, True)), said
    assert ("must not be public (release/leave-out.json)" in said) == bool(where)
