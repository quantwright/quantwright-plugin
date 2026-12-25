# SPDX-License-Identifier: MIT
"""The independent review of KA, texts: no folder of the user's in a card, and claims the code keeps."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import ka_fixtures as ka
from quantwright import records

KIT = Path(__file__).resolve().parents[2]


def test_a_card_names_no_folder_of_the_users(tmp_path, monkeypatch):
    home = tmp_path / "Users" / "jane"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    root = ka.lab(home / "work")
    monkeypatch.chdir(root)
    trades = ka.write(home / "in.csv", ka.swing_trades(ka.daily_bars()))
    (root / "bt.py").write_text("import shutil, sys\nshutil.copy(sys.argv[1], 'trades.csv')\n")
    code, out = ka.cli_run(["run", "--trades", "trades.csv", "--capital", ka.CAP, "--", sys.executable, str(root / "bt.py"), str(trades)], tmp_path)
    assert code == 0, out
    c = ka.card(["latest"], tmp_path)
    assert c["title"].endswith("bt.py ~/in.csv") and str(home) not in json.dumps(c) and "jane" not in json.dumps(c)
    assert str(home) not in records.find("latest", root)["label"]
    records.record(f"qwk run python {root}/bt.py {trades}", "old", trades=trades, capital=ka.CAP, lab=root)
    ka.write(root / ".quant" / "x.csv", [{"a": 1}])
    log = root / "research" / "graph" / "events.jsonl"
    assert str(home) not in log.read_text().split('"label"')[-1].split(",")[0]


def test_the_costs_line_has_no_stray_stop(tmp_path):
    t = ka.write(tmp_path / "t.csv", ka.swing_trades(ka.daily_bars()))
    text = ka.card(["--trades", t, "--capital", "100000"], tmp_path)["assumptions"]["text"]
    assert text == "Fills and costs are your own; not checked. Account size 100000 (yours)"


def test_what_is_said_to_be_counted_is_what_qwk_counts():
    files = ["README.md", ".claude-plugin/marketplace.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json",
             "templates/lab/agents-block.md", "templates/lab/LAB.md", "templates/lab/study/STUDY.md"]
    for f in files:
        text = (KIT / f).read_text(encoding="utf-8")
        assert not re.search(r"(?i)every (distinct )?version (you try|tried) is counted|counts every version it tries|each version you try", text), f
        assert re.search("run through `?qwk", text), f


def test_the_lab_page_and_the_data_rule_match_the_code():
    lab = (KIT / "templates/lab/LAB.md").read_text(encoding="utf-8")
    assert "stay off until" not in lab and "`qwk lab guard install` asks you about it" in lab  # legal's words, 22 Dec 06:11
    assert "at most once a week" in lab and "`--server <its name>`" in lab
    row = next(ln for ln in (KIT / "templates/lab/rules/data.md").read_text(encoding="utf-8").splitlines() if "**FirstRate**" in ln)
    assert "verify" not in row.lower() and "allowed" in row
