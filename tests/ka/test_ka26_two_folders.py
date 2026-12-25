# SPDX-License-Identifier: MIT
"""Where ~/.qwk can't be written (Codex's sandbox), qwk saves in the project's .qwk. What reads the records reads both folders:
hidden years, looks, guesses, datasets, licence answers and raw files, whichever side saved them."""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import ka_fixtures as ka
from quantwright import cli, doctor, hiddenyears, moneygate, records, util
from quantwright.data import catalog, convert, licences
from quantwright.lab import band, hooks, learn
from quantwright.util import Refused
from test_ka4_hidden_years import RUNNER, SEAL

ADD = ("data", "add", "bars.csv", "--recipe", "auto", "--answer", "symbol=AAA")
KIT = Path(__file__).resolve().parents[2]


class Two:
    """A project, and a home whose ~/.qwk can be written in the user's own terminal ("own") and not in the sandbox ("box")."""

    def __init__(self, tmp_path, monkeypatch):
        self.home, self.mp, self.where = tmp_path / "home", monkeypatch, "own"
        self.home.mkdir()
        monkeypatch.delenv("QWK_HOME", raising=False)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: self.home))
        real = util._writable_or_creatable
        monkeypatch.setattr(util, "_writable_or_creatable", lambda p: real(p) and (self.where == "own" or not p.is_relative_to(self.own)))
        self.root = ka.lab(tmp_path)
        monkeypatch.chdir(self.root)
        self.own, self.box = self.home / ".qwk", self.root / ".qwk"
        (self.root / "bt.py").write_text(RUNNER)
        bars = ka.daily_bars()
        ka.write(self.root / "bars.csv", bars)
        i = next(k for k, b in enumerate(bars) if b["session_date"] >= SEAL)
        for name, back in (("late.csv", 20), ("later.csv", 12), ("early.csv", 200)):
            ka.write(self.root / name, ka.swing_trades(bars, ((i - back, 60, "long"),)))

    def qwk(self, where, *args, code=0):
        self.where = where
        util._SAID.clear()
        out, err = io.StringIO(), io.StringIO()
        self.mp.setattr(sys, "stderr", err)
        got = cli.main([str(a) for a in args], cli.Deps(out=out, err=err))
        assert got == code, out.getvalue() + err.getvalue()
        return out.getvalue(), err.getvalue()

    @property
    def made(self):
        """What this computer saves in the project's .qwk."""
        self.box.mkdir(exist_ok=True)
        return util._made_here(self.box)

    def at(self, where):
        return self.own if where == "own" else self.made

    def seal(self, where, date=SEAL):
        return self.qwk(where, *ADD, "--seal", date, "--study", "s")

    def run(self, where, name, study="s"):
        return self.qwk(where, "run", "--study", study, "--trades", "trades.csv", "--", sys.executable, "bt.py", name, "2013-01-02", "2014-12-31")[0]

    def hook(self, name, tool, ti, cwd=None):
        self.where = "own"  # hooks run outside the sandbox
        ev = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": ti, "cwd": str(cwd or self.root)}
        return hooks.run(name, json.dumps(ev), {"HOME": str(self.home)})[1]


@pytest.fixture
def two(tmp_path, monkeypatch):
    return Two(tmp_path, monkeypatch)


@pytest.mark.parametrize("sealed,ran", [("box", "own"), ("own", "box")])
def test_a_seal_made_on_one_side_holds_on_the_other(two, sealed, ran):
    two.seal(sealed)
    assert (two.at(sealed) / "seals" / "s.json").is_file() and not (two.at(ran) / "seals").exists()
    assert "read the hidden years (from 2014-06-02): look 1" in two.run(ran, "late.csv")
    assert [e["study"] for e in records.read(two.root) if e.get("kind") == "holdout_look"] == ["s"]
    assert (two.at(ran) / "seals" / hiddenyears.LOOKS).is_file()  # kept beside the seals, on the side that ran it
    assert "looked at once (s)" in band.band(two.root)
    assert "look 1" in two.run(sealed, "late.csv") and "look 2" in two.run(sealed, "later.csv")  # one count for both sides
    assert "look 2" in two.run(ran, "later.csv")
    card = json.loads(two.qwk(ran, "card", "--json", "latest", "--study", "s", "--capital", ka.CAP)[0])
    assert card["holdout"].startswith(f"self-sealed from {SEAL}, looked at 2 times") and card["sealed"]["seal_date"] == SEAL


