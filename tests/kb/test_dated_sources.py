# SPDX-License-Identifier: MIT
"""Firm news rules are dated. The output says so, and the release checklist names the re-read."""
from pathlib import Path

from quantwright import newswindow

ROOT = Path(__file__).resolve().parents[2]


def test_a_firm_window_carries_its_read_date_and_the_check_line():
    w = newswindow.firm_window(newswindow.BUNDLED_FIRMS, "Example Firm A", "Standard", "funded")
    assert w["as_of"] == "2026-12-06"
    assert w["note"] == "Firm rules as of 6 Dec 2026; check your firm's current rules."


def test_the_release_checklist_names_the_firm_rules_re_read():
    text = (ROOT / "release" / "DATED-SOURCES.md").read_text(encoding="utf-8")
    assert "firm_news_rules.csv" in text and "Re-read each firm's own page" in text
    assert len(newswindow.served_firm_rules()) == 9  # the checklist says 9; change both together
