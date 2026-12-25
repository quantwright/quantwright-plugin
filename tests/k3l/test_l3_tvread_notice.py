# SPDX-License-Identifier: MIT
"""The tv-csv notice says what `--prop` does. Prop replay runs only with --prop, only on non-futures
files, as "X of N simulated paths passed", never a forecast; ruin odds are not run. A futures file is refused with no
replay. The notice, the card and the behaviour must agree (the old notice said no replay is ever run)."""
from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k4b"))

from test_tvread import make_list  # noqa: E402
from quantwright import cli, tvread  # noqa: E402


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def flat(s: str) -> str:
    return " ".join(s.split())


NOTICE = flat(tvread.SAFE_WORDING)
PROP = ["--prop", "Sim Firm A", "--prop-drawdown", "150", "--prop-target", "100", "--risk-levels", "1"]


def test_the_notice_names_what_prop_does():
    assert "don't run prop-firm replays" not in NOTICE
    assert "--prop" in NOTICE and "non-futures" in NOTICE and "simulated paths passed" in NOTICE
    assert "never a forecast" in NOTICE and "Ruin odds are not run" in NOTICE


def test_a_non_futures_file_with_prop_gives_counts_out_of_n_and_the_same_notice(tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "qwk"))
    monkeypatch.chdir(tmp_path)
    path, _ = make_list(tmp_path, 60)
    code, out, err = run(["import", "tv-csv", str(path), "--account", "personal", *PROP])
    assert code == 0, err
    c = json.loads(out)
    row = c["prop_replay"]["rows"][0]
    assert re.search(r"\d+ of \d+ simulated paths passed", row["text"]) and row["of"] == c["prop_replay"]["n_paths"]
    assert flat(c["note"]) == NOTICE and "ruin odds" in c["not_computed"]


def test_a_futures_file_with_prop_is_refused_with_no_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "qwk"))
    monkeypatch.chdir(tmp_path)
    fut, _ = make_list(tmp_path, 60, name="MyStrat_CME_MINI_ES1!_2026-10-01.csv")
    code, out, err = run(["import", "tv-csv", str(fut), "--account", "personal", *PROP])
    assert code == 2 and out == "" and "simulated paths" not in err and "Nothing was computed" in err


def test_without_prop_no_replay_runs_and_the_notice_is_the_same(tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "qwk"))
    monkeypatch.chdir(tmp_path)
    path, _ = make_list(tmp_path, 60)
    c = json.loads(run(["import", "tv-csv", str(path), "--account", "personal"])[1])
    assert "prop_replay" not in c and flat(c["note"]) == NOTICE