@pytest.mark.parametrize("sealed,ran", [("box", "own"), ("own", "box")])
def test_a_run_under_another_study_is_matched_by_the_other_sides_bars(two, sealed, ran):
    two.seal(sealed)
    assert "look 1 (set for study 's'; this is study 'other')" in two.run(ran, "late.csv", study="other")


def test_a_look_that_both_folders_hold_is_one_look(two):
    two.seal("own")
    two.run("own", "late.csv")
    (two.made / "seals").mkdir(parents=True)
    shutil.copy(two.own / "seals" / hiddenyears.LOOKS, two.made / "seals" / hiddenyears.LOOKS)
    shutil.rmtree(two.root / "research")  # the lab's own log, so that only the folders count
    assert hiddenyears.of("s", two.root)["looks"] == 1


def another_project(two, tmp_path):
    """The user's next project, with the same data and rule files and no records of its own."""
    root = tmp_path / "next"
    shutil.copytree(two.root, root, ignore=shutil.ignore_patterns(".qwk", "research"))
    two.mp.chdir(root)
    return root


def test_a_look_made_in_the_sandbox_counts_in_the_next_project(two, tmp_path):
    two.seal("own")
    assert "look 1" in two.run("box", "late.csv")
    two.hook("inbox", "Bash", {"command": "cat README.md"})  # the next thing that runs outside the sandbox
    another_project(two, tmp_path)
    assert "look 2" in two.run("own", "later.csv") and "look 1" not in two.run("box", "later.csv")
    lines = (two.own / "seals" / hiddenyears.LOOKS).read_text().splitlines()
    assert len(lines) == len(set(lines)) == 2


def test_hidden_years_opened_in_the_sandbox_are_open_in_the_next_project(two, tmp_path):
    rec = {"schema": "qw-seal-1", "kind": "sealed", "study": "v", "symbol": "AAA", "ds_id": "ds_00000000", "version": 1, "seal_date": SEAL, "status": "sealed",
           "end": "2015-01-01", "sealed_on": "2026-01-05", "sealed_file": "x.sealed", "sealed_sha256": "ab", "data_root": "00", "opened_on": None}
    for home, more in ((two.own, {}), (two.made, {"status": "opened", "opened_on": "2026-01-09", "opened_file": "00"})):
        (home / "seals").mkdir(parents=True)
        (home / "seals" / "v.json").write_text(json.dumps({**rec, **more}))
    two.hook("inbox", "Bash", {"command": "cat README.md"})
    another_project(two, tmp_path)
    assert "opened on 2026-01-09" in two.qwk("own", "data", "ls")[0]
    assert "2026-01-09" in "".join(two.qwk("own", "unseal", "v", code=cli.NOT_CHECKED))


def test_looks_at_a_study_sealed_only_in_the_project_stay_there(two, tmp_path):
    """Another project's study can have the same name."""
    two.seal("box")
    two.run("box", "late.csv")
    two.hook("inbox", "Bash", {"command": "cat README.md"})
    assert not (two.own / "seals").exists()
    root = another_project(two, tmp_path)
    two.root = root
    two.seal("box")
    assert "look 1" in two.run("box", "later.csv")


