# SPDX-License-Identifier: MIT
"""Second review of KA, the hooks where `qwk` is missing or hangs: h2 still knows that TradingView returned data (legal's
condition), and what the local log didn't get is counted as missed."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from test_ka16_review_hooks import LAUNCHERS, hung
from test_ka6_hooks import AT, lab, run  # noqa: F401
from k2_fixtures import QW, call, decision, reason
from quantwright.lab import graph

POST = "h1-post+h3-post+h9"
RESULT = {"content": [{"type": "text", "text": json.dumps({"run_id": "r1", "study_id": "s1", "status": "done"})}]}


def without(tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    return {**hung(tmp_path), "PATH": "/usr/bin:/bin"}


def launch(host, hook, ev, env, cwd):
    """As hooks.json starts it: a Python with no packages of its own (`-S -E`, and not the tests' venv, whose packages Windows finds even
    so), so the package beside the launcher is all there is."""
    extra = ["--codex"] if host == "codex" else []
    r = subprocess.run([os.path.realpath(sys._base_executable), "-S", "-E", str(LAUNCHERS[host][0]), hook, *extra], input=json.dumps(ev),
                       capture_output=True, text=True, env=env, cwd=cwd, timeout=60)
    assert r.returncode == 0, r
    return r


def post(lab, name, ti=None, response=None):
    return json.loads(call(name, lab, ti or {}, event="PostToolUse", session="s1", tool_response=response or {}))


@pytest.mark.parametrize("host", sorted(LAUNCHERS))
def test_h2_stops_tradingview_figures_with_no_qwk(tmp_path, lab, host):  # noqa: F811
    env = without(tmp_path)
    sent = post(lab, QW + "run_backtest", {"code": "# Net profit: 12.5%"})
    assert launch(host, "h2", sent, env, lab).stdout == ""
    launch(host, POST, post(lab, AT + "run_pine_backtest", {"symbol": "FRED:CPIAUCSL"}), env, lab)
    assert decision(launch(host, "h2", sent, env, lab).stdout) == "deny"
    cpi = post(lab, QW + "run_backtest", {"code": 'CPI = {"2024-01-11": 3.4, "2024-02-13": 3.1, "2024-03-12": 3.2}'})
    assert decision(launch(host, "h2", cpi, env, lab).stdout) == "deny"  # the economic mark too
    [budget] = (tmp_path / "pd" / "tv-budget").glob("*.json")
    assert json.loads(budget.read_text())["count"] == 1  # once, not again through qwk


@pytest.mark.parametrize("host", sorted(LAUNCHERS))
def test_what_a_hung_qwk_did_not_log_is_counted_as_missed(tmp_path, lab, host):  # noqa: F811
    env, t0 = hung(tmp_path), time.monotonic()
    launch(host, POST, post(lab, AT + "run_pine_backtest", {"source": "//@version=6"}), env, lab)  # waits for qwk once
    assert time.monotonic() - t0 < LAUNCHERS[host][1] + 1  # less than the entry's own timeout, so the line below is written
    assert decision(launch(host, "h2", post(lab, QW + "run_backtest", {"code": "# Net profit: 12.5%"}), env, lab).stdout) == "deny"
    for _ in range(2):
        r = launch(host, "h6", post(lab, QW + "run_backtest", {}, RESULT), env, lab)
        assert "didn't answer earlier" in r.stderr
    launch(host, "h10", post(lab, "Write", {"file_path": "x.py"}), env, lab)  # logs no run
    launch(host, "h6", post(lab, "mcp__github__get_issue", {}, RESULT), env, lab)  # not ours
    assert graph.missed_ingests(lab) == 0
    digest = run("h8", json.dumps({"cwd": str(lab), "source": "startup", "session_id": "s2"}), env)[1]
    assert "local log missed 3 runs; server count unaffected." in digest and graph.missed_ingests(lab) == 3
    assert run("h6", json.dumps(post(lab, QW + "run_backtest", {}, RESULT)), env)[2] == "" and graph.missed_ingests(lab) == 3


def test_a_plan_a_hung_qwk_did_not_log_is_missed_too(tmp_path, lab):  # noqa: F811
    env = without(tmp_path)
    launch("claude", "h13", post(lab, "ExitPlanMode", {}, {"plan": "test the opening range"}), env, lab)
    assert run("h13", json.dumps(post(lab, "ExitPlanMode", {}, {"plan": "another"})), env)[2] == ""
    assert graph.missed_ingests(lab) == 1


def test_the_stop_says_only_what_the_hook_knows(tmp_path, lab):  # noqa: F811
    env = without(tmp_path)
    run("h3-post", json.dumps(post(lab, AT + "get_ohlcv")), env)
    sent = {"decision_text": "2024-01-02,472.65\n2024-01-03,468.79\n2024-01-04,467.28\n"}
    here = reason(run("h2", call(QW + "run_backtest", lab, sent, session="s1"), env)[1])
    assert "TradingView returned data in this session. Its terms" in here
    run("h3-fork", json.dumps({"cwd": str(lab), "source": "fork", "session_id": "copy"}), env)
    fork = reason(run("h2", call(QW + "run_backtest", lab, sent, session="copy"), env)[1])
    assert "TradingView returned data in this session, or in an earlier one this session may be a copy of. Its terms" in fork
    run("h3-post", call(AT + "get_ohlcv", lab, {}, event="PostToolUse", session="copy"), env)
    assert "a copy of" not in reason(run("h2", call(QW + "run_backtest", lab, sent, session="copy"), env)[1])
