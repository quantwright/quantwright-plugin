# SPDX-License-Identifier: MIT
"""The learning output style sits in the plugin's output-styles/ folder, where Claude Code finds it."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_quant_learn_is_in_output_styles():
    text = (ROOT / "output-styles" / "quant-learn.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: quant-learn\n")
    assert not (ROOT / "learn" / "output-style").exists()