def test_of_two_seals_for_one_study_the_earlier_date_holds_and_it_is_said(two):
    two.seal("box", "2014-06-02")
    rec = json.loads((two.made / "seals" / "s.json").read_text())
    (two.own / "seals").mkdir(parents=True)
    (two.own / "seals" / "s.json").write_text(json.dumps({**rec, "seal_date": "2014-09-01"}))
    out, err = two.qwk("own", "run", "--study", "s", "--trades", "trades.csv", "--", sys.executable, "bt.py", "late.csv", "2013-01-02", "2014-06-30")
    assert "read the hidden years (from 2014-06-02): look 1" in out
    assert err.count("study 's' has two seals, from 2014-06-02 and from 2014-09-01. The earlier date holds.") == 1
    assert band.band(two.root).count("(s)") == 1
    out = two.qwk("own", "data", "ls")[0]
    assert "2014-06-02" in out and "2014-09-01" in out


def test_a_study_is_sealed_once_whichever_side_asks(two):
    two.seal("own")
    err = two.qwk("box", *ADD, "--seal", "2014-01-02", "--study", "s", code=cli.NOT_CHECKED)
    assert "already" in "".join(err) and not (two.made / "seals").exists()


def test_the_seal_is_found_from_a_folder_inside_the_lab_and_from_outside_it(two, tmp_path):
    two.seal("box")
    (two.root / "src" / "a").mkdir(parents=True)
    two.where = "own"
    two.mp.chdir(two.root / "src" / "a")
    assert [r["study"] for r in hiddenyears._seals()] == ["s"]
    two.mp.chdir(tmp_path)
    assert hiddenyears._seals() == [] and hiddenyears.of("s", two.root)["date"] == SEAL


@pytest.mark.parametrize("project", ["lab", "git", "lab in git", "git in lab"])
def test_a_record_saved_from_a_subfolder_lies_in_the_projects_root(two, tmp_path, project):
    """In a lab the lab's root, else the Git repository's: one place, whichever subfolder the agent works in."""
    if project == "git":
        (two.root / ".quant" / "lab.toml").unlink()
    if "git" in project:
        ({"git in lab": two.root / "sub"}.get(project) or (tmp_path if project == "lab in git" else two.root)).joinpath(".git").mkdir(parents=True)
    sub = two.root / "sub" / "deep"
    sub.mkdir(parents=True)
    shutil.copy(two.root / "bars.csv", sub / "bars.csv")
    two.mp.chdir(sub)
    two.mp.setattr(util.qwk_home, "_said", False, raising=False)
    err = two.seal("box")[1]
    assert (two.made / "seals" / "s.json").is_file() and not list(sub.rglob(".qwk")) and err.count(f"this project's {two.box} is used") == 1
    for where in (two.root, sub, sub.parent):
        two.mp.chdir(where)
        two.where = "own"
        assert [r["study"] for r in hiddenyears._seals()] == ["s"], where
    two.mp.chdir(two.root)
    assert "look 1" in two.run("own", "late.csv")
    two.mp.chdir(tmp_path)
    if project != "lab in git":
        assert hiddenyears._seals() == []
    assert hiddenyears.of("s", two.root)["looks"] == 1


@pytest.mark.parametrize("kind", ["lab", "git"])
def test_a_record_a_session_in_a_subfolder_saved_there_is_found_from_the_root(two, tmp_path, kind):
    """A sandbox started in a subfolder can write there only."""
    if kind == "git":
        shutil.rmtree(two.root / ".quant")
        (two.root / ".git").mkdir()
    sub = two.root / "a" / "b"
    sub.mkdir(parents=True)
    shutil.copy(two.root / "bars.csv", sub / "bars.csv")
    two.mp.chdir(sub)
    real = util._writable_or_creatable
    two.mp.setattr(util, "_writable_or_creatable", lambda p: real(p) and (two.where == "own" or p.is_relative_to(sub)))
    two.seal("box")
    assert (util._made_here(sub / ".qwk") / "seals" / "s.json").is_file() and not two.box.exists()
    for at in (two.root, two.root / "a"):
        two.mp.chdir(at)
        two.where = "own"
        util.forget_folders()
        assert [r["study"] for r in hiddenyears._seals()] == ["s"], at
    two.mp.chdir(two.root)
    assert "look 1" in two.run("own", "late.csv")
    (sub / ".quant").mkdir()
    (sub / ".quant" / "lab.toml").write_text("")  # a lab inside is a project of its own
    util.forget_folders()
    assert hiddenyears._seals() == []


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a folder its owner can't write")
def test_where_the_projects_root_is_closed_the_nearest_folder_that_is_not(two):
    deep = two.root / "a" / "b" / "c"
    deep.mkdir(parents=True)
    two.where = "box"
    two.mp.chdir(deep)
    assert util.qwk_home() == two.made
    shutil.rmtree(two.box)
    two.root.chmod(0o555)
    try:
        assert util.qwk_home() == util._made_here(two.root / "a" / ".qwk") == util.qwk_homes()[0]
        two.mp.chdir(two.root / "a" / "b")
        assert util._made_here(two.root / "a" / ".qwk") in util.qwk_homes()  # read from the folders below it
    finally:
        two.root.chmod(0o755)


