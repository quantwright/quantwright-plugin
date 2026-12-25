# SPDX-License-Identifier: MIT
"""release/check_learn_slugs.py refuses a learn-map lesson slug the course does not serve."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from release import check_learn_slugs as cls

ROOT = Path(__file__).resolve().parents[2]
MAP = json.loads((ROOT / "learn" / "learn-map.json").read_text(encoding="utf-8"))
NEEDED = {v["lesson"] for v in MAP["metrics"].values() if v["lesson"]}


def _course(root: Path, slugs) -> Path:
    for s in slugs:
        (root / "course" / "lessons" / s).mkdir(parents=True)
        (root / "course" / "lessons" / s / "index.html").write_text("<html></html>")
    return root / "course"


def test_a_course_with_every_lesson_passes(tmp_path):
    assert cls.missing(MAP, cls.slugs_from_dir(_course(tmp_path, NEEDED | {"kelly"}))) == []


def test_a_course_without_the_sharpe_lesson_is_refused(tmp_path):
    course = _course(tmp_path, NEEDED - {"sharpe"})
    (course / "lessons" / "sharpe").mkdir()  # a folder with no page is not a lesson
    want = [f"{k}: lesson 'sharpe' is not in the course" for k, v in MAP["metrics"].items() if v["lesson"] == "sharpe"]
    assert "sharpe: lesson 'sharpe' is not in the course" in want
    assert cls.missing(MAP, cls.slugs_from_dir(course)) == want
    assert cls.main([str(course)]) == 1


def test_a_guessed_slug_is_refused(tmp_path):
    m = json.loads(json.dumps(MAP))
    m["metrics"]["sharpe"]["lesson"] = "sharpe-ratio"
    assert cls.missing(m, cls.slugs_from_dir(_course(tmp_path, NEEDED))) == [
        "sharpe: lesson 'sharpe-ratio' is not in the course"]


def test_the_git_form_reads_the_branch_not_the_checkout(tmp_path):
    _course(tmp_path, NEEDED)
    g = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g[:3] + ["init", "-q", "-b", "l7"], check=True)
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "course"], check=True)
    subprocess.run(g + ["rm", "-q", "-r", "course/lessons/drawdown"], check=True)  # the checkout differs from the branch
    assert cls.missing(MAP, cls.slugs_from_git(tmp_path, "l7")) == []
    subprocess.run(g + ["commit", "-q", "-m", "drop"], check=True)
    assert cls.missing(MAP, cls.slugs_from_git(tmp_path, "l7")) == ["max_dd: lesson 'drawdown' is not in the course"]


def test_no_lessons_is_not_a_pass(tmp_path):
    (tmp_path / "course").mkdir()
    assert cls.main([str(tmp_path / "course")]) == 2
