# SPDX-License-Identifier: MIT
"""The README gives Codex's install lines in a section of their own (an install on Codex once failed
only because they were missing). The `qwk` lines in it are run as written by
tests/l0/test_doc_command_lines.py; this pins the Codex lines and their order. The order the code needs (qwk,
trust the folder, init, the codex-hook line typed in the user's own terminal, then /hooks in a new Codex session)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _section(name: str) -> str:
    t = (ROOT / "README.md").read_text(encoding="utf-8")
    return t[t.index(f"## {name}\n"):t.index("\n## ", t.index(f"## {name}\n") + 1)]


def test_the_codex_section_gives_the_lines_in_the_order_the_code_needs():
    s, at = _section("Codex"), 0
    for x in ["`codex plugin marketplace add quantwright/quantwright-plugin`", "`codex plugin add quantwright@quantwright`",
              "`uv tool install quantwright`", "trust the folder when Codex asks", "`$quantwright:init`",
              "In your own terminal", "`qwk lab codex-hook install --server <name>`",
              "`qwk lab codex-hook install --no-tradingview`", "Codex's sandbox can't write that file", "Start Codex again",
              "type `/hooks` and trust the QuantWright entry"]:  # each one after the one before it
        at = s.find(x, at)
        assert at != -1, x


def test_the_person_facing_install_lines_carry_no_json_flag():
    assert "--json" not in _section("Install") + _section("Codex")
