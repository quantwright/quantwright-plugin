# SPDX-License-Identifier: MIT
"""The hooks' own lines name Codex's `$quantwright:init` wherever they name Claude
Code's `/quantwright:init` (h8 also runs on Codex, through hookrun.py --codex)."""
from __future__ import annotations

from pathlib import Path

from quantwright.lab import hooks

ROOT = Path(__file__).resolve().parents[2]


def test_every_hook_line_that_names_init_names_codexs_form_beside_it():
    src = (ROOT / "quantwright" / "lab" / "hooks.py").read_text(encoding="utf-8")
    assert src.count("/quantwright:init") == src.count("($quantwright:init in Codex)") == 3
    assert "Run /quantwright:init \"\n                     \"($quantwright:init in Codex) to see what changed." in src
    for line in (hooks.OFFER, hooks.LAB_MISSING):
        assert "/quantwright:init ($quantwright:init in Codex)" in line
