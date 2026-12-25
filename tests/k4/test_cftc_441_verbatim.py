# SPDX-License-Identifier: MIT
"""The 4.41 statement qwk prints equals the packaged verbatim copy of 17 CFR 4.41(b)(1)(i)."""
from pathlib import Path

from quantwright.artifact import CFTC_441

DATA = Path(__file__).resolve().parents[2] / "quantwright" / "data" / "cfr-17-4.41-b1i.txt"


def test_statement_is_the_regulation_verbatim():
    assert CFTC_441 == DATA.read_text(encoding="utf-8").strip()
    assert CFTC_441.startswith("These results are based on simulated or hypothetical performance results")
