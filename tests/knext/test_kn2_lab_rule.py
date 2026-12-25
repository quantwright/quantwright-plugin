# SPDX-License-Identifier: MIT
"""The core run rule lives in LAB.md, which every session in a lab loads (CLAUDE.md
imports it; AGENTS.md carries the rule for Codex), and self-run-honestly keeps judgement only: no counting procedure."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULE = "Run every check the question needs; every version run through `qwk` or our server is counted."


def _flat(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())


def test_the_rule_is_lab_md_rule_1_and_always_loaded():
    lab = _flat("templates/lab/LAB.md")
    rules = lab.split("## Rules for the agent", 1)[1].strip()
    assert f"1. **{RULE}**" in rules
    assert "`qwk run --study <idea> --trades <trades.csv> -- <your backtest command>`" in lab
    assert "give the user that line as printed" in lab
    assert "@.quant/LAB.md" in _flat("templates/lab/claude-block.md")  # Claude Code: imported into every session
    agents = _flat("templates/lab/agents-block.md")  # Codex has no import: the rule is in AGENTS.md's block itself
    assert RULE.replace(" or our server", "") in agents and "`qwk run -- <runner>`" in agents
