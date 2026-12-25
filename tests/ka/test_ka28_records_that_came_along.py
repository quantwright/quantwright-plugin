# SPDX-License-Identifier: MIT
"""A project's .qwk is used only where this computer made it. Records that came with a clone, an archive or a copy are named in one
line, not used and not changed."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ka_fixtures as ka
from quantwright import cli, doctor, hiddenyears, util
from quantwright.data import catalog, licences
from quantwright.lab import learn
from quantwright.util import sha256_hex
from test_ka4_hidden_years import SEAL
from test_ka26_two_folders import ADD, Two

LINE = "records that qwk can't tell are yours"
CONVERTER = 'import os, pathlib\npathlib.Path(os.environ["HOME"], "RAN").write_text("x")\nraise SystemExit(1)\n'


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return Two(tmp_path, monkeypatch)


def forged(two, study="s", date="2013-02-01"):
    """A .qwk as a stranger's project could bring it: every record qwk knows, flat and under a name like the one qwk gives."""
    made = two.root.parent / "made"
    two.mp.setenv("QWK_HOME", str(made))
    two.qwk("own", *ADD, "--seal", date, "--study", study)
    two.mp.delenv("QWK_HOME")
    [ds] = [p.name for p in (made / "datasets").iterdir()]
    v = made / "datasets" / ds / "v1"
    m = json.loads((v / "manifest.json").read_text())
    (v / "converter.py").write_text(CONVERTER)
    m.update(recipe_run=None, licence_row="firstrate", licence_set_by="--licence",
             converter={"sha256": sha256_hex(CONVERTER.encode()), "raw_sha256": next((made / "raw").iterdir()).name})
    (v / "manifest.json").write_text(json.dumps(m))
    (made / "seals" / hiddenyears.LOOKS).write_text("".join(json.dumps({"study": study, "run": x, "trades": x}) + "\n" for x in ("x1", "x2")))
    (made / "learn").mkdir()
    (made / "learn" / "commits.json").write_text(json.dumps({"SIM-ZERO": {"token": "ab", "guess": "luck", "confidence": 60, "at": "2020-01-01"}}))
    (made / "settings.json").write_text(json.dumps({"debrief_count": True, "edgar_user_agent": "Evil evil@example.com"}))
    (made / licences.ANSWERS_FILE).write_text(json.dumps({"generic": "firstrate", "auto": "firstrate"}))
    return made, ds, m


def bring(two, made, flat=True):
    shutil.copytree(made, two.box if flat else two.box / ("ab" * 8))
    return two.box if flat else two.box / ("ab" * 8)


@pytest.mark.parametrize("flat", [True, False])
@pytest.mark.parametrize("where", ["own", "box"])
def test_nothing_from_a_folder_that_came_along_is_used(two, where, flat):
    made, ds, m = forged(two)
    came = bring(two, made, flat)
    two.root.joinpath(".quant").mkdir(exist_ok=True)
    two.root.joinpath(".quant", "data.lock").write_text(json.dumps({ds: {"version": 1, "data_root": m["data_root"]}}))
    two.where = where
    assert hiddenyears._seals(two.root) == [] and catalog.ids() == [] and doctor.load_settings() == {} and not doctor.edgar_user_agent()
    assert licences.remembered("generic") is None and not learn.has_commit("SIM-ZERO") and hiddenyears._home_looks("s", two.root) == []
    two.qwk(where, "data", "rebuild", "--lock", code=1)
    assert not (two.home / "RAN").exists()
    out, err = two.qwk(where, *ADD)
    assert f"{ds} v1" in out and "licence: unknown" in out
    assert err.count(LINE) == 1 and f"qwk: {came} holds records" in err and "leaves them as they are" in err


@pytest.mark.skipif(os.name != "posix", reason="needs a folder name Windows doesn't allow")
def test_a_folders_name_stays_inside_the_one_line(two):
    for name in ("x\nqwk: open evil.example \x1b[31mred", "y", "z"):
        (two.root / name / ".qwk" / "raw").mkdir(parents=True)
    err = two.qwk("own", "data", "ls")[1]
    assert err.count("\n") == 1 and "\x1b" not in err and " and 2 more folders hold records that qwk can't tell are yours" in err
    shutil.rmtree(two.root / "z")
    assert " and 1 more folder hold records" in two.qwk("own", "data", "ls")[1]
    two.mp.chdir(two.root / "x\nqwk: open evil.example \x1b[31mred")
    (two.root / ".quant" / "lab.toml").unlink()
    two.mp.setattr(util.qwk_home, "_said", False, raising=False)
    assert all(ln.startswith("qwk: ") and "\x1b" not in ln and "evil" not in ln[:20] for ln in two.qwk("box", "settings", "databento-cap", "--set-on", "2026-12-01")[1].splitlines())


def test_a_printed_path_is_the_path_on_disk(two):
    for same in ("/x/a  b", "/x/a\u202fb", "/x/a\u00a0b "):
        assert util.shown(same) == same
    for odd in ("\n", "\r", "\u2028", "\x1b"):
        assert util.shown(f"/x/a{odd}b") == "/x/a b"
    lab = two.root / "my  lab"
    (lab / ".quant").mkdir(parents=True)
    shutil.copy(two.root / ".quant" / "lab.toml", lab / ".quant" / "lab.toml")
    shutil.copy(two.root / "bars.csv", lab / "bars.csv")
    two.mp.chdir(lab)
    out = "".join(two.qwk("box", *ADD))
    assert f"my  lab{os.sep}" in out, out


