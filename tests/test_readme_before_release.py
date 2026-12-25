# SPDX-License-Identifier: MIT
"""What the README must say before a release: that the package is published, and which Codex version was tested."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import check_gates  # noqa: E402


def test_the_readme_must_say_published(tmp_path):
    (tmp_path / "README.md").write_text("**Status:** local, private build. ... the PyPI package is not published, so ...")
    assert check_gates.readme_unpublished(tmp_path) == ["readme_says_unpublished"]
    (tmp_path / "README.md").write_text("Install: `uv tool install quantwright`.")
    assert check_gates.readme_unpublished(tmp_path) == []


def test_the_readme_must_name_a_tested_codex_version(tmp_path):
    # The README check became the codex_evidence gate (tests/l6/test_l6_codex_evidence.py has its three cases)
    ev = tmp_path / "evidence"
    ev.mkdir()
    (ev / "codex-b67.md").write_text("`codex --version`: `codex-cli 0.99`")
    (tmp_path / "README.md").write_text("- Codex: ... Not yet tested inside Codex: the Codex hook and skill policy run in CI ...")
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:readme_names_no_codex_version"]
    (tmp_path / "README.md").write_text("- Codex: tested inside Codex 0.99 (QW_CODEX_EXEC=1).")  # named, and the file holds no result
    assert check_gates.codex_evidence(ev, tmp_path) == ["codex_evidence:no_passing_run_on_this_kit"]
