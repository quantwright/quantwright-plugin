# SPDX-License-Identifier: MIT
"""README install steps, the security contact, and the kit text."""
from __future__ import annotations

import re
from pathlib import Path

from helpers import load_json

ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_readme_gives_both_installs_as_a_customer_types_them():
    t = _read("README.md")
    assert "claude --plugin-dir" in t and "marketplace" in t
    assert "uv tool install quantwright" in t
    assert "claude plugin marketplace add quantwright/quantwright-plugin\nclaude plugin install quantwright@quantwright\n" in t
    assert not re.search(r"not (yet )?published|no public|private build|<this folder>", t, re.I)
    assert "hooks run twice" in t or "each hook runs twice" in t


def test_security_md_has_a_real_contact():
    assert re.search(r"[\w.+-]+@quantwright\.com", _read("SECURITY.md"))


def test_lab_text_sends_tradingview_exports_to_the_local_import():
    t = _read("templates/lab/LAB.md")
    assert "`qwk import tv-csv`" in t and "locally" in t and "run through `/check`" not in t


def test_pine_rule_sweeps_through_the_connector_counted():
    t = _read("templates/lab/rules/pine.md")
    assert "connector's `run_backtest`, or on the user's own data, each cell counted" in t
    assert "on the user's own data" in t.split("Grids:")[1].split("\n")[0]


def test_plugin_copy_leads_with_the_counts_not_the_grade():
    for rel in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
        d = load_json(rel)["description"]
        assert d.index("counted") < d.index("Honesty Score"), rel
    d = load_json(".claude-plugin/marketplace.json")["plugins"][0]["description"]
    assert d.index("counted") < d.index("Honesty Score")
    first = _read("README.md").split("\n")[2]
    assert "counted" in first and "Honesty Score" not in first.split("counted")[0]