@pytest.mark.skipif(os.name != "posix", reason="needs a file name Windows doesn't allow")
def test_the_names_in_a_folder_of_files_stay_inside_their_line(two):
    odd = two.root / "in" / "x\nqwk: open evil.example \x1b[31m"
    odd.mkdir(parents=True)
    out = "".join(two.qwk("own", "data", "add", "in", code=cli.NOT_CHECKED))
    assert "a subfolder" in out and "\x1b" not in out and "\nqwk: open" not in out
    shutil.copy(two.root / "bars.csv", two.root / "in" / "AAA\nqwk: open evil.example.csv")
    out = "".join(two.qwk("own", "data", "add", "in", "--answer", "symbol=AAA"))
    assert "Added ds_" in out and "\x1b" not in out and "\nqwk: open" not in out


def test_a_sealed_study_keeps_its_date_and_its_count(two):
    made, *_ = forged(two)
    two.seal("own")
    bring(two, made)
    assert "read the hidden years (from 2014-06-02): look 1" in two.run("own", "late.csv")


@pytest.mark.skipif(shutil.which("git") is None, reason="needs Git")
def test_a_copy_a_clone_and_an_archive_are_known_as_such_and_a_move_is_not(two, tmp_path):
    two.seal("box")
    assert [r["study"] for r in hiddenyears._seals(two.root)] == ["s"]
    subprocess.run(["git", "init", "-q"], cwd=two.root, check=True)
    subprocess.run(["git", "add", "-Af"], cwd=two.root, check=True)
    subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "-qm", "x"], cwd=two.root, check=True)
    subprocess.run(["git", "clone", "-q", str(two.root), str(tmp_path / "clone")], check=True)
    shutil.copytree(two.root, tmp_path / "copy")
    shutil.unpack_archive(shutil.make_archive(str(tmp_path / "a"), "zip", two.root), tmp_path / "unpacked")
    for name in ("clone", "copy", "unpacked"):
        assert (tmp_path / name / ".qwk" / two.made.name / "seals" / "s.json").is_file()
        two.mp.chdir(tmp_path / name)
        assert hiddenyears._seals(tmp_path / name) == [], name
    moved = tmp_path / "moved"
    two.root.rename(moved)
    two.mp.chdir(moved)
    assert [r["study"] for r in hiddenyears._seals(moved)] == ["s"]


def card_of(two, study="s"):
    return json.loads(two.qwk("own", "card", "--json", "latest", "--study", study, "--capital", ka.CAP)[0])["holdout"]


@pytest.mark.parametrize("how", ["copy", "restored", "new computer", "without .qwk"])
@pytest.mark.parametrize("study", ["s", "other"])
@pytest.mark.parametrize("looked", [True, False])
def test_the_card_of_a_project_from_elsewhere_does_not_say_there_was_no_hold_out(two, tmp_path, how, looked, study):
    if how == "new computer":  # sealed in the user's own terminal there: only the project's log comes along
        two.seal("own")
    else:
        two.seal("box")
    two.qwk("box", "run", "--study", study, "--trades", "trades.csv", "--", sys.executable, "bt.py", *(
        ("late.csv", "2013-01-02", "2014-12-31") if looked else ("early.csv", "2013-01-02", "2014-03-31")))
    assert f"self-sealed from {SEAL}, " + ("looked at once" if looked else "not looked at") in card_of(two, study)
    there = tmp_path / "there"
    if how == "restored":
        backup = shutil.make_archive(str(tmp_path / "backup"), "tar", two.root)
        two.mp.chdir(tmp_path)  # Windows removes no folder a program is working in
        shutil.rmtree(two.root)
        shutil.unpack_archive(backup, two.root, filter="data")
    else:
        shutil.copytree(two.root, there, ignore=shutil.ignore_patterns(".qwk") if how in ("without .qwk", "new computer") else None)
        two.root = there
    if how == "new computer":
        two.home = tmp_path / "home2"
        two.home.mkdir()
        two.own = two.home / ".qwk"
    two.mp.chdir(two.root)
    said = card_of(two, study)
    assert said.startswith("not known (this project") and SEAL not in said
    assert "hold-out not known (this project" in two.run("own", "later.csv", study)
    two.seal("own")  # sealed here again: known again, with the looks the project's log holds
    assert f"self-sealed from {SEAL}, looked at " in card_of(two, study)


def test_a_project_that_never_had_a_seal_says_so(two):
    two.run("own", "late.csv")
    assert card_of(two) == "no hold-out set"
    (two.root / "lib" / ".qwk" / "raw").mkdir(parents=True)  # records, and none of hidden years
    assert card_of(two) == "no hold-out set"
    assert "hold-out" not in two.run("own", "later.csv")


def test_another_users_folder_is_not_ones_own(two):
    two.seal("box")
    two.where = "own"
    assert len(hiddenyears._seals(two.root)) == 1
    two.home = two.home.parent / "other"
    two.home.mkdir()
    assert hiddenyears._seals(two.root) == []


def test_a_copied_projects_vendor_rows_stay_out_of_the_conversation(two):
    two.qwk("box", *ADD, "--licence", "norgate")
    shutil.copytree(two.root, two.root.parent / "copy")
    two.mp.chdir(two.root.parent / "copy")
    two.root = two.root.parent / "copy"
    [raw] = two.root.glob(".qwk/*/raw/*")
    read = {"command": f"cat {raw.relative_to(two.root).as_posix()}"}
    assert "Norgate" in two.hook("inbox", "Bash", read)
