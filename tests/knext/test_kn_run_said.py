# SPDX-License-Identifier: MIT
"""What `qwk run` says when a run can't be logged is what happened: refused before the start, or run and not counted."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_kn1_run import PY, lab_with_runner, qwk  # noqa: E402
from quantwright import records  # noqa: E402
from quantwright.lab import graph  # noqa: E402

BROKEN = os.fsdecode(b"fast\xff") if os.name != "nt" else "fast\udcff"


@pytest.mark.parametrize("before", [["--code", "nope.py"], ["--label", BROKEN], ["--study", BROKEN], []])
def test_a_run_that_could_not_be_logged_does_not_start(before, tmp_path):
    lab = lab_with_runner(tmp_path)
    code, out, err = qwk(lab, "run", *before, "--", PY, "bt.py", *([] if before else [BROKEN]))
    assert code == 2 and out == "" and err.strip().endswith("Nothing was run or logged.")
    assert ("No code file at nope.py." in err) == ("nope.py" in before) and err.isascii()
    assert not (lab / "results.json").exists() and records.logged_tries("default", lab) == 0


def test_a_log_that_fails_after_the_run_says_it_isnt_counted(tmp_path, monkeypatch):
    lab = lab_with_runner(tmp_path)

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(graph, "append", full)
    code, _, err = qwk(lab, "run", "--", PY, "bt.py")
    assert code == 2 and (lab / "results.json").exists()
    assert "so it isn't counted." in err and "Nothing was run" not in err
