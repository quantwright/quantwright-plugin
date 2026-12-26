# SPDX-License-Identifier: MIT
"""The skills' test sessions see the case's own files and nothing of the person who runs them."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

RELEASE = Path(__file__).resolve().parents[2] / "release"
sys.path.insert(0, str(RELEASE))


def test_instructions_from_every_folder_above_the_project_and_the_memory_stay_out(tmp_path):
    import skill_sessions
    project = tmp_path / "home" / "work" / "case" / "project"
    said = json.loads(skill_sessions.alone(project))
    assert said["autoMemoryEnabled"] is False
    for above in (tmp_path / "home", tmp_path / "home" / "work" / "case"):
        assert f"{above.as_posix()}/CLAUDE*.md" in said["claudeMdExcludes"] and f"{above.as_posix()}/.claude/**" in said["claudeMdExcludes"]
    assert not any(x.startswith(project.as_posix()) for x in said["claudeMdExcludes"])


def test_the_tradingview_stand_in_lists_the_tools_the_hooks_know_and_gives_no_data():
    from quantwright.lab import hooks
    asks = [{"id": 1, "method": "initialize", "params": {}}, {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {"name": "run_pine_backtest"}}, {"id": 4, "method": "tools/call", "params": {"name": "get_ohlcv"}}]
    r = subprocess.run([sys.executable, RELEASE / "tradingview_stand_in.py"], input="".join(json.dumps(a) + "\n" for a in asks), capture_output=True, text=True, timeout=30)
    _, tools, run, bars = (json.loads(line)["result"] for line in r.stdout.splitlines())
    names = {t["name"] for t in tools["tools"]}
    assert "run_pine_backtest" in names and names <= hooks.TV_SERIES_TOOLS | hooks.TV_PINE_TOOLS | {"get_quote"}
    assert "compile_timeout" in run["content"][0]["text"] and "no data" in bars["content"][0]["text"]
