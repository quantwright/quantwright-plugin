# SPDX-License-Identifier: MIT
"""Run chosen test files against the INSTALLED wheel, with the checkout's `quantwright/` out of reach.

    python release/run_tests_from_wheel.py --wheel dist/quantwright-X-py3-none-any.whl --venv /path/to/venv tests/k2/test_k2b.py ...

The wheel is already built and installed into the venv (this script builds and installs nothing). It copies the checkout
without `quantwright/` (and .git, caches) to a temp folder and runs pytest there with the venv's Python. The tests' own
`sys.path.insert(0, ROOT)` then finds nothing at the copy, so `import quantwright` can only come from the wheel.
The tests named in release/tests-on-source.txt read or build the source, so they run in the checkout afterwards.
Before running it checks that the venv's quantwright is the wheel's version and sits under the venv, not the checkout.
Standard library only. Exit code is pytest's (the first that isn't 0); 2 when a check before the run fails.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = ("quantwright", ".git", "__pycache__", ".pytest_cache", "node_modules", "dist", "build", "*.egg-info")


def copy_checkout(src: Path, dst: Path) -> None:
    """The checkout without `quantwright/` at its top (a `quantwright/` deeper down, e.g. in tests/, is kept)."""
    for item in src.iterdir():
        if item.name in SKIP or item.name.endswith(".egg-info"):
            continue
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
        else:
            shutil.copy2(item, target)


def wheel_version(wheel: Path) -> str:
    m = re.match(r"quantwright-([^-]+)-", wheel.name)
    if not m:
        raise ValueError(f"not a quantwright wheel: {wheel.name}")
    return m.group(1)


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def child_env(env: dict) -> dict:
    """The environment pytest runs in: no PYTHONPATH (it would put a checkout on the path), and the flag the tests may read."""
    out = {k: v for k, v in env.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    out["QW_TEST_INSTALLED"] = "1"
    return out


def on_source(tests: list[str], listed: str) -> list[str]:
    """The listed test ids that belong to the tests asked for."""
    ids = [x.strip() for x in listed.splitlines() if x.strip() and not x.startswith("#")]
    return [i for i in ids if any(i == t or i.startswith((t.rstrip("/") + "/", t + "::")) for t in tests)]


def installed_check(py: Path, cwd: Path, venv: Path, version: str, env: dict) -> str | None:
    """None when the venv's quantwright is the wheel's version and lives under the venv; else one line saying why."""
    code = ("import importlib.metadata as m, quantwright; print(m.version('quantwright')); print(quantwright.__file__)")
    r = subprocess.run([str(py), "-I", "-c", code], cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        return f"the venv cannot import quantwright: {r.stderr.strip().splitlines()[-1:] or r.returncode}"
    ver, where = r.stdout.split("\n")[:2]
    if ver != version:
        return f"the venv has quantwright {ver}, the wheel is {version}"
    if venv.resolve() not in Path(where).resolve().parents:
        return f"quantwright is imported from {where}, not from the venv"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--wheel", required=True, type=Path)
    ap.add_argument("--venv", required=True, type=Path)
    ap.add_argument("tests", nargs="+", help="test files, relative to the checkout")
    a = ap.parse_args(argv)
    py = venv_python(a.venv)
    if not a.wheel.is_file() or not py.is_file():
        print(f"missing wheel {a.wheel} or venv python {py}", file=sys.stderr)
        return 2
    env = child_env(dict(os.environ)) | {"QW_WHEEL": str(a.wheel.resolve())}  # tests/kiti/test_wheel.py unpacks this very file
    with tempfile.TemporaryDirectory(prefix="qw-from-wheel-") as tmp:
        work = Path(tmp)
        copy_checkout(ROOT, work)
        problem = installed_check(py, work, a.venv, wheel_version(a.wheel), env)
        if problem:
            print(problem, file=sys.stderr)
            return 2
        source = on_source(a.tests, (ROOT / "release" / "tests-on-source.txt").read_text(encoding="utf-8"))
        pytest = [str(py), "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        code = subprocess.run([*pytest, *(f"--deselect={i}" for i in source), *a.tests], cwd=work, env=env).returncode
    if source:
        print(f"{len(source)} of release/tests-on-source.txt, in the checkout:", flush=True)
        there = subprocess.run([*pytest, *source], cwd=ROOT, env={**env, "PYTHONPATH": str(ROOT)}).returncode
        code = code or there
    return code


if __name__ == "__main__":
    sys.exit(main())
