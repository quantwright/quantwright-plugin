# SPDX-License-Identifier: MIT
"""Every live user-facing place that tells the user to run `/quantwright:init` names Codex's
`$quantwright:init` beside it. The sweep below reads every tracked
file outside tests/ and dated documents; the few it leaves are listed in LEFT, each with its reason."""
from __future__ import annotations

import subprocess
from pathlib import Path

from quantwright.lab import cli as lab_cli
from quantwright.lab import guard

ROOT = Path(__file__).resolve().parents[2]
BOTH = "/quantwright:init ($quantwright:init in Codex)"
LEFT = {
    "quantwright/lab/initlab.py": "a code docstring naming the skill, not a line a user reads",
    "skills/init/SKILL.md:7": "the skill's own heading; every skill is headed by its Claude Code name",
    "skills/idea/evals/cases.json": "an eval case run in Claude Code",
    "skills/init/evals/cases.json": "eval cases run in Claude Code (their turns type the command)",
    "templates/lab/LAB.md": "says which skill wrote the file; changing the template shows every lab an update",
}


def test_the_no_lab_lines_name_both_forms():
    where = "No lab here: type /quantwright:init in Claude Code ($quantwright:init in Codex) first."
    assert lab_cli.NOT_A_LAB == where
    assert guard.NO_LAB == where + " Nothing was written."


def test_the_hooks_readme_h8_row_names_both_forms():
    [row] = [l for l in (ROOT / "hooks" / "README.md").read_text(encoding="utf-8").splitlines()
             if l.startswith("| `h8` |")]
    assert "it offers `/quantwright:init` (`$quantwright:init` in Codex) once per folder" in row


def test_no_live_line_names_init_without_the_codex_form():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    bare = []
    for f in files:
        if f.startswith(("tests/", "release/evidence/")) or (f.startswith("docs/") and f != "docs/codex-onboarding.md") \
                or f.endswith("-SCOPE.md"):
            continue
        try:
            lines = (ROOT / f).read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
        for i, l in enumerate(lines):
            near = l + (lines[i + 1] if i + 1 < len(lines) else "")
            if "/quantwright:init" in l and "$quantwright:init" not in near \
                    and f not in LEFT and f"{f}:{i + 1}" not in LEFT:
                bare.append(f"{f}:{i + 1}")
    assert bare == []
