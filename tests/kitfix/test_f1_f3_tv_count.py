# SPDX-License-Identifier: MIT
"""Claude Code 2.1.345's permission dialog shows the matching settings rule, not the hook's
reason, so the count line also goes to the agent as `additionalContext` (a PreToolUse hookSpecificOutput field next to
permissionDecision in 2.1.345's own hook reference). The try number counts runs only: an edit H10 logged as
"edited, not run" is not a try (the kit's definition: debrief.py, LAB.md "Every distinct version of a rule you test")."""
import datetime as dt
import json
import sys
from pathlib import Path

from quantwright.lab import hooks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
from k2_fixtures import PINE, call, context, decision, env_for, make_lab, reason  # noqa: E402

NOW = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc)
TV = "mcp__mcp-tradingview__mcp-tv-run-pine-backtest"


def test_f1_the_count_line_also_reaches_the_agent_beside_the_ask(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    out = hooks.run("h1-pre", call(TV, lab, {"code": PINE}), env_for(tmp_path), NOW)[1]
    assert decision(out) == "ask"
    assert context(out) == reason(out)
    assert context(out).startswith("This runs a backtest in TradingView. Our count of TradingView calls from this machine today (UTC): 0. Your plan's "
                                   "limit is 10 a day. This call counts as try 1")


def test_f3_an_edit_that_never_ran_is_not_a_try(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    env = env_for(tmp_path)
    pine = lab / "pine" / "s.pine"
    pine.parent.mkdir()
    for n in range(2):  # two saves of the script, neither run: they once made the first call "try 3"
        pine.write_text(PINE + f"// {n}\n")
        hooks.run("h10", call("Write", lab, {"file_path": str(pine)}), env, NOW)
    raw = call(TV, lab, {"code": PINE})
    assert "This call counts as try 1 " in reason(hooks.run("h1-pre", raw, env, NOW)[1])
    hooks.run("h9", raw, env, NOW)  # the call ran: H9 logs it as a version
    assert "This call counts as try 2 " in reason(hooks.run("h1-pre", call(TV, lab, {"code": PINE + "//x"}), env, NOW)[1])


def test_f3_one_definition_the_count_line_the_band_and_h1_agree(tmp_path):
    """A try is a run whose result came back. One event log with two runs that came back (H9 logs a
    TradingView call that returned), two edits never run (H10), and a failed call (PostToolUseFailure runs h1-post
    only: it counts against the day's calls, never as a try). All three say 2."""
    from quantwright.lab import band, graph
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    env = env_for(tmp_path)
    pine = lab / "pine" / "s.pine"
    pine.parent.mkdir()
    for n in range(2):
        pine.write_text(PINE + f"// edit {n}\n")
        hooks.run("h10", call("Write", lab, {"file_path": str(pine)}), env, NOW)
    for n in range(2):
        hooks.run("h9", call(TV, lab, {"code": PINE + f"// run {n}\n"}), env, NOW)
    hooks.run("h1-post", call(TV, lab, {"code": PINE + "// failed\n"}), env, NOW)
    assert graph.count_line(lab).endswith(", 2 logged on your machine")
    assert "· 2 logged)" in band.band(lab, env, NOW)
    assert "This call counts as try 3 " in reason(hooks.run("h1-pre", call(TV, lab, {"code": PINE}), env, NOW)[1])
