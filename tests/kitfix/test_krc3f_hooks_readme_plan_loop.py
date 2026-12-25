# SPDX-License-Identifier: MIT
"""hooks/README.md says what users see from h13. Its `^ExitPlanMode$`
matcher makes `/plan` enter plan mode instead of opening its sidebar (hooks reference, "/plan opens a sidebar")."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _row(name):
    [row] = [l for l in (ROOT / "hooks" / "README.md").read_text(encoding="utf-8").splitlines()
             if l.startswith(f"| `{name}` |")]
    return row


def test_the_h13_row_says_plan_enters_plan_mode_instead_of_its_sidebar():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert [g["matcher"] for g in doc["hooks"]["PostToolUse"] if any(h["command"].endswith(" h13") for h in g["hooks"])] \
        == ["^ExitPlanMode$"]
    assert "`/plan` enters plan mode instead of opening its sidebar" in _row("h13")
