# SPDX-License-Identifier: MIT
"""The user's own costs, not the server's defaults.
No skill says to run at the server's default costs, and idea gives the usd_per_order form of a fee per order."""
from __future__ import annotations

from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"
PER_ORDER = ('a fee per order is `costs: [{side: "commission", amount: <fee>, unit: "usd_per_order", '
             'basis: "per_side"}]`')


def _t(name: str) -> str:
    return " ".join((SKILLS / name / "SKILL.md").read_text(encoding="utf-8").split())


def test_no_skill_says_to_run_at_the_server_default_costs():
    bad = [p.parent.name for p in sorted(SKILLS.glob("*/SKILL.md")) if "at the server's default costs" in _t(p.parent.name)]
    assert bad == []


def test_idea_names_the_per_order_fee_form():
    assert PER_ORDER[0].upper() + PER_ORDER[1:] in _t("idea")
