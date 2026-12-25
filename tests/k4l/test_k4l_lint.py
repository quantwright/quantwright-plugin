# SPDX-License-Identifier: MIT
"""Statistics written by hand in your Python, with learn/definitions.toml, and overclaim words in a
report (.md, .html). The kit's rules are in pine/lint-rules-kit.json; the app's lint-rules.json is not edited."""
from __future__ import annotations

import importlib
import io
import json
import sys
import tomllib
from pathlib import Path

import pytest

from quantwright import cli

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pine"))
import lint as L  # noqa: E402

KIT = json.loads((ROOT / "pine" / "lint-rules-kit.json").read_text())["rules"]
ALL = L.load_rules(L.RULES_FILE, L.KIT_RULES_FILE)


def _qwk_lint(path: Path):
    out = io.StringIO()
    old, sys.stdout = sys.stdout, out
    try:
        code = cli.main(["lint", str(path)], cli.Deps(out=out, err=out))
    finally:
        sys.stdout = old
    return code, out.getvalue()


@pytest.mark.parametrize("rule", KIT, ids=lambda r: r["id"])
def test_every_kit_rule_catches_its_planted_fixture_and_passes_its_twin(rule):
    ids = lambda src: [f["id"] for f in L.lint_text(src, rule["language"], ALL)["findings"]]  # noqa: E731
    assert rule["group"] in L.GROUP_WORDS
    assert rule["id"] in ids(rule["must_catch"]) and rule["id"] not in ids(rule["must_pass"])


def test_a_hand_rolled_sharpe_in_python_is_flagged(tmp_path):
    p = tmp_path / "mine.py"
    p.write_text("import numpy as np\nr = np.loadtxt('r.csv')\nprint(r.mean() / r.std() * np.sqrt(252))\n")
    code, out = _qwk_lint(p)
    assert code == 1 and "PY-DEF-001 line 3:" in out and "def-sharpe" in out
    assert "We checked 2 statistics written by hand: found 1" in out


def test_guaranteed_profit_in_a_report_is_flagged(tmp_path):
    p = tmp_path / "report.md"
    p.write_text("# My rule\n\nThis rule makes guaranteed profit.\n")
    code, out = _qwk_lint(p)
    assert code == 1 and "TXT-OC-001 line 3:" in out
    assert "overclaim words and phrases: found 1" in out and L.NOT_CHECKED_TEXT in out
    p.write_text("# My rule\n\nOn Sim data, after costs, the backtest ended above its start.\n")
    assert _qwk_lint(p)[0] == 0
    h = tmp_path / "report.html"
    h.write_text("<p>A certified strategy.</p>\n")
    assert _qwk_lint(h)[0] == 1


def test_the_definition_ids_are_the_learn_maps():
    defs = tomllib.loads((ROOT / "learn" / "definitions.toml").read_text())
    lm = json.loads((ROOT / "learn" / "learn-map.json").read_text())["metrics"]
    assert set(defs) == {m["definition"] for m in lm.values() if m.get("definition")}
    for did, d in defs.items():
        assert d["metric"] in lm and lm[d["metric"]]["definition"] == did
        mod, _, name = d["computed_by"].rpartition(".")
        assert callable(getattr(importlib.import_module(mod), name)), did  # the function it names exists
        assert d["text"].strip()


def test_every_definition_a_rule_cites_exists():
    import re
    defs = tomllib.loads((ROOT / "learn" / "definitions.toml").read_text())
    cited = {m for r in KIT for m in re.findall(r"def-[a-z_]+", r["message"])}
    assert cited and cited <= set(defs)
