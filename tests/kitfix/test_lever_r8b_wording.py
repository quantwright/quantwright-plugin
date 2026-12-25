# SPDX-License-Identifier: MIT
"""The README's Codex line doesn't say "Not yet tested inside Codex…", and
the hooks README says Codex on Windows was tested in CI with Codex 0.163.0."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODEX_LINE = "- Codex: instructions and skills; some local checks; limits are server-side.\n"
HOOKS_WORDS = ("No hook needs a POSIX shell. Claude Code hooks tested on Windows; Codex on Windows tested in CI with "
               "Codex 0.163.0. The hooks before an MCP call")
ONBOARDING_WINDOWS = ("- **Windows:** the hooks are tested in CI with Codex 0.163.0, which normally starts them in "
                      "PowerShell. If it falls back to cmd.exe, they do nothing; the two guards need a working `python3`.\n")


def test_the_readme_codex_line_is_the_short_one():
    lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines(keepends=True)
    assert CODEX_LINE in lines
    assert "Not yet tested inside Codex" not in "".join(lines)


def test_the_hooks_readme_says_codex_on_windows_was_tested_in_ci():
    text = (ROOT / "hooks" / "README.md").read_text(encoding="utf-8")
    assert HOOKS_WORDS in text and "Codex on Windows not yet tested" not in text


def test_the_codex_onboarding_windows_line_names_the_full_version():
    lines = (ROOT / "docs" / "codex-onboarding.md").read_text(encoding="utf-8").splitlines(keepends=True)
    assert ONBOARDING_WINDOWS in lines
