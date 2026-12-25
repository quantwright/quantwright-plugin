# SPDX-License-Identifier: MIT
"""The hooks: a hung qwk costs one wait, not one per shell command; a hook's words are true when they
are said; the figures check stops a reply only for a figure that doesn't match."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import ROOT, call, context, decision, make_lab, reason  # noqa: E402
from test_ka6_hooks import AT, ROWS, env, lab, returned, run  # noqa: E402,F401

import hostcmd  # noqa: E402

LAUNCHERS = {"claude": (ROOT / "hooks" / "qw_launch.py", 8), "codex": (ROOT / "quantwright" / "lab" / "hookrun.py", 25)}


def hung(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    hostcmd.fake_qwk(bindir, "exec sleep 120", hostcmd.HANG)
    (tmp_path / "home").mkdir(exist_ok=True)
    import os
    return hostcmd.host_env({"PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"]), "HOME": str(tmp_path / "home"),
                             "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")})


def launch(runner, hook, session, env, cwd):
    ev = {"hook_event_name": "PreToolUse", "session_id": session, "cwd": str(cwd), "tool_name": "Bash", "tool_input": {"command": "ls"}}
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(runner), hook], input=json.dumps(ev), capture_output=True, text=True, env=env,
                       cwd=cwd, timeout=60)
    return r, time.monotonic() - t0


@pytest.mark.parametrize("host", sorted(LAUNCHERS))
def test_a_hung_qwk_is_waited_for_once_in_a_session(tmp_path, host):
    runner, wait = LAUNCHERS[host]
    env = hung(tmp_path)
    r, took = launch(runner, "inbox+learn-reveal+run-note+search-cap", "s1", env, tmp_path)
    assert r.returncode == 0 and "qwk took over" in r.stderr and took > wait - 1, (r, took)
    for hook in ("inbox+learn-reveal+run-note+search-cap", "h10"):
        r, took = launch(runner, hook, "s1", env, tmp_path)
        assert r.returncode == 0 and r.stdout == "" and "didn't answer earlier in this session" in r.stderr and took < 3, (r, took)
    [mark] = (tmp_path / "pd" / "cache" / "hung").iterdir()
    mark.write_text(str(time.time() - 700))  # ten minutes on, it is tried again: one slow start doesn't switch the hooks off
    hostcmd.fake_qwk(tmp_path / "bin", "exit 0", "import sys; sys.exit(0)")
    r, took = launch(runner, "h10", "s1", env, tmp_path)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "") and not mark.exists()


def test_the_learn_note_says_what_will_happen_not_what_did(lab, env):
    note = context(run("learn-reveal", call("Bash", lab, {"command": "qwk learn reveal SIM-0001"}), env)[1])
    assert note == ("No guess for SIM-0001 is saved on this computer yet, so the reveal will answer that a guess and a confidence "
                    "come first: qwk learn commit SIM-0001.")


@pytest.mark.parametrize("tool,starts", [
    ("create_alert", "This would create an alert in your TradingView account."),
    ("delete_watchlist", "This would delete a watchlist in your TradingView account."),
    ("mcp-tv-update-pine-script", "This would change a saved script in your TradingView account."),
    ("place_paper_order", "This would place a paper-trading order in your TradingView account."),
    ("run_pine_backtest", "This runs a backtest in TradingView."),
    ("send_order_to_broker", "The kit doesn't know this TradingView tool (send_order_to_broker), so it can't say what it changes."),
])
def test_the_ask_starts_with_what_is_about_to_change(lab, env, tool, starts):
    out = run("h1-pre", call(AT + tool, lab, {}), env)[1]
    assert decision(out) == "ask" and reason(out).startswith(starts + " Our count of"), reason(out)


def test_every_tool_that_changes_something_has_its_words():
    from quantwright.lab import guard, hooks
    assert set(hooks.CHANGES) == guard.WRITE_TOOLS


# ---------- the figures check: only a figure that doesn't match stops a reply ----------

def log_run(lab):
    from quantwright.lab import graph
    graph.append(lab, "run", {"result": {"run_id": "run_7", "sharpe": 1.24}})


def stop(lab, env, text):
    out = run("h13b", json.dumps({"cwd": str(lab), "last_assistant_message": text}), env)[1]
    return json.loads(out) if out else {}


def test_a_missing_or_misplaced_run_id_is_a_note(lab, env):
    log_run(lab)
    for text, says in (("Sharpe 2.1 [observed]", "names no run id"), ("Sharpe 2.1 [cited: run_7]", "never a run")):
        doc = stop(lab, env, text)
        assert "decision" not in doc and says in doc["systemMessage"], doc


def test_a_figure_that_does_not_match_still_stops_and_the_notes_go_with_it(lab, env):
    log_run(lab)
    doc = stop(lab, env, "Sharpe 1.42 [observed: run_7]. Sortino 2.0 [derived]")
    assert doc["decision"] == "block" and doc["reason"] == "Sharpe 1.42 doesn't match run run_7 (1.24)."
    assert "names no run id" in doc["systemMessage"]


# ---------- h3: the words are true, and show the line ----------

def test_h3_names_the_line_it_matched_and_where_the_users_own_data_goes(lab, env):
    returned("get_ohlcv", lab, env)

    def write(rel, text):
        return run("h3-pre", call("Write", lab, {"file_path": str(lab / rel), "content": text}), env)[1]
    fills = "my fills\ndate,side,price\n" + ROWS
    says = reason(write("notes/fills.csv", fills))
    assert "`2024-01-02,472.16,473.67,470.49,472.65`" in says and "data/" in says
    assert "fills or equity curve go in data/" in says and "can still be saved" not in says
    assert write("research/notes/x.md", "seen today\nNet Profit: 12.4%\n") == ""  # bars came back, no report: his own figure
    assert write("data/fills.csv", fills) == ""
    long = reason(write("notes/a.json", json.dumps([{"time": 1704153600 + 86400 * i, "close": 470.5 + i, "note": "x"} for i in range(90)])))
    assert "`" in long and len(long) < 850  # the matched line is cut, not the whole file
