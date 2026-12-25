# SPDX-License-Identifier: MIT
"""A setting changed in an imported file is the setting that runs, also when the edit comes in the same second at the same
length. Python then takes its cached copy (__pycache__) for current and runs the old value."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_kn1_run import PY, facts, lab_with_runner, qwk  # noqa: E402
from quantwright import leakprobe, runner  # noqa: E402

BT = ("import json\nfrom lib.strategy import FAST\n"
      "json.dump({'net': FAST / 1000, 'hold': 0.0, 'trades': 5}, open('results.json', 'w'))\n")


@pytest.fixture(autouse=True)
def as_on_a_users_machine(monkeypatch):
    """Python writes its cached copies, as it does unless told otherwise."""
    for name in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"):
        monkeypatch.delenv(name, raising=False)


def setting(folder: Path, fast: int, second: int) -> None:
    """Write the setting, and put the edit and the copies made so far into one second."""
    source = folder / "lib" / "strategy.py"
    source.parent.mkdir(exist_ok=True)
    source.write_text(f"FAST = {fast}\n", encoding="utf-8")
    for p in (source, *source.parent.glob("__pycache__/*.pyc")):
        os.utime(p, (second, second))


@pytest.mark.parametrize("before", ["qwk", "python"])
def test_a_same_second_edit_of_the_same_length_gives_the_new_figures(before, tmp_path):
    lab, second = lab_with_runner(tmp_path), int(time.time())
    (lab / "bt.py").write_text(BT, encoding="utf-8")
    setting(lab, 20, second)
    if before == "qwk":
        assert "net +2.0%" in facts(qwk(lab, "run", "--", PY, "bt.py")[1])
    else:
        subprocess.run([PY, "bt.py"], cwd=lab, check=True)
    assert list(lab.glob("lib/__pycache__/*.pyc"))  # Python kept a copy; without one this test shows nothing
    setting(lab, 30, second)
    line = facts(qwk(lab, "run", "--", PY, "bt.py")[1])
    assert "net +3.0%" in line and json.loads((lab / "results.json").read_text())["net"] == 0.03
    assert line.startswith(f"qwk run: version {2 if before == 'qwk' else 1} of study 'default'")


def test_the_leak_probe_runs_the_new_setting_too(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    second = int(time.time())
    Path("bt.py").write_text("import sys\nfrom lib.strategy import FAST\nopen(sys.argv[2], 'w').write(str(FAST))\n", encoding="utf-8")
    for fast in (20, 30):
        setting(tmp_path, fast, second)
        assert leakprobe._run([PY, "bt.py", "{bars}", "{trades}"], tmp_path / "bars.csv", tmp_path / "t.csv") is None
        assert (tmp_path / "t.csv").read_text() == str(fast)


def copy_of(source: Path, age: int) -> Path:
    """A source and its cached copy, written `age` seconds after the source's last change."""
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("X = 1\n", encoding="utf-8")
    pyc = source.parent / "__pycache__" / f"{source.stem}.cpython-313.pyc"
    pyc.parent.mkdir(exist_ok=True)
    pyc.write_bytes(b"copy")
    changed = int(source.stat().st_mtime)
    os.utime(pyc, (changed + age, changed + age))
    return pyc


def test_only_the_projects_own_doubtful_copies_go(tmp_path):
    doubtful = [copy_of(tmp_path / "strategy.py", 0), copy_of(tmp_path / "src" / "pkg" / "a.py", 0)]
    kept = [copy_of(tmp_path / "old.py", 5), copy_of(tmp_path / ".venv" / "lib" / "b.py", 0), copy_of(tmp_path / "site-packages" / "c.py", 0),
            copy_of(tmp_path / "myenv" / "lib" / "d.py", 0)]
    (tmp_path / "myenv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
    runner.drop_doubtful_copies([PY, "strategy.py"], tmp_path, tmp_path)
    assert not any(p.exists() for p in doubtful) and all(p.exists() for p in kept)


def test_a_named_script_brings_its_own_folder_and_the_home_folder_is_not_searched(tmp_path, monkeypatch):
    home = tmp_path / "home"
    beside, below, named = copy_of(home / "a.py", 0), copy_of(home / "Documents" / "b.py", 0), copy_of(home / "bt" / "c.py", 0)
    monkeypatch.setattr(Path, "home", lambda: home)
    runner.drop_doubtful_copies([PY, "bt/c.py"], home, home)
    assert not beside.exists() and not named.exists() and below.exists()


def link(at: Path, to: Path) -> None:
    try:
        at.symlink_to(to, target_is_directory=to.is_dir())
    except OSError:
        pytest.skip("this Windows account may not make links")


def test_nothing_outside_the_project_changes_through_a_link(tmp_path):
    project, outside = tmp_path / "project", tmp_path / "outside"
    beside = copy_of(outside / "cache" / "a.py", 0)              # reached through a linked __pycache__
    copy_of(outside / "folder" / "b.py", 0)                      # through a linked folder
    copy_of(outside / "source" / "c.py", 0)                      # through a linked source
    single = copy_of(outside / "copy" / "d.py", 0)               # through a linked .pyc
    own = [copy_of(project / n / f"{n}.py", 0) for n in ("c", "d")]
    note = project / "c" / "__pycache__" / "note.txt"
    note.write_text("mine")
    (project / "a.py").write_text("X = 1\n")
    os.utime(project / "a.py", (time.time() + 9, time.time() + 9))
    link(project / "__pycache__", beside.parent)
    link(project / "b", outside / "folder")
    (project / "c" / "c.py").unlink()
    link(project / "c" / "c.py", outside / "source" / "c.py")
    own[1].unlink()
    link(own[1], single)

    def there():
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in outside.rglob("*") if p.is_file()}
    before = there()
    assert len(before) == 8
    runner.drop_doubtful_copies([PY, "a.py"], project, project)
    assert there() == before and note.read_text() == "mine"
    assert not own[0].exists() and not own[1].is_symlink()       # the project's own copies went, one of them a link


