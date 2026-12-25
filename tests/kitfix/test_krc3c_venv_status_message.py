# SPDX-License-Identifier: MIT
"""The first session start waits (about 20 s in our tests on a fast connection) while the venv hook builds qwk's Python environment. Claude Code
reads a hook's stdout (and so its systemMessage) only when the hook exits; the one thing it shows while a hook runs is
the entry's `statusMessage` spinner line (hooks reference, common fields). That line is fixed per entry, so it is
worded to be true on every start, and only the venv entry carries one. Codex runs no plugin SessionStart hook."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINE = "QuantWright: checking its Python environment (the first time, setting it up takes about 20 s)"


def _handlers():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for event, groups in doc["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                yield event, h


def test_the_venv_entry_shows_the_line_while_it_runs():
    [venv] = [h for e, h in _handlers() if e == "SessionStart" and h["command"].endswith(" venv")]
    assert venv["statusMessage"] == LINE


def test_no_other_entry_carries_a_status_message():
    assert [h["command"].split()[-1] for e, h in _handlers()
            if "statusMessage" in h and not (e == "SessionStart" and h["command"].endswith(" venv"))] == []


def test_codex_gets_no_plugin_hooks():
    assert json.loads((ROOT / "hooks" / "codex.json").read_text(encoding="utf-8"))["hooks"] == {}
