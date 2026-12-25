# SPDX-License-Identifier: MIT
"""h2: a report field is looked for only once a TradingView call in the
session has returned a report or a series; the mark lives through resume and compaction, a fork starts with it, /clear leaves
the old session's in place; an event calendar passes unless the session asked TradingView for economic data or its calendar."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import QW, ROOT, call, decision, reason  # noqa: E402
from ordinary_strategies import all_of_them  # noqa: E402
from test_ka6_hooks import AT, FIELDS, ROWS, env, lab, returned, run  # noqa: E402,F401

HOOKS = {"claude": json.loads((ROOT / "hooks" / "hooks.json").read_text()),
         "codex": json.loads((ROOT / "templates" / "codex" / "lab-hooks.json").read_text())}
OWN = ["net_profit = 1500  # target", "targets = {'net_profit': 0.25}", "# Net profit: 12.5% on my last run",
       "# Net profit: 12% on my own CSV"]
EVENTS = {
    "fomc": '    ("2024-01-31", "FOMC", 5.50),\n    ("2024-03-20", "FOMC", 5.50),\n    ("2024-05-01", "FOMC", 5.50),\n',
    "cpi": "date,event,actual,forecast\n2024-01-11,CPI YoY,3.4,3.2\n2024-02-13,CPI YoY,3.1,2.9\n2024-03-12,CPI YoY,3.2,3.1\n",
    "earnings": "date,ticker,event,eps,eps_estimate\n2024-02-01,AAPL,earnings,2.18,2.10\n2024-05-02,AAPL,earnings,1.53,1.50\n"
                "2024-08-01,AAPL,earnings,1.40,1.35\n",
    "price index": "2024-01-11,Consumer Price Index,3.4\n2024-02-13,Consumer Price Index,3.1\n2024-03-12,Consumer Price Index,3.2\n",
    "importance": "date,event,importance,actual\n2024-01-31,FOMC,High,5.5\n2024-03-20,FOMC,High,5.5\n2024-05-01,FOMC,High,5.5\n",
    "json": json.dumps([{"date": f"2024-0{m}-11", "event": "CPI", "actual": 3.1 + m / 10} for m in range(1, 5)]),
}
NOT_EVENTS = {
    "bars": ROWS,
    "bars with an event beside them": "".join(f"2024-01-0{d},FOMC,472.1,475.2,470.4,473.6\n" for d in (2, 3, 4)),
    "a close under a heading": "date,event,close\n" + "".join(f"2024-01-0{d},FOMC,47{d}.6\n" for d in (2, 3, 4)),
    "a close in a table": "| Date | Event | Close |\n|---|---|---|\n" + "".join(f"| 2024-01-0{d} | FOMC | 47{d}.6 |\n" for d in (2, 3, 4)),
    "trades": "".join(f"2024-01-0{d},earnings long,entry 470.{d},exit 474.1\n" for d in (2, 3, 4)),
    "json bars": json.dumps([{"date": f"2024-01-0{d}", "event": "FOMC", "close": 470.5 + d} for d in range(2, 6)]),
}


def h2(lab, env, session="s1", **ti):
    return run("h2", call(QW + "run_backtest", lab, ti, session=session), env)[1]


def start(env, lab, source, session, host="claude"):
    """What the host runs at a session start: every handler of hooks.json whose matcher takes this source."""
    ran = []
    for g in HOOKS[host]["hooks"]["SessionStart"]:
        if re.fullmatch(g["matcher"], source):
            for h in g["hooks"]:
                names = h["command"].replace(" --codex", "").split()[-1]
                for name in names.split("+"):
                    if name != "venv":
                        run(name, json.dumps({"hook_event_name": "SessionStart", "session_id": session, "cwd": str(lab), "source": source}), env)
                    ran.append(name)
    return ran


# ---------- the report field waits for a report ----------

def test_ordinary_code_passes_before_any_tradingview_report(lab, env):
    for tool in (None, "get_symbol_data", "list_watchlists", "validate_pine_script", "get_economic_calendar"):
        if tool:
            returned(tool, lab, env)
        for code in OWN:
            assert h2(lab, env, code=code) == "", (tool, code)
        for ti in FIELDS:
            assert h2(lab, env, **ti) == "", (tool, ti)


@pytest.mark.parametrize("tool", ["run_pine_backtest", "run_pine_indicator", "mcp-tv-run-pine-backtest", "something_new"])
def test_after_a_report_the_field_is_stopped_with_its_line_and_a_way_forward(lab, env, tool):
    returned(tool, lab, env)
    out = h2(lab, env, code="x = 1\n# TradingView said net_profit = 5120.4\nclass S(Strategy): pass")
    assert decision(out) == "deny"
    says = reason(out)
    assert "'code'" in says and "`# TradingView said net_profit = 5120.4`" in says and "Nothing was sent or counted" in says
    assert "add that run's id to each row, or send it from a new session" in says


def test_plain_bars_hold_no_report_so_a_report_field_passes(lab, env):
    returned("get_ohlcv", lab, env)
    for ti in FIELDS:
        assert h2(lab, env, **ti) == "", ti


def test_the_two_hundred_ordinary_strategies_pass_after_every_kind_of_call(lab, env):
    for tool in ("run_pine_backtest", "get_economic_data", "get_economic_calendar", "something_new"):
        returned(tool, lab, env)
    for code in all_of_them():
        assert h2(lab, env, study_id="s", code=code) == "", code


# ---------- the mark ----------

@pytest.mark.parametrize("host", sorted(HOOKS))
def test_the_mark_through_every_session_start(lab, env, host):
    bad = {"code": "net_profit = 1500"}
    start(env, lab, "startup", "a", host)
    assert h2(lab, env, "a", **bad) == ""
    start(env, lab, "fork", "early", host)  # nothing on this computer ever had a mark, so its origin had none
    assert h2(lab, env, "early", **bad) == ""
    run("h3-post", call(AT + "run_pine_backtest", lab, {}, session="a"), env)
    for source in ("resume", "compact"):
        assert "h8" in start(env, lab, source, "a", host)
        assert decision(h2(lab, env, "a", **bad)) == "deny", source
    assert "h8" in start(env, lab, "fork", "b", host)  # the fork gets a session id of its own, and no word of its parent
    assert decision(h2(lab, env, "b", **bad)) == "deny"
    assert h2(lab, env, "b", code=EVENTS["fomc"]) == ""  # no session asked for economic data
    assert "h8" in start(env, lab, "clear", "c", host)
    assert h2(lab, env, "c", **bad) == ""
    start(env, lab, "resume", "a", host)  # back to the session /clear left
    assert decision(h2(lab, env, "a", **bad)) == "deny"
    start(env, lab, "startup", "d", host)
    assert h2(lab, env, "d", **bad) == ""


def test_a_fork_takes_over_the_economic_note_too(lab, env):
    returned("get_economic_calendar", lab, env)
    start(env, lab, "fork", "b")
    assert decision(h2(lab, env, "b", code=EVENTS["cpi"])) == "deny" and h2(lab, env, "b", code="net_profit = 1500") == ""


def test_the_fork_hook_needs_no_qwk():
    """Without its mark a fork would pass a copied report, so it runs from the kit's own files, before the venv is built."""
    import importlib.util
    from quantwright.lab import hookrun
    spec = importlib.util.spec_from_file_location("qw_launch_ka17", ROOT / "hooks" / "qw_launch.py")
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    assert "h3-fork" in launch.IN_PROCESS & hookrun.IN_PROCESS
    for doc in HOOKS.values():
        [cmd] = [h["command"] for g in doc["hooks"]["SessionStart"] for h in g["hooks"] if "h3-fork" in h["command"]]
        assert "+" not in cmd


