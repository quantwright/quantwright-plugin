# SPDX-License-Identifier: MIT
"""KA 4: hidden years on the user's own data. A run that reads them goes ahead, and card, band and log all say so."""
from __future__ import annotations

import json
import sys

import pytest

import ka_fixtures as ka
from quantwright import records
from quantwright.lab import band

RUNNER = """
import json, shutil, sys
shutil.copy(sys.argv[1], "trades.csv")
doc = {"net": 0.1, "trades": 1, "id": sys.argv[1]}
if len(sys.argv) > 2:
    doc.update(start=sys.argv[2], end=sys.argv[3])
json.dump(doc, open("results.json", "w"))
"""
SEAL = "2014-06-02"


@pytest.fixture
def study(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("QWK_HOME", str(home))
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    (home / "seals").mkdir(parents=True)
    (home / "seals" / "s.json").write_text(json.dumps({"schema": "qw-seal-1", "kind": "self", "study": "s", "symbol": "AAA",
                                                       "ds_id": "ds_1", "version": 1, "seal_date": SEAL}))
    (root / "bt.py").write_text(RUNNER)
    bars = ka.daily_bars()
    i = next(k for k, b in enumerate(bars) if b["session_date"] >= SEAL)
    ka.write(root / "early.csv", ka.swing_trades(bars, ((5, 60, "long"),)))
    ka.write(root / "late.csv", ka.swing_trades(bars, ((i - 20, 60, "long"),)))

    def run(name, *dates, study="s"):
        code, out = ka.cli_run(["run", "--study", study, "--trades", "trades.csv", "--", sys.executable, "bt.py", name, *dates], home)
        assert code == 0, out
        return out
    return root, run, home


def _looks(root):
    return [e for e in records.read(root) if e.get("kind") == "holdout_look"]


def _holdout(root, home, sid="s"):
    return ka.card(["latest", "--study", sid, "--capital", ka.CAP], home)["holdout"]


def test_a_run_before_the_date_is_no_look(study):
    root, run, home = study
    assert "hidden years" not in run("early.csv", "2013-01-02", "2014-05-30")
    assert _looks(root) == [] and _holdout(root, home) == f"self-sealed from {SEAL}, not looked at"
    assert f"hidden years: self-sealed from {SEAL}, not looked at (s)" in band.band(root)


def test_run_card_band_and_log_agree_on_every_look(study):
    root, run, home = study
    assert "this run read the hidden years (from 2014-06-02): look 1" in run("early.csv", "2013-01-02", "2014-06-02")
    assert "look 1" in run("early.csv", "2013-01-02", "2014-06-02") and len(_looks(root)) == 1  # the same run again
    assert _holdout(root, home).endswith("looked at once") and "looked at once (s)" in band.band(root)
    assert "look 2" in run("late.csv", "2013-01-02", "2014-12-31")
    assert "looked at 2 times (no longer a hold-out)" in _holdout(root, home) and "looked at 2 times" in band.band(root)
    assert records.logged_tries("s", root) == 2  # a look is not a try


def test_a_trade_list_gives_it_away_and_no_dates_are_said(study):
    root, run, home = study
    assert "look 1" in run("late.csv")  # no dates stated, but it exits after the date
    code, out = ka.cli_run(["run", "--study", "s", "--", sys.executable, "bt.py", "early.csv"], home)
    assert code == 0 and "didn't state its dates" in out and len(_looks(root)) == 1


def test_qwk_record_is_compared_too_and_other_studies_are_not(study):
    root, run, home = study
    code, out = ka.cli_run(["record", "--label", "v", "--study", "s", "--trades", "late.csv"], home)
    assert code == 0 and "This run read the hidden years" in out
    assert "hidden years" not in run("late.csv", study="other") and _holdout(root, home, "other") == "no hold-out set"


def test_the_labs_own_date_counts_for_every_study(study):
    root, run, home = study
    (root / ".quant" / "lab.toml").write_text('runner_results = "results.json"\nseal_date = "2014-09-01"\n')
    assert "look 1" in run("late.csv", "2013-01-02", "2014-12-31", study="other")
    assert _holdout(root, home, "other") == "self-sealed from 2014-09-01, looked at once"


def test_data_add_seal_names_the_lab(study, monkeypatch):
    """The band shows a seal set by `qwk data add` before the study has any run."""
    from quantwright import hiddenyears
    root, run, home = study
    rec = json.loads((home / "seals" / "s.json").read_text())
    assert hiddenyears.band_text(root) is None
    (home / "seals" / "s.json").write_text(json.dumps({**rec, "lab": str(root.resolve())}))
    assert "not looked at (s)" in band.band(root)


def test_the_lab_file_names_the_seal():
    from pathlib import Path
    kit = Path(__file__).resolve().parents[2]
    assert "qwk data add <file> --seal <date> --study" in (kit / "templates/lab/LAB.md").read_text(encoding="utf-8")
