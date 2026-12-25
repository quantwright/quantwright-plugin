# SPDX-License-Identifier: MIT
"""`qwk doctor` lists the TradingView tool names the kit keeps (lab.toml's `tv_tools`
and the names of calls the hooks saw run) and says plainly when a Pine run, backtest, validate or indicator tool
matches none of the kit's guards. One line; it blocks nothing and makes no network call."""
import json
import sys
from pathlib import Path

from quantwright import doctor
from quantwright.lab.common import set_lab_keys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
from k2_fixtures import make_lab  # noqa: E402

HOSTED = ["mcp-tv-run-pine-backtest", "mcp-tv-validate-pine-script", "mcp-tv-run-pine-indicator",
          "mcp-tv-create-pine-script", "mcp-tv-get-ohlcv"]


def _line(tmp_path, lab, seen=None):
    env = {"CLAUDE_PLUGIN_DATA": str(tmp_path / "plugin-data")}
    if seen is not None:
        p = tmp_path / "plugin-data" / "cache" / "tv-tools-seen.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(seen))
    items = doctor.checklist(tmp_path, lab, env, None, claude_version=lambda: None, errata_source=lambda: [])
    found = [i for i in items if i[0].startswith("TradingView tool names")]
    assert len(found) == 1, items
    label, ok, _ = found[0]
    assert ok  # it reports; it never turns doctor's answer into a to-do
    return label


def test_the_hosted_names_all_match_a_guard(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server="mcp-tradingview")
    set_lab_keys(lab, {"tv_server": "mcp-tradingview", "tv_tools": HOSTED, "tv_tools_date": "2026-12-18"})
    label = _line(tmp_path, lab)
    assert "mcp-tv-run-pine-backtest" in label and "mcp-tv-validate-pine-script" in label
    assert "2026-12-18" in label
    assert "match no guard" not in label and "match the kit's guards" in label


def test_a_renamed_tool_is_named_plainly(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server="mcp-tradingview")
    set_lab_keys(lab, {"tv_server": "mcp-tradingview"})
    label = _line(tmp_path, lab, seen=HOSTED[:2] + ["mcp-tv-run-pine-strategy-v2"])
    assert "mcp-tv-run-pine-strategy-v2 matches no guard" in label
    assert "mcp-tv-run-pine-backtest matches no guard" not in label


def test_no_list_says_so_and_when_it_would_get_one(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server="mcp-tradingview")
    set_lab_keys(lab, {"tv_server": "mcp-tradingview"})
    label = _line(tmp_path, lab)
    assert "no list on this computer yet" in label
    assert "after the first TradingView call" in label and "qwk lab guard install --tools" in label
