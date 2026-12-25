# SPDX-License-Identifier: MIT
"""release.yml: one build, the same files tested and uploaded, a person's approval before anything is signed or uploaded,
actions pinned to commits, and no job with more rights than it needs."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")


def jobs(text: str = RELEASE) -> dict[str, str]:
    parts = re.split(r"^  ([a-z]+):\n", text.split("\njobs:\n")[1], flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


@pytest.mark.parametrize("name", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_every_action_is_pinned_to_a_commit_and_says_which_release(name):
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    uses = re.findall(r"^\s*(?:- )?uses: (.+)$", text, re.M)
    assert uses and [u for u in uses if not re.match(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", u)] == []


def test_one_build_and_the_later_jobs_compare_what_they_got():
    j = jobs()
    assert list(j) == ["build", "gates", "test", "publish"]
    makes = re.compile(r"uv build|-m build|build_wheel|build_sdist|pip wheel|build_bundle")
    assert [n for n, t in j.items() if makes.search(t)] == ["build"] and j["build"].count("uv build ") == 1
    assert "--require-hashes" in j["build"] and "--build-constraints release/build-constraints.txt" in j["build"]
    for name in ("test", "publish"):
        assert "needs.build.outputs.sums" in j[name] and "sum -c -" in j[name], name
        assert j[name].index("sum -c -") > j[name].index("download-artifact")
    assert "--no-deps dist/py/*.whl" in j["test"] and "run_tests_from_wheel.py" in j["test"]


def test_nothing_is_signed_or_uploaded_before_the_approval_or_in_a_rehearsal():
    j = jobs()
    assert "environment: pypi" in j["publish"] and "needs: [build, gates, test]" in j["publish"]
    for action in ("attest-build-provenance", "gh-action-pypi-publish"):
        assert [n for n, t in j.items() if action in t] == ["publish"]
        assert re.search(action + r"@\S+  # \S+\n\s+if: \$\{\{ github\.event_name == 'push' \}\}", j["publish"])
    assert "required_reviewers" in j["gates"]
    assert "actions/checkout" not in j["publish"]  # no code of this repository runs with the right to publish


def test_only_the_publish_job_can_ask_for_an_identity_token():
    assert re.search(r"^permissions: \{\}$", RELEASE, re.M)
    j = jobs()
    assert [n for n, t in j.items() if "id-token" in t] == ["publish"]
    assert [n for n, t in j.items() if re.search(r": write\b", t)] == ["publish"]
    assert all("permissions:" in t for t in j.values())
    for name in ("ci", "skill-drift", "windows-hooks"):
        text = (WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8")
        assert "permissions:\n  contents: read\n" in text and ": write" not in text, name


def test_every_check_of_the_release_folder_that_can_run_alone_is_a_gate():
    for script in ("check_gates", "check_public_tree", "check_classes", "check_skill_drift", "validate_plugin", "check_kit_paths"):
        assert f"python release/{script}.py" in jobs()["gates"], script
    assert "fetch-depth: 0" in jobs()["gates"]  # evidence is dated against the files' history
    assert "continue-on-error: ${{ github.event_name == 'workflow_dispatch' }}" in jobs()["gates"]  # a pushed tag stops


def test_the_python_versions_named_are_the_ones_the_release_tests():
    p = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    named = sorted(re.findall(r"Python :: (3\.\d+)$", "\n".join(p["classifiers"]), re.M), key=lambda v: int(v[2:]))
    assert p["requires-python"] == f">={named[0]}"
    [row] = re.findall(r"^\s+python: \[(.+)\]", RELEASE, re.M)
    assert [v.strip().strip('"') for v in row.split(",")] == named
