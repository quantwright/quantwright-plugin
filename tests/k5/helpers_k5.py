# SPDX-License-Identifier: MIT
"""Helpers for the skill tests: skill parsing and the template runner."""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "templates" / "artifact"))
import join as join_mod  # noqa: E402

FIX = ROOT / "templates" / "artifact" / "fixtures"
TEMPLATE = ROOT / "templates" / "artifact" / "tear-sheet.html"


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, f"{path}: no frontmatter"
    out = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        v = v.strip()
        out[k.strip()] = json.loads(v) if v.startswith('"') else v
    return out


# The five names of the published plugin: one line each, pointing at the skill that replaced them.
POINTERS = {"test-an-idea", "find-settings-honestly", "check-a-backtest", "held-out-test", "check-my-trades"}


def skills(pointers: bool = True) -> list[Path]:
    return [p for p in sorted((ROOT / "skills").glob("*/SKILL.md")) if pointers or p.parent.name not in POINTERS]


def card_fixture() -> dict:
    return json.loads((FIX / "card-sim.json").read_text())


def render(card: dict, tmp: Path, template: Path = TEMPLATE) -> dict:
    card_path = tmp / "card.json"
    card_path.write_text(json.dumps(card), encoding="utf-8")
    html = join_mod.join(template.read_text(), (FIX / "footer.html").read_text(), card_path.read_text())
    out = tmp / "out.html"
    out.write_text(html, encoding="utf-8")
    r = subprocess.run(["node", str(ROOT / "tests" / "k5" / "run_template.js"), str(out), str(card_path)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def mutated(card: dict, fn) -> dict:
    c = copy.deepcopy(card)
    fn(c)
    return c
