# SPDX-License-Identifier: MIT
"""The debrief's texts and the lab's .gitignore.

The code wins: the debrief's empty-state texts say what quantwright/statement/debrief.py does (a band drawn from at
least 30 of the user's own trades), so the file the skill reads and the code never drift apart again.
The lab's .gitignore block keeps `.quant/state/` (qwk run's count, the last debrief) out of the user's repo."""
from __future__ import annotations

import json
from pathlib import Path

from quantwright.statement import debrief as sd

ROOT = Path(__file__).resolve().parents[2]


def test_the_debrief_texts_file_says_what_the_code_does():
    texts = json.loads((ROOT / "debrief" / "empty-states.json").read_text(encoding="utf-8"))
    assert texts["band_label"] == sd.BAND_LABEL == "a band you set or we drew from your own trades: not a verdict"
    assert texts["no_band"] == sd.NO_BAND_TEXT and "validate" not in texts["no_band"]
    assert texts["one_statement"] == sd.ONE_WEEK_TEXT


def test_the_lab_gitignore_block_keeps_quant_state_out():
    block = (ROOT / "templates" / "lab" / "gitignore-block.txt").read_text(encoding="utf-8").splitlines()
    assert ".quant/state/" in block[block.index("# quantwright:begin"):block.index("# quantwright:end")]