def test_an_older_folder_in_a_subfolder_is_still_read_there(two):
    sub = two.root / "sub" / ".qwk"
    sub.mkdir(parents=True)
    for q in (sub, two.box):
        q.mkdir(exist_ok=True)
        util._made_here(q).mkdir()
    two.mp.chdir(two.root / "sub")
    two.where = "box"
    assert util.qwk_homes() == [two.made, util._made_here(sub)]


def test_the_home_folder_is_no_project(two):
    (two.home / ".git").mkdir()
    work = two.home / "Documents" / "work"
    work.mkdir(parents=True)
    two.mp.chdir(work)
    two.where = "box"
    assert util.qwk_home() == util._made_here(work / ".qwk")


# ---------- the hooks run outside the sandbox ----------

@pytest.mark.parametrize("saved,asked", [("box", "own"), ("own", "box")])
def test_a_guess_is_known_on_both_sides(two, saved, asked):
    reveal = {"command": "qwk learn reveal SIM-ZERO"}
    assert "No guess for SIM-ZERO" in two.hook("learn-reveal", "Bash", reveal)
    sent = []

    def post(url, body):
        sent.append((url.rsplit("/", 1)[-1], body.get("token")))
        return 200, {"answer": "x"}
    two.where = saved
    assert learn.commit("SIM-ZERO", "luck", "60", post=post)[0] == 0
    assert (two.at(saved) / "learn" / "commits.json").is_file()
    assert two.hook("learn-reveal", "Bash", reveal) == ""
    two.where = asked
    assert learn.commit("SIM-ZERO", "skill", "90", post=post)[1].startswith("You committed a guess for SIM-ZERO")
    code, text = learn.reveal("SIM-ZERO", post=post)
    assert code == 0 and "Your guess: luck (confidence 60%)" in text and [s[0] for s in sent] == ["commit", "reveal"]
    assert not (two.at(asked) / "learn").exists()  # nothing is copied


def test_the_read_hook_knows_the_raw_files_in_the_project(two):
    vendor = two.root / "es.csv"
    shutil.copy(two.root / "bars.csv", vendor)
    two.qwk("box", *ADD[:2], "es.csv", *ADD[3:], "--licence", "norgate")
    [raw] = (two.made / "raw").iterdir()
    (two.made / "inbox").mkdir()
    shutil.copy(vendor, two.made / "inbox" / "es.csv")
    (two.made / "inbox" / "mine.csv").write_text("my rows")
    (two.own / "raw").mkdir(parents=True)
    (two.own / "raw" / "mine").write_text("my rows")
    sub = two.root / "src"
    sub.mkdir()
    for p in (raw, two.made / "inbox" / "es.csv"):
        rel = p.relative_to(two.root).as_posix()
        assert "Norgate" in two.hook("inbox", "Read", {"file_path": str(p)})
        for cmd in (f"cat {p}", f"head -5 {rel}", f"cat ./{rel}", f"cat '{rel}'", "cat .qwk/*/raw/*", f"grep -r 1 .qwk/{two.made.name}/inbox"):
            assert "deny" in two.hook("inbox", "Bash", {"command": cmd}), cmd
        assert "deny" in two.hook("inbox", "Bash", {"command": f"cat ../{rel}"}, cwd=sub)
        assert "deny" in two.hook("inbox", "Bash", {"command": "type " + rel.replace("/", "\\")})  # Windows
        assert two.hook("inbox", "Bash", {"command": f"python bt.py {rel}"}) == ""
    for cmd in (f"cat .qwk/{two.made.name}/inbox/mine.csv", "cat ~/.qwk/raw/*", f"cat {two.own}/raw/*", "cat /somewhere/else/.qwk/raw/*"):
        assert two.hook("inbox", "Bash", {"command": cmd}) == "", cmd
    assert "deny" in two.hook("inbox", "Bash", {"command": "cat bars.csv"})  # the user's own copy of the vendor's file


