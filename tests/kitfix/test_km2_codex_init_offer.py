# SPDX-License-Identifier: MIT
"""The README names init in both forms: Codex's `$quantwright:init` beside Claude Code's `/quantwright:init`."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_readme_gives_the_codex_setup_beside_claude_codes():
    head = (ROOT / "README.md").read_text(encoding="utf-8").split("## What you need")[0]
    assert "`/quantwright:init`" in head and "`$quantwright:init`" in head
    assert set(re.findall(r"github\.com/[\w./-]+", head)) == {"github.com/quantwright/quantwright-plugin"}
