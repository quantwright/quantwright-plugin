# SPDX-License-Identifier: MIT
"""Kit errata: the file's shape, three cards with one erratum, the offline case, and `qwk rerun`."""
from __future__ import annotations

import datetime as dt
import io
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k4"))

import k4_fixtures as fx  # noqa: E402
from k2_fixtures import env_for, make_lab  # noqa: E402
from quantwright import __version__, cli, doctor, errata, records  # noqa: E402
from quantwright.lab import hooks  # noqa: E402
from quantwright.util import Refused  # noqa: E402

NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
FIXTURE = [{"id": "QW-2026-001", "affected_versions": [__version__], "affected_functions": ["card.build"],
            "fixed_version": "0.1.2", "summary": "Fixture: a card figure was off"}]
WORDS = ("Erratum QW-2026-001 affects 3 of your cards: Fixture: a card figure was off. "
         "Re-run them with `qwk rerun`.")


@pytest.fixture
def lab(tmp_path):
    lab = make_lab(tmp_path / "lab")
    for label in ("a", "b", "c"):
        records.record(label, "s", lab=lab)
    return lab


def _src(entries):
    return lambda: entries


def _boom():
    raise OSError("no network")


def test_the_shipped_file_is_dated_and_empty_with_the_schema(tmp_path):
    assert errata.PATH == ROOT / "quantwright" / "errata.json" and not (ROOT / "errata.json").exists()
    assert errata.load_doc() == (json.loads(errata.PATH.read_text())["as_of"], [])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", errata.load_doc()[0])
    bad = tmp_path / "bad.json"  # the schema check itself must reject a bad entry or a missing date
    for body in ({"as_of": "2026-12-02", "errata": [{"id": "x"}]}, {"errata": []}, {"as_of": "2026-12-02"}):
        bad.write_text(json.dumps(body))
        with pytest.raises(ValueError):
            errata.load(bad)
    bad.write_text(json.dumps({"as_of": "2026-12-02", "errata": FIXTURE}))
    assert errata.load(bad) == FIXTURE


def test_at_1b_60_doctor_and_h8_say_it_in_the_exact_words(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(errata, "load", _src(FIXTURE))
    items = doctor.checklist(tmp_path, lab, {}, None, claude_version=lambda: None, errata_source=_src(FIXTURE))
    label, ok, nxt = items[-1]
    assert label == WORDS.split(". Re-run")[0] and not ok and "qwk rerun" in nxt
    out = hooks.run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env_for(tmp_path), NOW)[1]
    assert WORDS in out
    assert errata.lines(lab, _src(FIXTURE)) == [WORDS]


def test_an_erratum_for_another_version_affects_no_card(lab):
    other = [dict(FIXTURE[0], affected_versions=["0.0.9"])]
    assert errata.lines(lab, _src(other)) == []


def test_at_1b_61_offline_says_so_and_nothing_fails(lab, tmp_path):
    items = doctor.checklist(tmp_path, lab, {}, None, claude_version=lambda: None, errata_source=_boom)
    assert items[-1] == ("Couldn't check errata (offline)", True, "")
    assert errata.lines(lab, _boom) == ["Couldn't check errata (offline)"]
    errata.PATH.rename(errata.PATH.with_suffix(".off"))  # an unreadable file is the one case that says "couldn't check"
    try:
        out = hooks.run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env_for(tmp_path), NOW)
        assert out[0] == 0 and "Couldn't check errata (offline)" in out[1]
    finally:
        errata.PATH.with_suffix(".off").rename(errata.PATH)


def _cli(args, tmp_path):
    out = io.StringIO()
    code = cli.main(args, cli.Deps(home=tmp_path / "home", out=out, err=out))
    return code, out.getvalue()


def test_rerun_rebuilds_the_card_from_its_record_and_refuses_when_it_cannot(tmp_path):
    lab = make_lab(tmp_path / "lab")
    t = fx.trades_csv(tmp_path / "trades.csv", fx.sim_trades())
    rid = records.record("v1", "s", trades=str(t), capital=50000, lab=lab)
    code, text = _cli(["rerun", rid, "--lab", str(lab)], tmp_path)
    assert code == 0 and json.loads(text)["run_id"] == rid
    assert json.loads(text)["kit_version"] == __version__
    code, text = _cli(["rerun", "run-nope", "--lab", str(lab)], tmp_path)
    assert code == 2 and "No run run-nope" in text
    bare = records.record("v2", "s", lab=lab)  # no trade list was recorded
    assert _cli(["rerun", bare, "--lab", str(lab)], tmp_path)[0] == 2
    t.write_text(t.read_text() + "\n")  # KA 3: the lab keeps its own copy, so the run still has its card
    assert _cli(["rerun", rid, "--lab", str(lab)], tmp_path)[0] == 0
    kept = Path(records.find(rid, lab)["result"]["trades"]["path"])
    kept.write_text(kept.read_text() + "\n")
    code, text = _cli(["rerun", rid, "--lab", str(lab)], tmp_path)
    assert code == 2 and "changed since it was recorded" in text
