# SPDX-License-Identifier: MIT
"""The L0 path checks (release/check_kit_paths.py). Each check is shown on a small tree that fails it and one that
passes, then on the real tree, then (where git has it) on the e4ad508 tree, where each plant must fail."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import tarfile
import io
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_kit_paths", ROOT / "release" / "check_kit_paths.py")
ck = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ck)

COMMON = 'LAB_TOML = Path(".quant") / "lab.toml"\n'
LAUNCH = 'MISSING = ("{}")\n'


def tree(tmp_path, skill="Run `qwk lab init-file`. It writes `.quant/lab.toml`.\n", pkg=None, readme="", missing=""):
    (tmp_path / "skills" / "init").mkdir(parents=True)
    (tmp_path / "skills" / "init" / "SKILL.md").write_text(skill, encoding="utf-8")
    (tmp_path / "quantwright" / "lab").mkdir(parents=True)
    (tmp_path / "quantwright" / "lab" / "common.py").write_text(COMMON, encoding="utf-8")
    for rel, text in (pkg or {}).items():
        (tmp_path / "quantwright" / rel).write_text(text, encoding="utf-8")
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "qw_launch.py").write_text(LAUNCH.format(missing), encoding="utf-8")
    (tmp_path / "README.md").write_text(readme, encoding="utf-8")
    return tmp_path


# ---- N0.1 ----
def test_n01_bare_lab_toml_write_fails(tmp_path):
    t = tree(tmp_path, skill="Write `lab.toml` from the template.\n")
    [msg] = ck.check_skill_paths(t)
    assert "SKILL.md:1" in msg and ".quant/lab.toml" in msg


def test_n01_full_path_passes(tmp_path):
    assert ck.check_skill_paths(tree(tmp_path)) == []


def test_n01_unknown_quant_path_fails(tmp_path):
    t = tree(tmp_path, skill="Read `.quant/nothing.json`.\n")
    assert len(ck.check_skill_paths(t)) == 1


# ---- N0.2 ----
def test_n02_parents2_fails_and_guarded_passes(tmp_path):
    bad = 'from pathlib import Path\nKIT_ROOT = Path(__file__).resolve().parents[2]\n'
    t = tree(tmp_path, pkg={"lab/plugin_venv.py": bad})
    assert len(ck.check_no_file_relative(t)) == 1
    ok = bad + "if toml.is_file():\n    pass\n"
    (t / "quantwright" / "lab" / "plugin_venv.py").write_text(ok, encoding="utf-8")
    assert ck.check_no_file_relative(t) == []


def test_n02_inside_the_package_passes(tmp_path):
    src = ('from pathlib import Path\nA = Path(__file__).resolve().parent / "data"\n'
           'B = Path(__file__).parents[0]\nC = Path(__file__).resolve().parent.parent\n')
    t = tree(tmp_path, pkg={"top.py": src})
    # parent.parent from quantwright/top.py leaves the package; the other two stay inside
    assert [m.split(":")[1] for m in ck.check_no_file_relative(t)] == ["4"]


def test_n02_parent_chain_from_lab_fails(tmp_path):
    t = tree(tmp_path, pkg={"lab/x.py": "from pathlib import Path\nR = Path(__file__).parent.parent.parent\n"})
    assert len(ck.check_no_file_relative(t)) == 1


# ---- N0.3 ----
UNPUB = "step 2: not yet published to PyPI. Once it is: `uv tool install quantwright`."


def test_n03_launcher_line_without_the_unpublished_note_fails(tmp_path):
    t = tree(tmp_path, readme=UNPUB, missing="run `uv tool install quantwright`")
    assert len(ck.check_readme_launcher(t)) == 1


def test_n03_line_not_in_readme_fails(tmp_path):
    t = tree(tmp_path, readme="no install here", missing="run `pipx install quantwright`")
    assert any("README.md does not" in m for m in ck.check_readme_launcher(t))


def test_n03_agreeing_text_passes(tmp_path):
    t = tree(tmp_path, readme=UNPUB, missing="not yet published; once it is, run `uv tool install quantwright`")
    assert ck.check_readme_launcher(t) == []


# ---- the real tree ----
def test_real_tree_skill_paths():
    assert ck.check_skill_paths(ROOT) == []


def test_real_tree_no_file_relative_repo_reads():
    assert ck.check_no_file_relative(ROOT) == []


def test_real_tree_readme_agrees_with_launcher():
    assert ck.check_readme_launcher(ROOT) == []


# ---- must-fail: each plant on e4ad508 ----
@pytest.fixture(scope="module")
def e4ad508(tmp_path_factory):
    if not (ROOT / ".git").exists() or subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", "e4ad508"]).returncode:
        pytest.skip("commit e4ad508 is not in this checkout")
    out = tmp_path_factory.mktemp("e4ad508")
    tar = subprocess.run(["git", "-C", str(ROOT), "archive", "e4ad508", "skills", "quantwright", "hooks", "templates", "README.md"],
                         capture_output=True, check=True).stdout
    tarfile.open(fileobj=io.BytesIO(tar)).extractall(out, filter="data")
    return out


def test_old_tree_skill_md_36_bare_lab_toml(e4ad508):
    assert any("SKILL.md:36" in m for m in ck.check_skill_paths(e4ad508))


def test_old_tree_plugin_venv_parents2(e4ad508):
    assert any("plugin_venv.py:26" in m for m in ck.check_no_file_relative(e4ad508))


def test_old_tree_missing_vs_readme(e4ad508):
    assert ck.check_readme_launcher(e4ad508)