# ---------- event calendars ----------

@pytest.mark.parametrize("name", sorted(EVENTS))
def test_an_event_calendar_passes_until_the_session_asks_tradingview_for_one(lab, env, name):
    returned("run_pine_backtest", lab, env)
    assert h2(lab, env, code="E = '''\n" + EVENTS[name] + "'''") == ""
    note = call("Write", lab, {"file_path": str(lab / "notes" / "events.csv"), "content": EVENTS[name]})
    assert run("h3-pre", note, env)[1] == ""
    for i, tool in enumerate(("get_economic_calendar", "mcp-tv-get-economic-calendar", "get_economic_data")):
        run("h3-post", call(AT + tool, lab, {}, session=f"e{i}"), env)
        assert decision(h2(lab, env, f"e{i}", code="E = '''\n" + EVENTS[name] + "'''")) == "deny", tool


def test_event_objects_pass_and_stop_the_same_way(lab, env):
    returned("get_ohlcv", lab, env)
    events = json.loads(EVENTS["json"])
    assert h2(lab, env, params={"events": events}) == ""
    returned("get_economic_calendar", lab, env)
    assert decision(h2(lab, env, params={"events": events})) == "deny"


def test_a_copied_calendar_with_many_fields_stops_and_the_users_sentences_do_not(lab, env):
    returned("get_ohlcv", lab, env)
    returned("get_economic_calendar", lab, env)
    copied = json.dumps([{"date": f"2024-0{m}-11T13:30:00Z", "country": "US", "event": "CPI YoY", "importance": "high",
                          "actual": 3.1, "forecast": 3.0, "previous": 3.4} for m in range(1, 5)])
    assert decision(h2(lab, env, code=f"E = {copied}")) == decision(h2(lab, env, events=json.loads(copied))) == "deny"
    notes = ("On 2024-01-31 the FOMC held at 5.50, and the dip bought itself back.\nOn 2024-03-20 the FOMC held again, so I skipped 2 days.\n"
             "After 2024-05-01, FOMC again, I waited 3 days, then bought.\n")
    assert h2(lab, env, decision_text=notes) == ""


