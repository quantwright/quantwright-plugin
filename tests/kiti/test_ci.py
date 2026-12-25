# SPDX-License-Identifier: MIT
"""Plain `pytest` collects every test folder, and CI installs the kit with its dependencies first."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_testpaths_cover_every_test_folder():
    paths = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]["testpaths"]
    for need in ("tests", "lens/tests", "pine/tests", "futures/tests"):
        assert need in paths and (ROOT / need).is_dir()


def test_ci_installs_the_package_before_pytest():
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    test_job = text.split("  validate:")[0]
    install = re.search(r'pip install (-e )?"?\.(\[[^\]]*\])?"?', test_job)
    assert install, "CI test job must install the kit itself (pip install . or -e .)"
    assert "dev" in (install.group(2) or "")
    assert test_job.index(install.group(0)) < test_job.index("pytest -q")
    assert "pip install pytest" not in test_job
