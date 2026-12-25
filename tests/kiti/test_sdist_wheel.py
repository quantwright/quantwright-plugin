# SPDX-License-Identifier: MIT
"""The wheel `python -m build` publishes is built FROM the sdist, so the tests build it that way
(offline, setuptools only) and check what an installed kit would find.

Every runtime file is in the wheel (MANIFEST.in puts the four folders into the sdist). The engine hash `rule-freeze`
sends is the same from the wheel's files as from the checkout. `find_kit_root` takes `_kit/` first, and the checkout only
when its pyproject names this project."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import pytest
from helpers import no_wheel_builder

from quantwright import kitroot
from release import check_wheel

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if check_wheel._setuptools_python() is None:
        no_wheel_builder()
    sdist, wheel = check_wheel.build_via_sdist(tmp_path_factory.mktemp("sdist-wheel"))
    return sdist, wheel


def test_the_wheel_built_from_the_sdist_carries_every_runtime_file(built):
    sdist, wheel = built
    required = check_wheel.runtime_files(ROOT)
    assert len(required) > 80 and "templates/lab/tv-training-off.md" in required and "pine/lint.py" in required
    assert check_wheel.missing_from_wheel(zipfile.ZipFile(wheel).namelist(), required) == []
    with tarfile.open(sdist) as t:
        assert check_wheel.missing_from_sdist(t.getnames(), required) == []
    assert not any("/tests/" in n or "__pycache__" in n for n in zipfile.ZipFile(wheel).namelist() if "_kit" in n)


def test_must_fail_without_a_manifest_the_wheel_from_the_sdist_lacks_the_folders(tmp_path):
    if check_wheel._setuptools_python() is None:
        no_wheel_builder()
    sdist, wheel = check_wheel.build_via_sdist(tmp_path, manifest=False)
    missing = check_wheel.missing_from_wheel(zipfile.ZipFile(wheel).namelist(), check_wheel.runtime_files(ROOT))
    assert any(m.startswith("quantwright/_kit/templates/") for m in missing)
    assert any(m.startswith("quantwright/_kit/pine/") for m in missing)


RULES = check_wheel.leave_out(ROOT)
HOLDS = {r["path"]: r["holds"] for r in RULES if "holds" in r}


@pytest.mark.parametrize("place, of", [  # `of`: the left-out file whose text a renamed one holds; a moved one is known by its name alone
    (None, None), ("quantwright/data/flexpull.py", None), ("quantwright/FlexPull.py", None), ("recipes/seal-contract.md", None),
    ("quantwright/ibpull.py", "quantwright/flexpull.py"), ("recipes/notes.md", "docs/seal-contract.md")])
def test_a_real_build_with_a_left_out_file_moved_or_renamed_is_refused(place, of, tmp_path):
    if check_wheel._setuptools_python() is None:
        no_wheel_builder()
    skip = lambda d, names: [n for n in names if n == "__pycache__" or check_wheel.left_out(  # noqa: E731
        (Path(d) / n).relative_to(ROOT).as_posix(), RULES)]
    with tempfile.TemporaryDirectory(dir=tmp_path) as d:  # the tree and the build are gone at the end, also when this fails
        tree, dist = Path(d) / "tree", Path(d) / "dist"
        for f in ("quantwright", *check_wheel.KIT_FOLDERS):
            shutil.copytree(ROOT / f, tree / f, ignore=skip)
        for f in ("pyproject.toml", "setup.py", "MANIFEST.in", "README.md", "LICENSE", "release/leave-out.json", *check_wheel.KIT_FILES):
            (tree / f).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / f, tree / f)
        if place:
            (tree / place).write_text(f"# {HOLDS[of] if of else 'x'}\n")
        dist.mkdir()
        for f in check_wheel.build_via_sdist(Path(d) / "out", tree):
            shutil.move(f, dist)
        said = check_wheel.check_dir(dist, tree)
    assert said == ([f"must not be public (release/leave-out.json): {place}; build from the public tree"] if place else [])


def test_the_text_a_left_out_file_is_known_by_is_in_it():
    """Where that file is: the private repository. That no public file holds it is check_public_tree.py's to say."""
    assert set(HOLDS) == {"quantwright/flexpull.py", "docs/seal-contract.md"}
    assert all(text in (ROOT / f).read_text(encoding="utf-8") for f, text in HOLDS.items() if (ROOT / f).exists())


def test_the_release_workflow_runs_the_same_check_before_upload():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "python release/check_wheel.py dist/py" in text
    assert text.index("run: uv build") < text.index("release/check_wheel.py") < text.index("upload-artifact")


_HASH = ("import sys, json; sys.path.insert(0, sys.argv[1]); from quantwright import courtfreeze, kitroot; "
         "print(json.dumps([courtfreeze.kit_build(), str(kitroot.KIT_ROOT), courtfreeze.__file__]))")


