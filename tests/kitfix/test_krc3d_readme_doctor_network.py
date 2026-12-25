# SPDX-License-Identifier: MIT
"""`qwk doctor` reads the errata list from quantwright.com (doctor.checklist -> errata.latest), and the README
says so in one line."""
from __future__ import annotations

from pathlib import Path

from quantwright import errata

ROOT = Path(__file__).resolve().parents[2]


def test_the_readme_says_doctor_fetches_the_errata_list_from_quantwright_com():
    assert errata.URL.startswith("https://quantwright.com/")
    lines = [l for l in (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
             if "`qwk doctor` fetches the errata list from quantwright.com" in l]
    assert len(lines) == 1
