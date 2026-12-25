# SPDX-License-Identifier: MIT
"""The wheel carries templates/, learn/, pine/ and vectors/, and qwk works from an installed wheel.
The wheel is built offline into a temp dir with setuptools only (no isolation, no download). The test is skipped
where no installed Python has setuptools."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
from helpers import no_wheel_builder  # noqa: E402
from k2_fixtures import make_lab  # noqa: E402

BUILD = ("import setuptools.build_meta as b, sys; print(b.build_wheel(sys.argv[1]))")


def _builder():
    for exe in (sys.executable, shutil.which("python3"), "/opt/homebrew/bin/python3", "/usr/bin/python3"):
        if exe and Path(exe).exists():
            r = subprocess.run([exe, "-c", "import setuptools.build_meta"], capture_output=True)
            if r.returncode == 0:
                return exe
    return None


@pytest.fixture(scope="module")
def wheel(tmp_path_factory):
    exe = _builder()
    if exe is None:
        no_wheel_builder()
    tmp = tmp_path_factory.mktemp("wheel")
    src = tmp / "src"
    src.mkdir()
    for name in ("pyproject.toml", "setup.py", "README.md", "LICENSE"):
        shutil.copy(ROOT / name, src / name)
    ign = shutil.ignore_patterns("__pycache__", "*.pyc")
    for d in ("quantwright", "templates", "learn", "pine", "vectors"):
        shutil.copytree(ROOT / d, src / d, ignore=ign)
    out = tmp / "out"
    out.mkdir()
    env = {**os.environ, "PIP_NO_INDEX": "1"}
    r = subprocess.run([exe, "-c", BUILD, str(out)], cwd=src, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    whl = next(out.glob("quantwright-*.whl"))
    site = tmp / "site"
    with zipfile.ZipFile(whl) as z:
        z.extractall(site)
    return whl, site


def _qwk(site, tmp, argv, stdin="", env=None):
    """qwk from the extracted wheel only, run away from the checkout, with HOME in a temp dir."""
    code = ("import sys; sys.path.insert(0, sys.argv.pop(1)); from quantwright.cli import main; "
            "sys.exit(main())")  # as the `qwk` program starts it: with its output in UTF-8
    env = env or {"PATH": os.environ["PATH"], "HOME": str(tmp), "USERPROFILE": str(tmp), "QWK_HOME": str(tmp / "qh")}
    return subprocess.run([sys.executable, "-c", code, str(site), *argv], cwd=tmp, env=env, input=stdin,
                          capture_output=True, text=True, encoding="utf-8")


def test_wheel_contains_the_kit_folders(wheel):
    whl, _ = wheel
    names = zipfile.ZipFile(whl).namelist()
    for need in ("quantwright/_kit/templates/lab/tv-training-off.md", "quantwright/_kit/learn/lab/cases.json",
                 "quantwright/_kit/learn/decide/decisions.json", "quantwright/_kit/pine/lint.py",
                 "quantwright/_kit/pine/lint-rules.json", "quantwright/_kit/templates/codex/hooks.json",
                 "quantwright/_kit/vectors/qw-rule-1/vectors.json"):
        assert need in names, need
    assert not any("/tests/" in n or "__pycache__" in n for n in names if "_kit" in n)


def test_guard_install_works_from_the_wheel(wheel, tmp_path):
    _, site = wheel
    lab = make_lab(tmp_path / "lab")
    r = _qwk(site, tmp_path, ["lab", "guard", "install", "--lab", str(lab)])
    assert r.returncode == 0, r.stderr[-1500:]
    shipped = (ROOT / "templates" / "lab" / "tv-training-off.md").read_text(encoding="utf-8").strip()
    assert shipped in r.stdout


def test_learn_works_from_the_wheel(wheel, tmp_path):
    _, site = wheel
    r = _qwk(site, tmp_path, ["learn", "decide"])
    assert r.returncode == 0, r.stderr[-1500:]
    assert "DEC-HOLDOUT" in r.stdout


def test_lint_works_from_the_wheel(wheel, tmp_path):
    _, site = wheel
    f = tmp_path / "s.pine"
    f.write_text('//@version=5\nstrategy("x")\nx = close[-1]\n', encoding="utf-8")
    r = _qwk(site, tmp_path, ["lint", str(f)])
    assert "needs the kit's pine/ folder" not in r.stderr and r.returncode in (0, 1), r.stderr[-1500:]
    assert r.stdout.strip()


# The SessionStart hooks from a built wheel, named by QW_WHEEL=<path to quantwright-*.whl>.
@pytest.fixture(scope="module")
def given_site(tmp_path_factory):
    path = os.environ.get("QW_WHEEL")
    if not path:
        pytest.skip("no wheel given: set QW_WHEEL=<built quantwright-*.whl>")
    site = tmp_path_factory.mktemp("given-wheel")
    with zipfile.ZipFile(path) as z:
        z.extractall(site)
    return site


def _hook(site, tmp, name, event, path):
    env = {"PATH": path, "HOME": str(tmp), "CLAUDE_PLUGIN_DATA": str(tmp / "data")}
    return _qwk(site, tmp, ["hook", name], stdin=json.dumps(event), env=env)


def test_hook_venv_from_the_wheel_runs_without_a_checkout(given_site, tmp_path):
    """The wheel has no pyproject.toml beside it. With no uv on PATH the hook says so; it must not crash."""
    empty = tmp_path / "nopath"
    empty.mkdir()
    r = _hook(given_site, tmp_path, "venv", {"hook_event_name": "SessionStart", "source": "startup"}, str(empty))
    assert r.returncode == 0, r.stderr[-1500:]
    assert "couldn't run" not in r.stdout + r.stderr, r.stderr[-1500:]
    assert "which wasn't found" in r.stdout + r.stderr


def test_hook_h8_from_the_wheel_in_a_lab(given_site, tmp_path):
    lab = make_lab(tmp_path / "lab")
    event = {"hook_event_name": "SessionStart", "source": "startup", "cwd": str(lab)}
    r = _hook(given_site, tmp_path, "h8", event, os.environ["PATH"])
    assert r.returncode == 0, r.stderr[-1500:]
    assert r.stdout.startswith("QuantWright lab (kit"), r.stdout[:300] + r.stderr[-500:]
