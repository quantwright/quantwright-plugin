# SPDX-License-Identifier: MIT
"""Kit release: every dependency has a lower and an upper bound, uv.lock holds every one of them with hashes inside
those bounds, and the build tool is pinned with a hash."""
from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SPEC = re.compile(r"^([A-Za-z0-9_.-]+)>=([0-9][0-9.]*),<([0-9][0-9.]*)$")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def ver(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in text.split("."))


def specs() -> list[str]:
    p = PROJECT["project"]
    return p["dependencies"] + [s for group in p["optional-dependencies"].values() for s in group]


def test_every_dependency_has_a_lower_and_an_upper_bound():
    assert [s for s in specs() if not SPEC.match(s)] == []


def test_the_lock_holds_every_dependency_inside_its_bounds():
    locked: dict[str, list[str]] = {}
    for pkg in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]:
        locked.setdefault(norm(pkg["name"]), []).append(pkg["version"])
    for spec in specs():
        name, low, high = SPEC.match(spec).groups()
        assert locked.get(norm(name)), f"{name} is not in uv.lock"
        for v in locked[norm(name)]:
            assert ver(low) <= ver(v) < ver(high), f"{name} {v} is outside {low} to {high}"


def test_every_locked_file_has_a_hash():
    for pkg in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]:
        if norm(pkg["name"]) == "quantwright":
            continue
        assert pkg["source"] == {"registry": "https://pypi.org/simple"}, pkg["name"]
        files = pkg.get("wheels", []) + ([pkg["sdist"]] if "sdist" in pkg else [])
        assert files and all(re.fullmatch(r"sha256:[0-9a-f]{64}", f["hash"]) for f in files), pkg["name"]


def test_the_lock_is_current_for_pyproject():
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed here")
    r = subprocess.run([uv, "lock", "--check", "--offline"], cwd=ROOT, capture_output=True, text=True)
    if r.returncode and "network" in r.stderr.lower() + r.stdout.lower():
        pytest.skip("uv's cache lacks the index pages, and this test uses no network")
    assert r.returncode == 0, r.stderr[-500:]


def test_the_build_tool_is_bounded_for_users_and_pinned_with_a_hash_for_the_release():
    [req] = PROJECT["build-system"]["requires"]
    name, low, high = SPEC.match(req).groups()
    # 77 is the first setuptools that reads `license = "MIT"`
    assert name == "setuptools" and ver(low) >= (77,)
    text = (ROOT / "release" / "build-constraints.txt").read_text(encoding="utf-8")
    [pin] = re.findall(r"^setuptools==([0-9.]+) \\$", text, re.M)
    assert ver(low) <= ver(pin) < ver(high) and len(re.findall(r"--hash=sha256:[0-9a-f]{64}", text)) == 2
