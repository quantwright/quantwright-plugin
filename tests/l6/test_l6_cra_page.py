# SPDX-License-Identifier: MIT
"""Every SECURITY.md links the CRA reporting page, https://quantwright.com/security, and
states the ENISA reporting steps and their deadlines.

The page itself is the app's, and the page text names the subscriber extras, which the free kit names only in its
README, so the kit carries no copy of it. That the link resolves, and the extras checkout refusal, are the
app's half."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE_URL = "https://quantwright.com/security"
STEPS = ("Cyber Resilience Act (Article 14)", "NCSC-FI and ENISA", "within 24 hours", "within 72 hours",
         "within 14 days after a fix is available", "tell affected users")


def cra_errors(root: Path) -> list[str]:
    files = sorted(p for p in root.rglob("SECURITY.md") if ".git" not in p.parts)
    if not files:
        return ["no SECURITY.md"]
    errs = []
    for s in files:
        rel = s.relative_to(root).as_posix()
        text = s.read_text(encoding="utf-8")
        if PAGE_URL not in text:
            errs.append(f"{rel}: does not link {PAGE_URL}")
        errs += [f"{rel}: lacks '{w}'" for w in STEPS if w not in text]
    return errs


def test_at_1b_254_security_md_links_the_cra_page_and_states_the_enisa_steps_and_deadlines():
    assert cra_errors(ROOT) == []


def test_at_1b_254_must_fail_the_old_todo_security_md(tmp_path):
    (tmp_path / "SECURITY.md").write_text("# Security policy\n\nEmail support@quantwright.com, or use the form at "
                                          "https://quantwright.com/support.\n\n"
                                          "<!-- TODO(D109): add the CRA Art. 14 reporting steps. -->\n")
    errs = cra_errors(tmp_path)
    assert errs[0] == f"SECURITY.md: does not link {PAGE_URL}" and "SECURITY.md: lacks 'within 72 hours'" in errs


def test_at_1b_254_must_fail_a_paragraph_without_the_72_hour_notification(tmp_path):
    p = tmp_path / "SECURITY.md"
    p.write_text((ROOT / "SECURITY.md").read_text(encoding="utf-8").replace("within 72 hours", "soon"))
    assert cra_errors(tmp_path) == ["SECURITY.md: lacks 'within 72 hours'"]


def test_at_1b_254_must_fail_a_second_security_md_that_does_not_link_it(tmp_path):
    shutil.copy(ROOT / "SECURITY.md", tmp_path / "SECURITY.md")
    (tmp_path / "lens").mkdir()
    (tmp_path / "lens" / "SECURITY.md").write_text("# Security\n\nSee the main repository.\n")
    assert f"lens/SECURITY.md: does not link {PAGE_URL}" in cra_errors(tmp_path)


@pytest.mark.skip(reason="the page at https://quantwright.com/security is the app's; that it resolves with the ENISA steps "
                         "is tested there")
def test_at_1b_254_the_linked_page_resolves_with_the_enisa_steps():
    raise AssertionError("app half")
