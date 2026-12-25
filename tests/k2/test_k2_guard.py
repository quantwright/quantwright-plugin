# SPDX-License-Identifier: MIT
"""`qwk lab guard install / remove`: what it writes, that a second install changes nothing, and that remove takes away only that."""
from __future__ import annotations

import json
import socket

import pytest

from quantwright.lab import guard
from quantwright.lab.common import read_lab

from k2_fixtures import ROOT, make_lab, snapshot


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network call attempted")
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def _settings(lab):
    return json.loads((lab / ".claude" / "settings.json").read_text())


def test_install_writes_the_rule_and_prints_the_training_text_exactly(tmp_path, no_network):
    lab = make_lab(tmp_path / "lab")
    code, text = guard.install(lab, home=tmp_path)
    assert code == 0
    assert _settings(lab)["permissions"]["ask"] == guard.rules_for("tradingview")
    shipped = (ROOT / "templates" / "lab" / "tv-training-off.md").read_text(encoding="utf-8").strip()
    assert shipped in text
    cfg = read_lab(lab)
    assert cfg["tv_server"] == "tradingview" and cfg["tv_training_off"] == ""


def test_answer_is_written_with_its_date_and_no_request_carries_it(tmp_path, no_network):
    lab = make_lab(tmp_path / "lab")
    code, text = guard.install(lab, training_off="yes", home=tmp_path)
    cfg = read_lab(lab)
    assert code == 0 and cfg["tv_training_off"] == "yes" and len(cfg["tv_training_off_date"]) == 10
    assert "on this computer only" in text
    # once the answer is yes, the text is not shown again
    assert guard.training_text() not in guard.install(lab, home=tmp_path)[1]


def test_the_network_trap_catches_a_planted_sender(no_network):
    """Must-fail for the trap itself: an install that sends the answer would be caught."""
    with pytest.raises(AssertionError, match="network call attempted"):
        socket.create_connection(("quantwright.com", 443))


def test_second_install_makes_no_diff(tmp_path):
    """Idempotent."""
    lab = make_lab(tmp_path / "lab")
    guard.install(lab, training_off="not-yet", tools=["run_pine_backtest"], home=tmp_path)
    before = snapshot(lab)
    guard.install(lab, training_off="not-yet", tools=["run_pine_backtest"], home=tmp_path)
    assert snapshot(lab) == before


def test_removal_is_exact_when_the_kit_created_the_file(tmp_path):
    """Removal takes away exactly what install added; research/ is untouched."""
    lab = make_lab(tmp_path / "lab")
    (lab / "research").mkdir()
    (lab / "research" / "idea.md").write_text("mine")
    before = snapshot(lab / "research")
    guard.install(lab, home=tmp_path)
    assert guard.remove(lab)[0] == 0
    assert not (lab / ".claude" / "settings.json").exists()
    assert snapshot(lab / "research") == before


def test_removal_is_exact_on_the_users_own_settings_file(tmp_path):
    """The user's entries are kept; after removal the file is byte-identical."""
    lab = make_lab(tmp_path / "lab")
    own = {"permissions": {"ask": ["Bash(rm *)"], "allow": ["Read"]}, "model": "x"}
    p = lab / ".claude" / "settings.json"
    p.parent.mkdir()
    p.write_text(json.dumps(own, indent=2) + "\n")
    original = p.read_bytes()
    guard.install(lab, home=tmp_path)
    assert _settings(lab)["permissions"]["ask"] == ["Bash(rm *)", *guard.rules_for("tradingview")]
    guard.remove(lab)
    assert p.read_bytes() == original


def test_a_rule_the_user_already_had_is_neither_added_twice_nor_removed(tmp_path):
    lab = make_lab(tmp_path / "lab")
    p = lab / ".claude" / "settings.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"permissions": {"ask": ["mcp__tradingview__*"]}}, indent=2) + "\n")
    original = p.read_bytes()
    guard.install(lab, home=tmp_path)
    assert p.read_bytes() == original
    guard.remove(lab)
    assert p.read_bytes() == original


def test_a_server_named_tv_gets_its_own_rule_and_a_wrong_name_asks(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server="tv")
    code, text = guard.install(lab, server="tv", home=tmp_path)
    assert code == 0 and _settings(lab)["permissions"]["ask"] == guard.rules_for("tv")
    lab2 = make_lab(tmp_path / "lab2", tv_server="tv")
    before = snapshot(lab2)
    code, text = guard.install(lab2, server="tradingview", home=tmp_path)
    assert code == 1
    assert text == "The TradingView rule matches no tool. Servers found: quantwright, tv. Which is TradingView?"
    assert snapshot(lab2) == before


def test_no_tradingview_server_writes_nothing(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server=None)
    before = snapshot(lab)
    assert guard.install(lab, home=tmp_path) == (0, guard.NO_TV)
    assert snapshot(lab) == before


def test_the_server_name_can_come_from_the_users_global_config(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_server=None)
    (tmp_path / ".claude.json").write_text(json.dumps(
        {"projects": {str(lab.resolve()): {"mcpServers": {"TradingView MCP": {"url": "https://x"}}}}}))
    assert guard.install(lab, home=tmp_path)[0] == 0
    assert _settings(lab)["permissions"]["ask"] == guard.rules_for("TradingView MCP")
    assert "mcp__TradingView_MCP__*create*" in guard.rules_for("TradingView MCP")


def test_guard_line_turns_off_when_the_user_deletes_the_rule(tmp_path):
    lab = make_lab(tmp_path / "lab")
    guard.install(lab, home=tmp_path)
    assert guard.guard_on(lab, tmp_path) == (True, "TradingView guard: on")
    doc = _settings(lab)
    doc["permissions"]["ask"] = []
    (lab / ".claude" / "settings.json").write_text(json.dumps(doc))
    assert guard.guard_on(lab, tmp_path) == (False, "TradingView guard: off (the ask rules were removed)")


def test_a_broken_settings_file_is_refused_and_left_alone(tmp_path):
    lab = make_lab(tmp_path / "lab")
    p = lab / ".claude" / "settings.json"
    p.parent.mkdir()
    p.write_text("{not json")
    code, text = guard.install(lab, home=tmp_path)
    assert code == 1 and "isn't valid JSON. Nothing was written." in text
    assert p.read_text() == "{not json"


def test_the_cli_reaches_the_guard(tmp_path, monkeypatch, capsys):
    from quantwright.cli import main
    lab = make_lab(tmp_path / "lab")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert main(["lab", "guard", "install", "--lab", str(lab), "--training-off", "yes"]) == 0
    assert "Guard: on. Claude Code asks " + guard.ASKS in capsys.readouterr().out
    assert main(["graph", "count", "--lab", str(lab)]) == 0
    assert main(["lab", "plan", "20", "23"]) == 0
    assert "3 more than planned" in capsys.readouterr().out