def test_the_licence_rows_of_the_lab_come_from_both_sides(two):
    two.qwk("box", *ADD, "--licence", "firstrate")
    [ds] = catalog.ids()
    (two.root / ".quant").mkdir(exist_ok=True)
    (two.root / ".quant" / "data.lock").write_text(json.dumps({ds: {"version": 1}}))
    two.where = "own"
    assert hooks._locked_licences(two.root, {}) == {"firstrate"}
    m = json.loads((two.made / "datasets" / ds / "v1" / "manifest.json").read_text())
    assert licences.remembered(m["recipe"]) == "firstrate" and not (two.own / licences.ANSWERS_FILE).exists()


# ---------- datasets ----------

def test_a_dataset_is_read_on_both_sides_and_added_once(two):
    two.qwk("box", *ADD)
    [ds] = catalog.ids()
    assert f"{ds} AAA 1d v1" in two.qwk("own", "data", "ls")[0]
    assert "every leaf matches" in two.qwk("own", "data", "verify", ds)[0]
    assert "same data_root" in two.qwk("own", "data", "rebuild", ds)[0]
    assert "Already" in two.qwk("own", *ADD)[0] and not (two.own / "datasets").exists()
    out = two.qwk("own", "data", "rm", ds, "--yes")[0]
    assert "Removed" in out and catalog.ids() == []


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a folder its owner can't write")
def test_a_dataset_that_cannot_be_removed_here_says_where_it_is(two):
    two.qwk("own", *ADD)
    [ds] = catalog.ids()
    (two.own / "datasets").chmod(0o555)
    try:
        out = "".join(two.qwk("box", "data", "rm", ds, "--yes", code=cli.NOT_CHECKED))
    finally:
        (two.own / "datasets").chmod(0o755)
    assert str(two.own / "datasets") in out and "Nothing was removed." in out and catalog.ids() == [ds]


def test_two_datasets_saved_apart_under_one_number(two):
    """Added on each side before either could see the other: both are listed, and the number means the side that is asked."""
    two.qwk("box", *ADD)
    [ds] = catalog.ids()
    shutil.move(two.box, two.root / "aside")
    ka.write(two.root / "bars.csv", ka.daily_bars(seed=6))
    two.qwk("own", *ADD)
    shutil.move(two.root / "aside", two.box)
    roots = [m["data_root"] for m in catalog.versions(ds)]
    assert len(set(roots)) == 2 and catalog.load(ds, 1)[1]["data_root"] == roots[-1]
    out, err = two.qwk("own", "data", "describe", ds)
    assert f"{ds} v1 is two datasets: {two.own / 'datasets' / ds / 'v1'} is used" in err and err.count("two datasets") == 1
    assert "every leaf matches" in two.qwk("own", "data", "verify", ds)[0]
    ka.write(two.root / "bars.csv", ka.daily_bars(seed=7))
    assert f"{ds} v2" in two.qwk("own", *ADD)[0]


# ---------- the rest ----------