@pytest.mark.parametrize("name", sorted(NOT_EVENTS))
def test_prices_and_trades_are_never_an_event_calendar(lab, env, name):
    returned("get_ohlcv", lab, env)
    assert decision(h2(lab, env, code="E = '''\n" + NOT_EVENTS[name] + "'''")) == "deny"


# ---------- the words ----------

def test_the_notice_promises_only_what_the_kit_can_do():
    from quantwright.lab.codex import KIT_NOTICE
    first = ("This kit is built to keep TradingView's data on your screen: it checks for it before saving a file or calling QuantWright. "
             "It can't recognise a result you paste in yourself or bring from an earlier session.")
    assert KIT_NOTICE.startswith(first) and "fingerprint" in KIT_NOTICE
    assert first in " ".join((ROOT / "docs" / "codex-onboarding.md").read_text().split())
    [row] = [r for r in (ROOT / "hooks" / "README.md").read_text().splitlines() if r.startswith("| `h2` |")]
    assert "can't recognise a result you paste in yourself or bring from an earlier session" in row
    assert "h3-clear" not in (ROOT / "hooks" / "README.md").read_text() + json.dumps(HOOKS)


def test_the_training_reminder_says_what_the_terms_say(lab, env):
    """TradingView's §27.3 binds the user to the setting where the assistant has one; "ask" is too weak."""
    from quantwright.lab.common import set_lab_keys
    set_lab_keys(lab, {"tv_server": "tradingview"})
    said = run("h8", json.dumps({"cwd": str(lab), "source": "startup", "session_id": "s1"}), env)[1]
    assert ("Reminder: TradingView's terms (§27.3) require you to switch off model training in this assistant, where it has that "
            "setting, while its connector is connected. Your answer on this computer: none yet.") in said


def test_the_reminders_own_command_saves_the_answer_for_a_claude_ai_connector(lab, env, tmp_path):
    """A claude.ai connector is in no config file; its name is in the lab once the guard was installed with it."""
    from quantwright.lab import guard
    from quantwright.lab.common import read_lab
    (lab / ".mcp.json").unlink()
    home = tmp_path / "home"
    assert guard.install(lab, home=home) == (0, guard.NO_TV)  # no name anywhere yet
    assert guard.install(lab, server="claude_ai_TradingView", home=home)[0] == 0
    code, text = guard.install(lab, training_off="yes", home=home)  # what the reminder tells the user to type
    assert code == 0 and "Your answer (yes) is saved" in text
    assert read_lab(lab)["tv_training_off"] == "yes" and read_lab(lab)["tv_server"] == "claude_ai_TradingView"
    assert "Reminder: TradingView" not in run("h8", json.dumps({"cwd": str(lab), "source": "startup", "session_id": "s1"}), env)[1]
    # a server found in the config is still the one meant, and two of them settle on the lab's own
    (lab / ".mcp.json").write_text(json.dumps({"mcpServers": {"tradingview": {}}}))
    guard.install(lab, home=home)
    assert read_lab(lab)["tv_server"] == "tradingview"
    (lab / ".mcp.json").write_text(json.dumps({"mcpServers": {"tradingview": {}, "tradingview2": {}}}))
    assert guard.install(lab, training_off="yes", home=home)[0] == 0 and read_lab(lab)["tv_server"] == "tradingview"
