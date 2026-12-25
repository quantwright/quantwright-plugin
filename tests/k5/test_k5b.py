# SPDX-License-Identifier: MIT
import re

import pytest

from helpers_k5 import ROOT

COPY_CHECKED = ["validation", "options", "how-this-can-be-fooled", "why-live-differs"]
PAGES = sorted(p.stem for p in (ROOT / "pitfalls").glob("*.md"))
@pytest.mark.parametrize("page", PAGES)
def test_at_1b_221_pitfall_page_is_listed_and_exists(page):
    assert (ROOT / "pitfalls" / f"{page}.md").read_text().strip()
    assert f"`{page}`" in (ROOT / "skills/methods/SKILL.md").read_text()
    # families.md says each page has an eval case (its text is the app's too, so the cases follow the text)
    assert any(page in p.read_text() for p in (ROOT / "skills").glob("*/evals/cases.json"))


# Banned copy words and banned forecast phrases. "could be chance" and "by chance alone"
# pass; so do "probabilistic Sharpe" and "probability of backtest overfitting". The withdrawn forward-verdict speed
# claims ("decide in 2–4 weeks", "16 trades", "67 trades") never come back.
BANNED_WORDS = re.compile(r"verified safe|\bsecure\b|certified|tamper-proof|\bedge\b|profitable|guaranteed|pass probability"
                          r"|chance of passing|odds of passing|your chances|will you pass|helps you pass"
                          r"|probability of passing|decide in 2\s*[–-]\s*4 weeks|\b16 trades\b|\b67 trades\b", re.I)


def test_at_1b_221_the_pages_use_no_banned_word():
    for page in COPY_CHECKED:
        t = (ROOT / "pitfalls" / f"{page}.md").read_text()
        assert not BANNED_WORDS.search(t), (page, BANNED_WORDS.search(t).group(0))
    for ok in ("could be chance", "by chance alone", "probability of backtest overfitting"):
        assert not BANNED_WORDS.search(ok), ok


def test_at_1b_221_the_banned_word_check_catches_each_phrase():
    for bad in ("an edge", "Secure", "your chances are good", "odds of passing", "pass probability", "verified safe"):
        assert BANNED_WORDS.search(bad), bad


FIXTURE_SKILL = """---
name: forward-check
description: Checks a frozen rule on new data.
---
Run the frozen rule forward. {claim}
"""


@pytest.mark.parametrize("claim", ["You can decide in 2–4 weeks whether it holds up.",
                                   "Decide in 2-4 weeks.", "After 16 trades you will know.",
                                   "67 trades are enough for a verdict."])
def test_06_s6_a_fixture_skill_with_a_withdrawn_speed_claim_fails_the_banned_word_check(claim):
    assert BANNED_WORDS.search(FIXTURE_SKILL.format(claim=claim))
    assert not BANNED_WORDS.search(FIXTURE_SKILL.format(claim="An honest verdict takes months; 116 trades so far."))


def test_at_1b_221_copy_lines_present():
    t = (ROOT / "pitfalls/how-this-can-be-fooled.md").read_text()
    assert "No record link = not ours" in t
    # the same wording as the app's page; the old line is gone
    assert ("A card or chart with no link back to a record we hold did not come from our records: treat it as the "
            "sender's own claim. A record link shows what we recorded and when. It does not show that the result "
            "will hold up. Anyone can edit an image or a page.") in t
    assert "vouch" not in t
    assert "Only the server's count is a count we hold" in t
    assert (ROOT / "pitfalls/why-live-differs.md").read_text().count("\n1.") == 1


def test_leak_fixture_catches_the_plant():
    from quantwright import sim
    ok, text = sim.leak_check()
    assert ok, text


def test_options_page_has_contract_shape():
    assert "available_at" in (ROOT / "pitfalls/options.md").read_text()
