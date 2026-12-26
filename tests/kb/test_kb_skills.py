# SPDX-License-Identifier: MIT
"""37 skills became 12, five published old names stay as pointers.

What is pinned here is structure, not wording: which skills exist, who may open them, that no shipped text sends an
agent to a skill that isn't there, that every qwk command can be found from a skill, and that the skills stay short.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from quantwright import cli

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
TWELVE = {"idea", "data", "check", "my-trades", "methods", "report", "state", "learn", "combine", "prop-rules-sim",
          "tradingview-data", "init"}
OLD_NAMES = {"test-an-idea": "idea", "find-settings-honestly": "idea", "check-a-backtest": "check",
             "held-out-test": "check", "check-my-trades": "my-trades"}
GONE = {"validate", "leak-test", "plant-leak", "cost-ladder", "deflated-sharpe", "trades-needed", "ml-trial-counter",
        "debrief", "pitfalls", "strategy-card", "quant-artifacts", "idea-board", "keep", "retire", "luck-demo",
        "spec-a-rule", "self-run-honestly", "literature", "data-adapter", "data-audit", "data-starter", "import",
        "session-align", "typed-rule", "research-budget"}
# The app holds its own copy of the typed-rule vectors and checks this field, so the old name stays in them.
APP_READS = {"quantwright/typedvectors.py": ["typed-rule"], "vectors/qw-rule-1/vectors.json": ["typed-rule"]}


def _split(name: str) -> tuple[dict, str]:
    _, front, body = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8").split("---\n", 2)
    pairs = (line.split(": ", 1) for line in front.strip().splitlines())
    return {k: json.loads(v) if v.startswith('"') or v in ("true", "false") else v for k, v in pairs}, body


def test_there_are_twelve_skills_and_five_old_names():
    assert {p.name for p in SKILLS.iterdir() if p.is_dir()} == TWELVE | set(OLD_NAMES)


@pytest.mark.parametrize("name", sorted(TWELVE | set(OLD_NAMES)))
def test_the_agent_may_open_every_skill_but_init(name):
    """A skill the agent can't open is a dead end. init writes to the user's folder, so they type it."""
    front, _ = _split(name)
    codex = (SKILLS / name / "agents" / "openai.yaml").read_text(encoding="utf-8")
    by_agent = name != "init"
    assert bool(front.get("disable-model-invocation")) is not by_agent
    assert f"\n  allow_implicit_invocation: {str(by_agent).lower()}\n" in codex


@pytest.mark.parametrize("old,new", sorted(OLD_NAMES.items()))
def test_an_old_name_only_points(old, new):
    front, body = _split(old)
    assert front["description"] == f"Old name of the {new} skill." and f"`{new}`" in body and len(body.strip().splitlines()) == 1


@pytest.mark.parametrize("name", sorted(TWELVE - {"combine"}))
def test_a_skill_is_short_and_says_it_has_no_measured_gain(name):
    front, body = _split(name)
    assert len(body.splitlines()) <= 75 and len(body) <= 5000
    assert "No measured gain yet from this skill." in body.strip().splitlines()[-1]
    assert "ntested" not in front["description"] and "User-started" not in front["description"]  # the README's table says it
    assert not re.search(r"^#+ *(Never|Rules|Hard rules)\b", body, re.M)  # a limit stands where it applies, with its reason


def test_what_loads_in_every_session_stays_small():
    total = sum(len(_split(n)[0]["description"]) for n in TWELVE | set(OLD_NAMES) if n != "init")
    assert total <= 3200, total


# ---------- no dead ends ----------

SHIPPED = [ROOT / p for p in json.loads((ROOT / "release/free-manifest.json").read_text())["free_paths"]]
NAMED = re.compile(r"[/$]quantwright:([a-z0-9-]+)|\bskills/([a-z0-9-]+)/|`?\b([a-z0-9-]+)`? skill\b")


def named_skills(text: str) -> set[str]:
    return {a or b or c for a, b, c in NAMED.findall(text)}


def dead_ends() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for base in SHIPPED:
        for p in [base] if base.is_file() else sorted(base.rglob("*")):
            rel = p.relative_to(ROOT).as_posix()
            if not p.is_file() or "__pycache__" in rel or "/evals/" in rel or p.suffix in (".parquet", ".lock", ".png"):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            bad = {n for n in named_skills(text) if n in GONE or (n not in TWELVE | set(OLD_NAMES) and f"quantwright:{n}" in text)}
            if bad:
                out[rel] = sorted(bad)
    return out


def test_no_shipped_text_names_a_skill_that_is_gone():
    assert dead_ends() == APP_READS


def test_the_dead_end_check_sees_every_way_to_name_a_skill():
    assert named_skills("type `/quantwright:validate`, see skills/leak-test/SKILL.md, the `debrief` skill, (the data-adapter skill)") == {
        "validate", "leak-test", "debrief", "data-adapter"}


# ---------- every command can be found ----------

# Commands no skill needs to name, each with its reason.
UNNAMED = {
    "hook": "Claude Code and Codex start it", "vectors": "a check on the kit itself", "erase": "the user's own, in their terminal",
    "weights": "combine's", "combine": "combine's", "typed-rule": "its skill was cut", "path": "used by every skill",
    "calibration": "needs an API key and our server", "pine": "after a freeze",
    "verify-export": "after a freeze", "card-ledger": "after a freeze",
    "unseal": "a paid download's own message names it", "rerun": "errata name it", "rules": "after a freeze",
    "court": "`qwk fills court --send` does it", "sim-market": "learn's cases use sim", "settings": "init names the one setting",
}


def _commands() -> set[str]:
    p = cli._parser()
    return set(next(a for a in p._actions if getattr(a, "choices", None) and "doctor" in a.choices).choices)


def test_every_command_is_in_a_skill_or_has_a_reason_not_to_be():
    text = "\n".join(p.read_text(encoding="utf-8") for p in SKILLS.glob("*/SKILL.md"))
    missing = {c for c in _commands() if not re.search(rf"qwk {re.escape(c)}\b", text)}
    assert missing <= set(UNNAMED), sorted(missing - set(UNNAMED))
    assert set(UNNAMED) <= _commands()


def test_check_has_the_question_table():
    body = _split("check")[1]
    rows = [l for l in body.splitlines() if l.startswith("|")][2:]
    assert len(rows) >= 12 and all("qwk " in r or "card" in r for r in rows)
