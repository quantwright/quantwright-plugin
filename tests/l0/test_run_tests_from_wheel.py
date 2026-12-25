# SPDX-License-Identifier: MIT
"""The file-copy and argument logic of release/run_tests_from_wheel.py. A run on a real wheel is done by the release workflow."""
from __future__ import annotations

import os
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("run_tests_from_wheel", ROOT / "release" / "run_tests_from_wheel.py")
rw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rw)


def test_copy_leaves_out_quantwright_and_git_but_keeps_tests_and_hooks(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    for rel in ("quantwright/cli.py", ".git/HEAD", "tests/k2/test_a.py", "tests/quantwright/keep.txt", "hooks/qw_launch.py",
                "skills/x/SKILL.md", "tests/__pycache__/a.pyc", "x.egg-info/PKG-INFO", "pyproject.toml"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    dst.mkdir()
    rw.copy_checkout(src, dst)
    got = {p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()}
    assert got == {"tests/k2/test_a.py", "tests/quantwright/keep.txt", "hooks/qw_launch.py", "skills/x/SKILL.md", "pyproject.toml"}
    assert not (dst / "quantwright").exists()


def test_the_real_checkout_copies_without_quantwright(tmp_path):
    rw.copy_checkout(ROOT, tmp_path)
    assert not (tmp_path / "quantwright").exists()
    assert (tmp_path / "tests" / "conftest.py").is_file() and (tmp_path / "hooks" / "qw_launch.py").is_file()


def test_wheel_version():
    assert rw.wheel_version(Path("dist/quantwright-0.1.0-py3-none-any.whl")) == "0.1.0"
    with pytest.raises(ValueError):
        rw.wheel_version(Path("other-1.0-py3-none-any.whl"))


def test_child_env_drops_pythonpath_and_sets_the_flag():
    env = rw.child_env({"PATH": "/bin", "PYTHONPATH": "/checkout", "VIRTUAL_ENV": "/v", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h", "QW_TEST_INSTALLED": "1"}


def _fake_python(tmp_path, version, where):
    py = tmp_path / "python"
    py.write_text(f"#!/bin/sh\nprintf '%s\\n%s\\n' '{version}' '{where}'\n")
    py.chmod(0o755)
    return py


@pytest.mark.skipif(os.name != "posix", reason="the fake Python is a sh script")
def test_installed_check_wants_the_wheels_version_and_a_path_under_the_venv(tmp_path):
    venv = tmp_path / "venv"
    (venv / "lib").mkdir(parents=True)
    inside = venv / "lib" / "quantwright" / "__init__.py"
    inside.parent.mkdir()
    inside.write_text("")
    env = {"PATH": "/usr/bin:/bin"}
    assert rw.installed_check(_fake_python(tmp_path, "0.1.0", inside), tmp_path, venv, "0.1.0", env) is None
    assert "0.1.0, the wheel is 0.2.0" in rw.installed_check(_fake_python(tmp_path, "0.1.0", inside), tmp_path, venv, "0.2.0", env)
    elsewhere = tmp_path / "checkout" / "quantwright" / "__init__.py"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text("")
    assert "not from the venv" in rw.installed_check(_fake_python(tmp_path, "0.1.0", elsewhere), tmp_path, venv, "0.1.0", env)


def test_main_refuses_a_missing_wheel(tmp_path, capsys):
    assert rw.main(["--wheel", str(tmp_path / "none.whl"), "--venv", str(tmp_path), "tests/x.py"]) == 2
    assert "missing wheel" in capsys.readouterr().err


def test_a_listed_test_runs_on_the_source_only_when_it_was_asked_for():
    listed = "# why\ntests/a/test_x.py::test_one\ntests/b/test_y.py\n"
    assert rw.on_source(["tests", "pine/tests"], listed) == ["tests/a/test_x.py::test_one", "tests/b/test_y.py"]
    assert rw.on_source(["tests/a/test_x.py"], listed) == ["tests/a/test_x.py::test_one"]
    assert rw.on_source(["tests/a/test_x"], listed) == [] == rw.on_source(["tests/c"], listed)