def test_settings_are_read_from_both_and_never_copied(two):
    two.where = "own"
    doctor.save_setting("databento_portal_cap_set_on", "2026-12-01")
    two.where = "box"
    assert doctor.load_settings() == {"databento_portal_cap_set_on": "2026-12-01"}
    doctor.save_setting("debrief_count", False)
    assert json.loads((two.made / "settings.json").read_text()) == {"debrief_count": False}
    assert doctor.load_settings() == {"databento_portal_cap_set_on": "2026-12-01", "debrief_count": False}


def test_a_quote_and_its_used_approval_are_known_on_both_sides(two):
    class Server:
        def create_confirmation(self, h):
            return {"confirmation_id": "c-1"}
    gate = moneygate.Gate(Server(), ("00" * 32,))
    two.where = "box"
    cid, _ = gate.open(q := moneygate.make_quote("databento", {}, "1.00"))
    two.where = "own"
    assert gate.saved_quote(cid) == json.loads(json.dumps(q))
    (two.made / "quotes" / f"{cid}.used").write_text("2026-12-01")
    with pytest.raises(Refused, match="already used on 2026-12-01"):
        gate.require_approval(cid, q)


def test_QWK_HOME_stands_alone(two, tmp_path):
    two.seal("box")
    two.mp.setenv("QWK_HOME", str(tmp_path / "mine"))
    two.where = "own"
    assert util.qwk_homes() == util.qwk_homes(lab=two.root) == [tmp_path / "mine"]
    assert hiddenyears._seals(two.root) == [] and catalog.ids() == []
    env = {"HOME": str(two.home), "QWK_HOME": str(tmp_path / "mine")}
    two.mp.delenv("QWK_HOME")
    assert util.qwk_homes(env["QWK_HOME"]) == [tmp_path / "mine"] and not learn.has_commit("SIM-ZERO", env)


def test_the_folder_qwk_writes_to_comes_first_and_each_is_there_once(two):
    two.seal("box")
    two.where = "own"
    assert util.qwk_homes(lab=two.root) == [two.own, two.made]
    two.where = "box"
    assert util.qwk_homes() == [two.made]  # there is no ~/.qwk yet
    two.own.mkdir()
    assert util.qwk_homes(lab=two.root) == [two.made, two.own]
    two.mp.chdir(two.home)
    two.where = "own"
    assert util.qwk_homes() == [two.own] and not (two.own / ".gitignore").exists()  # the home folder is not a project


def test_what_the_hooks_counted_is_read_in_the_sandbox(two):
    from quantwright.lab.common import plugin_data
    two.where = "own"
    day = plugin_data({}) / "tv-budget" / f"{util.utcnow().date()}.json"
    assert day.is_relative_to(two.own)
    day.parent.mkdir(parents=True)
    day.write_text('{"count": 7}')
    two.where = "box"
    assert band.tv_count_today({}) == 7


@pytest.mark.skipif(shutil.which("git") is None, reason="needs Git")
def test_git_sees_nothing_of_the_projects_folder(two):
    def status():
        return subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=two.root, check=True, capture_output=True, text=True).stdout
    subprocess.run(["git", "init", "-q"], cwd=two.root, check=True)
    two.seal("box")
    assert (two.made / "raw").is_dir() and ".qwk" not in status()
    (two.box / ".gitignore").write_text("!*\n")  # the user's own: the one beside the raw files still holds
    assert "/raw/" not in status()
    two.qwk("box", "data", "ls")
    assert "/raw/" not in status() and (two.box / ".gitignore").read_text() == "!*\n"
    shutil.rmtree(two.box)
    (two.box / "raw").mkdir(parents=True)  # a folder from an earlier version
    (two.box / "raw" / "x").write_text("rows")
    assert ".qwk/raw" in status()
    two.qwk("own", "data", "ls")
    assert ".qwk" not in status() and (two.box / ".gitignore").read_text() == "*\n"


def _link(at, to):
    try:
        at.symlink_to(to)
    except OSError:
        pytest.skip("links can't be made here")


