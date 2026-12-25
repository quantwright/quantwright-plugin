# SPDX-License-Identifier: MIT
"""Inside a `codex exec` turn, `qwk lab codex-hook install` crashed with a PermissionError traceback, because
Codex's workspace-write sandbox keeps the project's `.codex` folder read-only. It now exits 1 with one sentence that
gives the line to type in the user's own terminal, and writes nothing. The Codex steps in the README, the onboarding
doc, the init skill and `qwk lab init --plan` give the same order."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))

from k2_fixtures import make_lab  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402
from quantwright.lab import initlab  # noqa: E402

needs_posix_modes = pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX modes and a non-root user")


def _install(lab: Path, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), *args], out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def _sorted_tree(p: Path) -> list[str]:
    return sorted(str(x.relative_to(p)) for x in p.rglob("*"))


@needs_posix_modes
@pytest.mark.parametrize("args", [("--server", "tradingview"), ("--no-tradingview",)])
@pytest.mark.parametrize("where", ["lab", "codex"])  # the lab folder read-only (no .codex yet), or .codex read-only
def test_a_read_only_codex_folder_gives_one_sentence_and_writes_nothing(tmp_path, args, where):
    lab = make_lab(tmp_path / "lab")
    if where == "codex":
        (lab / ".codex").mkdir()
    locked = lab if where == "lab" else lab / ".codex"
    before = _sorted_tree(lab)
    locked.chmod(0o555)
    try:
        code, out, err = _install(lab, *args)
    finally:
        locked.chmod(0o755)
    assert code == 1 and out == ""
    assert err.strip() == (
        "Couldn't write .codex/hooks.json here: Codex's sandbox keeps the project's .codex folder read-only. "
        f"Type this in your own terminal, in this folder: qwk lab codex-hook install {' '.join(args)}. "
        "Nothing was written.")
    assert _sorted_tree(lab) == before


def test_the_codex_steps_read_in_the_order_the_code_needs():
    """codex-hook install needs the lab (`.quant/lab.toml`, from init), and `/hooks` can only trust a file that
    exists, so: install qwk, trust the folder, `$quantwright:init`, the codex-hook line in your own terminal,
    then `/hooks` in a new Codex session. (The README's order: test_krc3a_readme_codex_install.py.)"""
    onboarding = (ROOT / "docs" / "codex-onboarding.md").read_text(encoding="utf-8")
    skill = (ROOT / "skills" / "init" / "SKILL.md").read_text(encoding="utf-8")
    plan = initlab.CODEX_STEPS
    for text, steps in [
        (onboarding, ["answer yes when Codex asks whether to trust this folder", "`$quantwright:init`",
                      "`qwk lab codex-hook install --server <name>`", "in your own terminal",
                      "Codex's sandbox can't write the project's `.codex` folder", "Start Codex again",
                      "Type `/hooks`"]),
        (skill, ["**Codex, on a yes.**", "`qwk lab codex-hook install --server <name>`",
                 "Codex's own sandbox can't write that folder", "in their own terminal",
                 "type `/hooks` and trust the QuantWright entry"]),
        (plan, ["qwk lab codex-hook install --server <name>", "in your own terminal",
                "Codex's sandbox can't write the project's .codex folder", "start Codex again",
                "type /hooks and trust the QuantWright entry"]),
    ]:
        at = 0
        for x in steps:  # each one after the one before it
            at = text.find(x, at)
            assert at != -1, x


def test_the_plan_names_the_codex_steps_only_when_codex_is_there(tmp_path, monkeypatch):
    lab = make_lab(tmp_path / "lab")
    monkeypatch.setattr(initlab.shutil, "which", lambda name: None)
    assert initlab.CODEX_STEPS not in initlab.plan_text(lab, home=tmp_path)
    (lab / ".codex").mkdir()
    assert f"Codex: present. {initlab.CODEX_STEPS}" in initlab.plan_text(lab, home=tmp_path)
