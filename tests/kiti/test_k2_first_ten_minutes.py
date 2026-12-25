# SPDX-License-Identifier: MIT
"""The first ten minutes. Setup is /quantwright:init, one freeze walkthrough names the API key,
the install line is gated until PyPI exists, and the debrief count is described as local only."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_K2_readme_says_setup_is_init_inside_claude_code():
    assert "`/quantwright:init`" in read("README.md").split("## Install")[0] + read("README.md").split("## Install")[1][:3000]
    assert "inside Claude Code" in read("README.md")


def test_K2_no_shipped_text_says_the_package_is_not_published():
    for rel in ("README.md", "hooks/README.md", "hooks/qw_launch.py"):
        t = read(rel)
        assert "uv tool install quantwright" in t and "published" not in t.lower(), rel


def test_K2_a_freeze_walkthrough_names_the_key_and_is_linked():
    w = read("docs/freeze-a-rule.md")
    assert "QUANTWRIGHT_API_KEY" in w and "API keys" in w and "qwk rule-freeze" in w
    assert "docs/freeze-a-rule.md" in read("README.md")


def test_K2_the_debrief_text_does_not_say_the_kit_sends_a_count():
    for rel in ("README.md", "templates/lab/debrief-count-question.md", "skills/my-trades/SKILL.md", "skills/init/SKILL.md"):
        t = read(rel).lower()
        assert "sends one count" not in t and "send quantwright one count" not in t, rel
        assert "constant-body call" not in t, rel


def test_K2_init_does_not_tell_the_agent_to_run_debrief_count_on():
    t = read("skills/init/SKILL.md")
    assert "the user turns it on with `qwk settings debrief-count on` in their own terminal" in t
