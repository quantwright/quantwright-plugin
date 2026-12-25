# SPDX-License-Identifier: MIT
"""A skill's text cannot change without its eval re-running. Runs on a copy of the real skills."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release"))
import check_skill_drift as drift  # noqa: E402


@pytest.fixture
def tree(tmp_path):
    shutil.copytree(ROOT / "skills", tmp_path / "skills")
    return tmp_path


def test_every_shipped_skill_matches_its_record():
    assert drift.errors(ROOT) == []


def test_every_shipped_skill_has_a_record():
    names = {p.name for p in (ROOT / "skills").iterdir() if p.is_dir()}
    assert names and all((ROOT / "skills" / n / "evals" / "record.lock").is_file() for n in names)


def test_editing_a_skill_fails_the_check(tree):
    f = tree / "skills" / "check" / "SKILL.md"
    f.write_text(f.read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8")
    errs = drift.errors(tree)
    assert errs == ["skills/check: the skill's text changed since its eval was recorded; re-run the eval and record it"]


def test_editing_the_cases_fails_the_check(tree):
    f = tree / "skills" / "learn" / "evals" / "cases.json"
    f.write_text(f.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert any("cases.json changed" in e for e in drift.errors(tree))


def test_a_skill_with_no_record_fails(tree):
    (tree / "skills" / "data" / "evals" / "record.lock").unlink()
    assert drift.errors(tree) == ["skills/data: no eval record (evals/record.lock)"]


def _result(tree: Path, name: str, **over) -> Path:
    d = {"skill": name, "skill_sha256": drift.skill_hash(tree / "skills" / name), "env_lock_sha256": "a" * 64,
         "ran_on": "2026-12-03"}
    d.update(over)
    p = tree / f"result-{name}.json"
    p.write_text(json.dumps(d), encoding="utf-8")
    return p


def test_re_recording_after_the_eval_ran_on_the_new_text_passes(tree):
    f = tree / "skills" / "check" / "SKILL.md"
    f.write_text(f.read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8")
    assert drift.errors(tree)
    drift.record(tree, "check", result_file=_result(tree, "check"))
    assert drift.errors(tree) == []
    rec = json.loads((tree / "skills" / "check" / "evals" / "record.lock").read_text())
    assert rec["lift"] == "measured" and rec["result"]["env_lock_sha256"] == "a" * 64


def test_a_result_measured_on_older_text_cannot_be_recorded(tree):
    old = _result(tree, "check")                       # measured on the text as it is now
    f = tree / "skills" / "check" / "SKILL.md"
    f.write_text(f.read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="not measured on this skill's current text"):
        drift.record(tree, "check", result_file=old)
    assert drift.errors(tree)


def test_a_result_without_an_env_lock_hash_is_refused_and_a_stored_one_without_it_fails(tree):
    with pytest.raises(SystemExit, match="env_lock_sha256"):
        drift.record(tree, "check", result_file=_result(tree, "check", env_lock_sha256=None))
    drift.record(tree, "check", result_file=_result(tree, "check"))
    p = tree / "skills" / "check" / "evals" / "record.lock"
    rec = json.loads(p.read_text())
    del rec["result"]["env_lock_sha256"]
    p.write_text(json.dumps(rec))
    assert drift.errors(tree) == ["skills/check: the recorded result carries no env_lock_sha256"]


def test_a_measured_skill_cannot_be_stamped_untested_again(tree):
    drift.record(tree, "check", result_file=_result(tree, "check"))
    with pytest.raises(SystemExit, match="holds a measured result"):
        drift.record(tree, "check", untested=True)


def test_line_endings_do_not_count_as_a_change(tree):
    f = tree / "skills" / "check" / "SKILL.md"
    f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
    assert drift.errors(tree) == []