@pytest.mark.parametrize("where", ["own", "box"])
def test_a_gitignore_that_is_a_link_is_not_written_through(two, where):
    out = two.home / "ignore"
    two.made.mkdir()
    for folder in (two.box, two.made):
        _link(folder / ".gitignore", out)
    two.qwk(where, "data", "ls")
    two.hook("inbox", "Bash", {"command": "cat README.md"})
    if where == "box":
        two.qwk(where, *ADD)
    assert not out.exists()


def test_a_gitignore_that_is_a_link_stays_as_it_is_on_every_system(two, monkeypatch):
    """On Windows, open(..., "x") goes to where a link points. Here it does so on every system."""
    out = two.home / "ignore"
    two.made.mkdir()
    for folder in (two.box, two.made):
        _link(folder / ".gitignore", out)
    monkeypatch.setattr(util, "open", lambda p, *a, **kw: open(os.path.realpath(p), *a, **kw), raising=False)
    two.qwk("own", "data", "ls")
    two.qwk("box", *ADD)
    assert not out.exists() and all((f / ".gitignore").is_symlink() for f in (two.box, two.made))


@pytest.mark.parametrize("at", ["sub", ".qwk"])
def test_a_folder_that_lies_elsewhere_is_not_the_projects(two, at):
    away = two.home / "away"
    (away / ".qwk" / "raw").mkdir(parents=True)
    if at == ".qwk":
        shutil.rmtree(two.box, ignore_errors=True)
    if os.name == "nt":  # a junction, which needs no special right
        import _winapi
        _winapi.CreateJunction(str(away), str(two.root / at))
    else:
        (two.root / at).symlink_to(away)
    two.qwk("own", "data", "ls")
    assert not (away / ".gitignore").exists() and [p.name for p in (away / ".qwk").iterdir()] == ["raw"]


def test_a_hook_outside_the_sandbox_writes_its_cache_in_the_users_own_folder(two, monkeypatch):
    from quantwright.lab import common
    for name in ("QWK_HOME", "CLAUDE_PLUGIN_DATA"):
        monkeypatch.delenv(name, raising=False)
    (two.made / "cache" / "plugin").mkdir(parents=True)
    two.where = "own"
    assert common.plugin_data({}) == two.own / "cache" / "plugin"
    two.where = "box"
    assert common.plugin_data({}) == two.made / "cache" / "plugin"


def test_a_gitignore_of_the_users_own_stays_and_is_named(two):
    two.made.mkdir()
    (two.made / ".gitignore").write_text("!*\n")
    err = two.qwk("box", *ADD)[1]
    assert err.count("git may take the raw data files") == 1 and (two.made / ".gitignore").read_text() == "!*\n"


def test_a_folder_that_is_a_link_elsewhere_is_neither_read_nor_written(two):
    away = two.home / "away"
    (away / "seals").mkdir(parents=True)
    (away / "seals" / "s.json").write_text(json.dumps({"study": "s", "seal_date": SEAL}))
    _link(two.box, away)
    two.where = "own"
    assert hiddenyears._seals() == []
    out = "".join(two.qwk("box", *ADD, code=cli.NOT_CHECKED))
    assert "or is a link" in out and "Nothing was saved." in out and [p.name for p in away.iterdir()] == ["seals"]


def test_a_folder_that_is_a_link_to_the_users_own_works_and_counts_once(two):
    two.seal("own")
    _link(two.box, two.own)
    two.where = "own"
    assert util.qwk_homes() == [two.own] and len(hiddenyears._seals()) == 1 and not (two.own / ".gitignore").exists()


def test_the_labs_own_block_names_the_folder():
    assert ".qwk/" in (KIT / "templates" / "lab" / "gitignore-block.txt").read_text(encoding="utf-8").splitlines()


# ---------- the real sandbox ----------

CODEX = shutil.which("codex")
needs_codex = pytest.mark.skipif(sys.platform != "darwin" or CODEX is None, reason="needs Codex on macOS")


