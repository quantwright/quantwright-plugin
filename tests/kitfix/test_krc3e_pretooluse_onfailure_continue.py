# SPDX-License-Identifier: MIT
"""Every PreToolUse command handler in hooks/hooks.json says "onFailure": "continue".
The hooks reference (https://code.claude.com/docs/en/hooks.md) says a shell-form PreToolUse command hook that fails with
onFailure unset can block the action on Windows without Git Bash; "continue" keeps the kit's fail-open promise there.
The field needs Claude Code 2.1.295 or later, so the minimum doctor checks (the README's) must stay at or above it."""
from __future__ import annotations

import json
from pathlib import Path

from quantwright import doctor

ROOT = Path(__file__).resolve().parents[2]
ONFAILURE_SINCE = (2, 1, 295)


def test_every_pretooluse_command_handler_continues_on_its_own_failure():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    handlers = [h for g in doc["hooks"]["PreToolUse"] for h in g["hooks"]]  # 5 since 18 Dec: the holdout entry went
    assert len(handlers) == 5 and all(h["type"] == "command" for h in handlers)
    assert [h["command"].split()[-1] for h in handlers if h.get("onFailure") != "continue"] == []


def test_only_pretooluse_carries_onfailure():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    assert [e for e, gs in doc["hooks"].items() if e != "PreToolUse" for g in gs for h in g["hooks"]
            if "onFailure" in h] == []


def test_doctors_claude_code_minimum_is_at_or_above_what_onfailure_needs():
    assert doctor.CLAUDE_MIN >= ONFAILURE_SINCE
    assert "2.1.328" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert ".".join(map(str, doctor.CLAUDE_MIN)) == "2.1.328"
