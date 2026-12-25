# SPDX-License-Identifier: MIT
"""A CRLF NinjaTrader file, the README's Windows line, the plant-a-leak eval case, and what an extras pack may hold."""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "release"))
sys.path.insert(0, str(ROOT / "tests" / "k4b"))
import check_extras  # noqa: E402

FREE = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((ROOT / "release" / "extras-manifest.template.json").read_text(encoding="utf-8"))


# ---- a CRLF NinjaTrader file gives the same report as LF; the README says what was tested; CI lists Windows ----
def test_at_1b_135_crlf_ninjatrader_file_gives_the_same_report_as_lf(tmp_path):
    import recipe_fixtures as F
    from quantwright.data import convert
    lf_dir, crlf_dir = tmp_path / "lf", tmp_path / "crlf"
    lf_dir.mkdir()
    crlf_dir.mkdir()
    lf, _, symbol = F.ninjatrader_bars(lf_dir, "plain")
    lf.write_bytes(lf.read_bytes().replace(b"\r\n", b"\n"))  # Windows wrote it with its own line ends
    crlf = crlf_dir / lf.name
    crlf.write_bytes(lf.read_bytes().replace(b"\n", b"\r\n"))
    assert b"\r\n" in crlf.read_bytes() and b"\r\n" not in lf.read_bytes()
    a = convert.add(recipe="auto", out_dir=lf, home=tmp_path / "h1")
    b = convert.add(recipe="auto", out_dir=crlf, home=tmp_path / "h2")
    assert a["symbol"] == b["symbol"] == symbol
    assert a["data_root"] == b["data_root"]
    assert a["recipe_run"]["decided"] == b["recipe_run"]["decided"]


def test_at_1b_135_the_readme_carries_the_windows_line_and_ci_runs_windows():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # release/evidence/codex-k8-ci.md records both CI runs
    assert "Its hooks are tested on macOS, and in CI on Linux and Windows, with Claude Code and with Codex 0.163.0." in readme
    assert "windows-latest" in (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


# ---- the plant-a-leak eval case ----
# ---- what the extras pack may hold ----
GOOD_FILES = ["skills/portfolio/SKILL.md", "converters/kibot.py"]


def test_the_template_manifest_and_a_clean_file_list_pass_the_boundary_check():
    assert check_extras.errors(MANIFEST, GOOD_FILES, FREE) == []
    assert MANIFEST["source"]["headersHelper"] == "qwk pack-header"


@pytest.mark.parametrize("files,expect", [
    (GOOD_FILES + ["SECURITY.md"], "trust or legal"),
    (GOOD_FILES + ["legal/terms.md"], "trust or legal"),
    (GOOD_FILES + ["README.md"], "already in the free kit"),  # the free list carries README.md
    (GOOD_FILES + ["skills/tradingview-data/SKILL.md"], "TradingView or mode-2"),
    (GOOD_FILES + ["data/tiingo-eod.md"], "TradingView or mode-2"),
])
def test_must_fail_a_planted_file_in_the_pack(files, expect):
    assert any(expect in e for e in check_extras.errors(MANIFEST, files, FREE)), files


def test_must_fail_text_that_names_tradingview_or_mode_2():
    errs = check_extras.errors(MANIFEST, GOOD_FILES, FREE, {"skills/portfolio/SKILL.md": "uses mode 2 data"})
    assert errs == ["skills/portfolio/SKILL.md: its text names TradingView or mode 2"]


def test_must_fail_a_manifest_that_drops_an_exclusion_or_names_the_wrong_helper():
    m = copy.deepcopy(MANIFEST)
    m["exclusions"].remove("mode-2")
    m["source"]["headersHelper"] = "qwk extras token-header"
    errs = check_extras.errors(m, GOOD_FILES, FREE)
    assert "the manifest does not exclude mode-2" in errs and any("header helper" in e for e in errs)