def test_code_given_on_the_command_line_is_not_taken_for_a_file_name(tmp_path):
    lab = lab_with_runner(tmp_path)
    code = "import json\n" + "# a long program\n" * 100 + "json.dump({'net': 0.03, 'hold': 0.0, 'trades': 5}, open('results.json', 'w'))"
    assert facts(qwk(lab, "run", "--", PY, "-c", code)[1]).startswith("qwk run: version 1 of study 'default'")


def outside_and_project(tmp_path):
    """A lab, and a folder outside it with a script and a helper below it, each with a doubtful copy."""
    lab, shared = lab_with_runner(tmp_path), tmp_path.resolve() / "shared"
    kept = [copy_of(shared / "run.py", 0), copy_of(shared / "deep" / "m.py", 0)]
    (shared / "run.py").write_text("import json\njson.dump({'net': 0.03, 'hold': 0.0, 'trades': 5}, open('results.json', 'w'))\n")
    return lab, shared, kept


@pytest.mark.parametrize("how", ["a linked script", "a linked argument", "a full path"])
def test_a_file_outside_the_project_brings_nothing_of_its_folder(how, tmp_path):
    lab, shared, kept = outside_and_project(tmp_path)
    own = copy_of(lab / "lib" / "a.py", 0)
    (lab / "bt.py").write_text(BT.replace("from lib.strategy import FAST\n", "FAST = 30\n"), encoding="utf-8")
    argv = {"a linked script": ["run.py"], "a linked argument": ["bt.py", "--c=run.py"], "a full path": [str(shared / "run.py")]}[how]
    if how != "a full path":
        link(lab / "run.py", shared / "run.py")
    code, out, _ = qwk(lab, "run", "--", PY, *argv)
    assert code == 0 and "net +3.0%" in facts(out)
    assert all(p.read_bytes() == b"copy" for p in kept) and not own.exists()  # the project's own copy went
    said = runner.OUTSIDE.format(script=shared / "run.py")
    assert out.splitlines().count(said) == (0 if how == "a linked argument" else 1)


def test_a_project_reached_through_a_link_is_the_project(tmp_path):
    lab, _, _ = outside_and_project(tmp_path)
    (lab / "bt.py").write_text(BT.replace("from lib.strategy import FAST\n", "FAST = 30\n"), encoding="utf-8")
    own = [copy_of(lab / "lib" / "a.py", 0), copy_of(lab / "sub" / "b.py", 0)]
    link(tmp_path / "way", lab)
    for argv in (["bt.py"], [str(tmp_path / "way" / "bt.py")], [str(lab / "bt.py")]):
        out = qwk(tmp_path / "way", "run", "--", PY, *argv)[1]
        assert "net +3.0%" in facts(out) and "outside this project" not in out
    assert not any(p.exists() for p in own)


def test_from_a_folder_of_the_lab_its_script_is_inside(tmp_path):
    lab, shared, _ = outside_and_project(tmp_path)
    sub = lab / "sub"
    sub.mkdir()
    assert runner.script_outside([PY, "../bt.py"], sub, lab) is None
    assert runner.script_outside([PY, "-m", "pkg", str(shared / "run.py")], lab, lab) is None
    assert runner.script_outside([PY, str(shared / "run.py")], lab, lab) == runner.OUTSIDE.format(script=shared / "run.py")


def test_the_leak_probe_says_it_too(tmp_path):
    lab, shared, kept = outside_and_project(tmp_path)
    (shared / "run.py").write_text("import sys\nopen(sys.argv[2], 'w').write('entry_ts,exit_ts,side,qty,entry_price,exit_price\\n"
                                   "2024-01-03,2024-01-05,long,1,1,1\\n')\n", encoding="utf-8")
    (lab / "bars.csv").write_text("session_date,open,high,low,close,volume\n" + "".join(f"2024-01-{d:02d},1,1,1,1,1\n" for d in range(1, 11)))
    out = qwk(lab, "leak-probe", "--bars", "bars.csv", "--", PY, str(shared / "run.py"), "{bars}", "{trades}")[1]
    assert out.splitlines().count(runner.OUTSIDE.format(script=shared / "run.py")) == 1 and all(p.exists() for p in kept)
