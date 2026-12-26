# SPDX-License-Identifier: MIT
"""When no source gives a figure, the agent may still give it
from what it knows, labelled, and never saved. The clause sits verbatim where every lab session loads it in both
clients: the last numbered rule of LAB.md (Claude Code imports LAB.md through claude-block.md) and one bullet of the
agents block (Codex gets AGENTS.md only). No existing rule moves. No fetch rules, no User-Agent advice, no "try another
source"."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLAUSE = ("If you can't get a figure from any source, you may still give it from what you know, labelled 'from memory, "
          "unchecked, may be wrong', and keep that label on anything worked out from it; never put it in a card, a saved "
          "file or anything shared. For a prop firm's rule, also say to check the firm's own page before relying on it.")
# The wording in both places
RULES_BEFORE = [  # two former rules are in the command table now
    '**Run every check the question needs; every version run through `qwk` or our server is counted.** When the user asks for a test or a search, take '
    'the stated defaults, say what you chose, and run: do not stop for a "go". Only opening hidden years waits for the user\'s yes.',
    "Give a count next to any best-of result: the best of N tries is not the same as one try.",
    "In anything shared, aggregates only: no prices and no per-trade rows from a vendor file.",
    "Never run a paid download. `qwk` asks the user to approve spend on a page the agent cannot open.",
    "When the user asks where things stand, count calls and tries from `research/graph/events.jsonl`, `qwk graph count` "
    'and `qwk lab band`, not from memory. Mark anything you did not see as "not checked".',
]
LEGAL_LINE = ("This kit tests rules and does the arithmetic. If the user asks what to trade or how much, show what their own "
              "tests say, with the number of tries, and leave the decision to them.")


def _lines(rel: str) -> list[str]:
    return (ROOT / rel).read_text(encoding="utf-8").splitlines()


def _lab_rules() -> list[str]:
    text = (ROOT / "templates/lab/LAB.md").read_text(encoding="utf-8")
    section = text.split("## Rules for the agent\n", 1)[1].split("\n## ", 1)[0]
    return [l for l in section.splitlines() if l.strip()]


def test_the_clause_is_lab_md_s_last_numbered_rule_and_no_rule_moved():
    rules = _lab_rules()
    assert rules[0] == LEGAL_LINE
    assert rules[1:] == [f"{i}. {r}" for i, r in enumerate(RULES_BEFORE, 1)] + [f"{len(RULES_BEFORE) + 1}. {CLAUSE}"]


def test_the_legal_line_stands_once_in_the_kit():
    folders = ("templates", "skills", "agents", "hooks", "docs", "quantwright")
    assert [p.relative_to(ROOT).as_posix() for d in folders for p in (ROOT / d).rglob("*") if p.suffix in (".md", ".py")
            and "leave the decision to them" in p.read_text(encoding="utf-8")] == ["templates/lab/LAB.md"]


def test_lab_md_stays_always_loaded_in_claude_code():
    assert "@.quant/LAB.md" in (ROOT / "templates/lab/claude-block.md").read_text(encoding="utf-8")


def test_the_clause_is_one_bullet_inside_the_agents_block():
    lines = _lines("templates/lab/agents-block.md")
    begin, end = lines.index("<!-- quantwright:begin -->"), lines.index("<!-- quantwright:end -->")
    assert lines.count(f"- {CLAUSE}") == 1 and begin < lines.index(f"- {CLAUSE}") < end


def test_no_fetch_rules_came_with_it():
    for rel in ("templates/lab/LAB.md", "templates/lab/agents-block.md"):
        t = " ".join((ROOT / rel).read_text(encoding="utf-8").split())
        for gone in ("User-Agent", "another source"):
            assert gone not in t, (rel, gone)
        assert len(re.findall("from memory, unchecked, may be wrong", t)) == 1, rel
