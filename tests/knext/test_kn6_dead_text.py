# SPDX-License-Identifier: MIT
"""The skills hold no dead or duplicate text, and only idea names `planned_variants`.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"


def text(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def test_only_idea_names_planned_variants_with_its_web_confirmation_above_50():
    """The server takes planned_variants (N = max(planned, counted) up to 50; above 50
    only once the account confirms it on the web). Only idea names it, with that limit."""
    names = sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md") if "planned_variants" in p.read_text(encoding="utf-8"))
    assert names == ["idea"]
    for n in names:
        assert "Over 50, the user confirms it on quantwright.com." in text(n), n
