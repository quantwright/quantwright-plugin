# SPDX-License-Identifier: MIT
"""The kit brings no stock or ETF prices. The user brings their own file
(`qwk data add`) or uses Alpaca on their own key; nothing in the data skill implies the kit or QuantWright
hands out equity or ETF prices for local use. Every `qwk data` command it names exists in the real CLI."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from quantwright import cli

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "data" / "SKILL.md"
def _data_commands() -> set[str]:
    sub = next(a for a in cli._parser()._actions if isinstance(a, argparse._SubParsersAction))
    data = sub.choices["data"]
    return set(next(a for a in data._actions if isinstance(a, argparse._SubParsersAction)).choices)


def test_every_qwk_data_command_it_names_exists():
    named = set(re.findall(r"qwk data ([a-z-]+)", SKILL.read_text(encoding="utf-8")))
    assert named and named <= _data_commands(), named - _data_commands()
    assert "import" not in _data_commands()  # the own-file route is `qwk data add`, not a `qwk data import`


def test_nothing_says_the_kit_hands_out_equity_prices():
    text = " ".join(SKILL.read_text(encoding="utf-8").split()).lower()
    assert not re.search(r"\b(?:stock|etf|equity) (?:prices|bars) (?:from|via|on) (?:quantwright|our server|the kit)", text)
