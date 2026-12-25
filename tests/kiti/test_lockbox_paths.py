# SPDX-License-Identifier: MIT
"""The lockbox's managed hooks call a launcher that exists, with hook ids the kit knows."""
from __future__ import annotations

import importlib.util
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _lockbox():
    spec = importlib.util.spec_from_file_location("qw_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_managed_hook_commands_point_at_files_and_hooks_that_exist():
    from quantwright.lab import hooks
    doc = _lockbox().render_claude(ROOT, "tradingview")
    commands = [h["command"] for groups in doc["hooks"].values() for g in groups for h in g["hooks"]]
    assert commands
    for c in commands:
        go, kit, py, isolated, script, hook_id = shlex.split(c)
        assert (go, Path(kit.rstrip(";"))) == ("cd", ROOT) and (py, isolated) == ("python3", "-I") and Path(script).is_file(), c
        assert Path(script).name in ("qw_launch.py", "hookrun.py")
        assert hook_id in hooks.HANDLERS, c


def test_kit_help_names_a_file_that_exists():
    text = (ROOT / "lockbox" / "quantwright-lockbox.py").read_text(encoding="utf-8")
    assert "qw-hook" not in text


def test_every_codex_prompt_rule_names_a_real_qwk_command():
    """The prompt rules ask before `qwk unseal` and `qwk rule-freeze`; a name that is no command guards nothing."""
    import tomllib

    from quantwright import cli
    doc = tomllib.loads(_lockbox().render_codex(None))
    rules = [r["pattern"] for r in doc["rules"]["prefix_rules"] if r["decision"] == "prompt"]
    sub = next(a for a in cli._parser()._actions if getattr(a, "choices", None) and "doctor" in a.choices)
    assert ["qwk", "rule-freeze"] in rules and ["qwk", "unseal"] in rules
    for r in rules:
        assert r[0] == "qwk" and r[1] in sub.choices, r
    assert "qwk freeze" not in (ROOT / "lockbox" / "quantwright-lockbox.py").read_text(encoding="utf-8")