def _engine(root: Path, cwd: Path):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "PYTHONPATH": ""}
    r = subprocess.run([sys.executable, "-c", _HASH, str(root)], cwd=cwd, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    return json.loads(r.stdout)


def test_the_engine_hash_is_the_same_from_the_wheel_and_from_the_checkout(built, tmp_path):
    _, wheel = built
    site = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(site)
    from_wheel, wheel_root, wheel_file = _engine(site, tmp_path)
    from_checkout, checkout_root, _ = _engine(ROOT, tmp_path)
    assert wheel_file.startswith(str(site)) and Path(wheel_root) == site / "quantwright" / "_kit"
    assert Path(checkout_root) == ROOT
    assert from_wheel == from_checkout and len(from_wheel["code_sha256"]) == 64


def test_must_fail_a_changed_file_changes_the_engine_hash(built, tmp_path):
    """The hash is of the files' contents: edit one kit file in the unpacked wheel and it moves."""
    _, wheel = built
    site = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(site)
    before = _engine(site, tmp_path)[0]["code_sha256"]
    lint = site / "quantwright" / "_kit" / "pine" / "lint.py"
    lint.write_text(lint.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert _engine(site, tmp_path)[0]["code_sha256"] != before


def _tree(base: Path, *, kit: bool, templates_beside: bool, pyproject: str | None):
    pkg = base / "quantwright"
    pkg.mkdir(parents=True)
    if kit:
        (pkg / "_kit" / "templates").mkdir(parents=True)
    if templates_beside:
        (base / "templates").mkdir()
    if pyproject is not None:
        (base / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return pkg


OURS = '[project]\nname = "quantwright"\nversion = "0.1.0"\n'
THEIRS = '[project]\nname = "someone-else"\nversion = "1.0"\n'


def test_kit_folder_wins_over_a_stray_templates_next_to_the_package(tmp_path):
    pkg = _tree(tmp_path, kit=True, templates_beside=True, pyproject=None)
    assert kitroot.find_kit_root(pkg) == pkg / "_kit"
    pkg2 = _tree(tmp_path / "two", kit=True, templates_beside=True, pyproject=OURS)  # even in a checkout that also built a wheel
    assert kitroot.find_kit_root(pkg2) == pkg2 / "_kit"


def test_the_checkout_is_used_only_if_its_pyproject_names_quantwright(tmp_path):
    ours = _tree(tmp_path / "a", kit=False, templates_beside=True, pyproject=OURS)
    assert kitroot.find_kit_root(ours) == ours.parent
    for name, py in (("b", THEIRS), ("c", None)):
        pkg = _tree(tmp_path / name, kit=False, templates_beside=True, pyproject=py)
        assert kitroot.find_kit_root(pkg) != pkg.parent       # a stray site-packages/templates never wins
    assert kitroot.find_kit_root(_tree(tmp_path / "d", kit=False, templates_beside=False, pyproject=OURS)) != tmp_path / "d"


def test_this_checkout_resolves_to_itself():
    assert kitroot.KIT_ROOT == ROOT


def test_f13_a_missing_setuptools_skips_on_a_laptop_and_fails_where_ci_is_true(monkeypatch):
    """The wheel tests may not skip in CI (GitHub Actions sets CI=true; the gate exports it): a green run proves the wheel."""
    monkeypatch.delenv("CI", raising=False)
    with pytest.raises(pytest.skip.Exception):
        no_wheel_builder()
    for off in ("", "0", "false"):
        monkeypatch.setenv("CI", off)
        with pytest.raises(pytest.skip.Exception):
            no_wheel_builder()
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception):
        no_wheel_builder()


_PATH = ("import sys, json; sys.path.insert(0, sys.argv[1]); from quantwright import cli; "
         "out = {}\n"
         "for r in sys.argv[2:]:\n"
         "    import io; o, e = io.StringIO(), io.StringIO(); c = cli.main(['path', r], cli.Deps(out=o, err=e))\n"
         "    out[r] = [c, o.getvalue().strip(), e.getvalue().strip()]\n"
         "print(json.dumps(out))")


def test_qwk_path_resolves_every_resource_a_skill_names_from_the_installed_wheel(built, tmp_path):
    """Skills name kit files as `$(qwk path X)` (no plugin folder, for Codex); each X, and each resource qwk path
    knows, resolves inside the unpacked wheel's quantwright/_kit, run away from the checkout. An unknown one is refused."""
    import re
    from quantwright import kitpath
    _, wheel = built
    site = tmp_path / "site"
    zipfile.ZipFile(wheel).extractall(site)
    named = {r for p in (ROOT / "skills").glob("*/SKILL.md")
             for r in re.findall(r"\$\(qwk path ([^)\s]+)\)", p.read_text(encoding="utf-8"))}
    assert len(named) >= 10 and "pythonpath" in named
    wanted = sorted(named | set(kitpath.RESOURCES) | {"no-such-thing", "../pyproject.toml"})
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "PYTHONPATH": ""}
    r = subprocess.run([sys.executable, "-c", _PATH, str(site), *wanted], cwd=tmp_path, env=env, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr[-1500:]
    got = json.loads(r.stdout)
    for name in wanted:
        code, out, err = got[name]
        if name in ("no-such-thing", "../pyproject.toml"):
            assert code == 2 and out == "" and "qwk path knows" in err, (name, got[name])
            continue
        assert code == 0, (name, err)
        want_root = site if name == "pythonpath" else site / "quantwright" / ("" if name == kitpath.CONTRACT else "_kit")
        assert Path(out).exists() and Path(out).resolve().is_relative_to(want_root.resolve()), (name, out)
