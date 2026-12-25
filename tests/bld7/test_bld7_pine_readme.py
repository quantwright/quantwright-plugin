# SPDX-License-Identifier: MIT
"""Honest settings in the Pine the kit writes and the headless line in the README.

The rendered Pine (`qwk pine render`) keeps the in-sample and held-out dates as inputs, states commission and slippage
in strategy() and says they are 0, never sets lookahead_on, says when to turn on Bar Magnifier (always beside "(now Bar
detalization)"), and passes the kit's own lint. rules/pine.md says the same for Pine the agent writes.
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

import pytest

from quantwright import cli, freeze

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pine"))
import lint as L  # noqa: E402


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def pine_honesty_errors(text: str) -> list[str]:
    e = []
    code = "\n".join(L.strip_comments(text, "pine"))
    decl = next((ln for ln in code.splitlines() if ln.startswith("strategy(")), "")
    for arg in ("commission_type=", "commission_value=", "slippage="):
        if arg not in decl.replace(" ", ""):
            e.append(f"strategy() does not state {arg[:-1]}")
    if not re.search(r'^\w+ = input\.time\(.*"In-sample from"', code, re.M):
        e.append("no in-sample start input")
    if not re.search(r'^\w+ = input\.time\(.*"Held-out \(out-of-sample\) from"', code, re.M):
        e.append("no held-out start input")
    if "lookahead_on" in code:
        e.append("lookahead_on")
    if "Bar Magnifier (now Bar detalization)" not in text:
        e.append("no Bar Magnifier line")
    if text.count("Bar Magnifier") != text.count("Bar Magnifier (now Bar detalization)"):
        e.append("Bar Magnifier without (now Bar detalization)")
    if "no costs are taken" not in text:
        e.append("does not say the costs are 0")
    findings = L.lint_text(text, "pine", L.load_rules(L.RULES_FILE))["findings"]
    if findings:
        e.append(f"lint: {[f['id'] for f in findings]}")
    return e


@pytest.fixture
def rendered(tmp_path):
    (tmp_path / ".quant").mkdir()
    rec = freeze.freeze_rule("ma_cross", {"fast": 10, "slow": 30, "r_pct": 1.0, "qty": 1}, 3, tmp_path)
    p = tmp_path / "rule.pine"
    assert run(["pine", "render", "--frozen", rec["freeze_id"], "--out", str(p), "--lab", str(tmp_path)])[0] == 0
    return tmp_path, rec, p


def test_w38_the_rendered_pine_is_honest_and_still_matches_its_freeze(rendered):
    lab, rec, p = rendered
    text = p.read_text()
    assert pine_honesty_errors(text) == []
    assert run(["verify-export", str(p), "--lab", str(lab)])[:2] == (0, f"matches freeze {rec['freeze_id']}\n")


def test_w38_the_default_window_keeps_every_bar_in_sample(rendered):
    """The defaults start in 1970 and hold out from 2100, so a run left at its defaults is the whole history, as before."""
    text = rendered[2].read_text()
    assert 'input.time(timestamp("1970-01-01T00:00:00"), "In-sample from"' in text
    assert 'input.time(timestamp("2100-01-01T00:00:00"), "Held-out (out-of-sample) from"' in text
    assert 'input.bool(false, "Run the held-out years instead (one look)"' in text
    assert "if inWindow and longOn and strategy.position_size == 0" in text


@pytest.mark.parametrize("edit,expect", [
    (lambda t: t.replace(", commission_type=strategy.commission.cash_per_contract, commission_value=0, slippage=0", ""),
     "strategy() does not state commission_value"),
    (lambda t: re.sub(r'^fromDate = .*\n', "", t, flags=re.M), "no in-sample start input"),
    (lambda t: re.sub(r'^heldOutFrom = .*\n', "heldOutFrom = timestamp(\"2100-01-01T00:00:00\")\n", t, flags=re.M),
     "no held-out start input"),
    (lambda t: t + 'd = request.security(syminfo.tickerid, "D", close, lookahead = barmerge.lookahead_on)\n', "lookahead_on"),
    (lambda t: t.replace("Bar Magnifier (now Bar detalization)", "Bar Magnifier"), "Bar Magnifier without (now Bar detalization)"),
    (lambda t: t.replace("no costs are taken", "costs are set"), "does not say the costs are 0"),
])
def test_w38_must_fail_each_dishonest_setting_is_caught(rendered, edit, expect):
    errs = pine_honesty_errors(edit(rendered[2].read_text()))
    assert any(expect in x for x in errs), errs


def test_w38_the_pine_rules_say_the_same_for_pine_the_agent_writes():
    t = (ROOT / "templates/lab/rules/pine.md").read_text()
    for must in ("`input.time`", "`commission_type`, `commission_value` and `slippage`", ".quant/costs.toml",
                 "Never write `lookahead = barmerge.lookahead_on`", "Bar Magnifier (now Bar detalization)",
                 "a stop or a target can be hit inside one bar"):
        assert must in t, must
    assert t.count("Bar Magnifier") == t.count("Bar Magnifier (now Bar detalization)")


def test_l18_the_readme_says_strict_mcp_config_for_headless_runs():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if "--strict-mcp-config" in ln)
    assert "headless" in line and "claude -p" in line and "--mcp-config" in line