@pytest.fixture
def real():
    """A lab and an empty home outside the temporary folders (Codex lets a program write in those), and qwk in and out of the sandbox."""
    import tempfile
    base = Path(tempfile.mkdtemp(prefix=".qwk-sandbox-test-", dir=Path.home())).resolve()
    try:
        home, root = base / "home", ka.lab(base)
        (home / ".codex").mkdir(parents=True)
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(home / ".codex"), "PYTHONPATH": str(Path(cli.__file__).parents[1]),
               "PYTHONDONTWRITEBYTECODE": "1"}
        (root / "bt.py").write_text(RUNNER)
        (root / "sub").mkdir()
        bars = ka.daily_bars()
        ka.write(root / "bars.csv", bars)
        ka.write(root / "sub" / "bars.csv", bars)
        i = next(k for k, b in enumerate(bars) if b["session_date"] >= SEAL)
        ka.write(root / "late.csv", ka.swing_trades(bars, ((i - 20, 60, "long"),)))
        box = [CODEX, "sandbox", "-c", 'sandbox_mode="workspace-write"', "--"]

        def go(where, *args, cwd=root, cd=None):
            """`cd`: the folder the command goes to by itself, as an agent does in a session started at the project's root."""
            cmd = args if args[0].startswith("/") else (sys.executable, "-P", "-m", "quantwright", *args)
            cmd = ("/bin/sh", "-c", 'cd "$0" && exec "$@"', str(cd), *cmd) if cd else cmd
            r = subprocess.run([*(box if where == "box" else ()), *cmd], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
            return r.returncode, r.stdout + r.stderr
        if go("box", "/usr/bin/touch", str(home / "x"))[0] == 0 or go("box", "/usr/bin/true")[0] != 0:
            pytest.skip("this Codex's sandbox can't be started here")
        yield home, root, go
    finally:
        shutil.rmtree(base, ignore_errors=True)


def ran(study):
    return ("run", "--study", study, "--trades", "trades.csv", "--", sys.executable, "bt.py", "late.csv", "2013-01-02", "2014-12-31")


@needs_codex
def test_in_codexs_own_sandbox(real):
    home, root, go = real
    code, out = go("box", *ADD, "--seal", SEAL, "--study", "in")
    assert code == 0 and list(root.glob(".qwk/*/seals/in.json")) and not (home / ".qwk").exists(), out
    code, out = go("own", *ran("in"))
    assert code == 0 and "look 1" in out, out
    code, out = go("own", *ADD, "--seal", SEAL, "--study", "out")
    assert code == 0 and (home / ".qwk" / "seals" / "out.json").is_file(), out
    code, out = go("box", *ran("out"))
    assert code == 0 and "look 1" in out, out


@needs_codex
def test_a_session_started_in_a_subfolder_of_the_project(real):
    home, root, go = real
    code, out = go("box", *ADD, "--seal", SEAL, "--study", "in", cwd=root / "sub")
    assert code == 0 and list(root.glob("sub/.qwk/*/seals/in.json")) and not (root / ".qwk").exists(), out
    code, out = go("own", *ran("in"))
    assert code == 0 and "look 1" in out, out


@needs_codex
@pytest.mark.parametrize("project", ["lab", "git"])
def test_a_seal_made_in_a_subfolder_of_the_sandbox_is_seen_from_the_root_and_from_outside(real, project):
    home, root, go = real
    if project == "git":
        shutil.rmtree(root / ".quant")
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    code, out = go("box", *ADD, "--seal", SEAL, "--study", "in", cd=root / "sub")
    assert code == 0 and out.count(f"this project's {root / '.qwk'} is used") == 1 and not (root / "sub" / ".qwk").exists(), out
    code, out = go("own", *ran("in"))
    assert code == 0 and "look 1" in out, out
    code, out = go("own", "card", "--json", "--study", "in", "--trades", str(root / "late.csv"), "--capital", str(ka.CAP), "--lab", str(root), cwd=home)
    assert code == 0 and json.loads(out[out.index("{"):])["holdout"].startswith(f"self-sealed from {SEAL}, looked at"), out
