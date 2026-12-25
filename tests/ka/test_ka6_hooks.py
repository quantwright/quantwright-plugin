# SPDX-License-Identifier: MIT
"""Item 6: the hooks ask or refuse only for a reason. h1 asks before a TradingView call that changes something, before a tool
the kit doesn't know, and before a backtest; h2 and h3 look for TradingView data, never for a word; the inbox hook keeps
only vendor files out; the version-budget stop and the kill-tester's command list are gone; run-note reads loops."""
from __future__ import annotations

import datetime as dt
import fnmatch
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from k2_fixtures import PINE, QW, ROOT, call, context, decision, env_for, make_lab, reason  # noqa: E402
from ordinary_strategies import all_of_them  # noqa: E402

from quantwright import runner  # noqa: E402
from quantwright.lab import guard, hooks  # noqa: E402

NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.timezone.utc)
AT = "mcp__tradingview__"
HOSTED = "mcp-tv-"
ROWS = "2024-01-02,472.16,473.67,470.49,472.65\n2024-01-03,470.43,471.19,468.17,468.79\n2024-01-04,468.30,470.96,467.05,467.28\n"


@pytest.fixture
def lab(tmp_path):
    return make_lab(tmp_path / "lab", tv_plan="Essential")


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def run(name, raw, env, **kw):
    return hooks.run(name, raw, env, NOW, **kw)


def returned(tool, lab, env):
    """The tool's call came back in this session."""
    run("h3-post", call(AT + tool, lab, {}), env)


def names(tool):
    return tool, HOSTED + tool.replace("_", "-")


# ---------- h1 ----------

@pytest.mark.parametrize("tool", sorted(guard.WRITE_TOOLS))
def test_h1_asks_before_every_call_that_changes_something(lab, env, tool):
    for name in names(tool):
        assert decision(run("h1-pre", call(AT + name, lab, {}, permission_mode="default"), env)[1]) == "ask", name


def test_h1_asks_before_a_backtest_and_before_a_tool_it_does_not_know(lab, env):
    for name in (*names("run_pine_backtest"), "send_order_to_broker", "mcp-tv-share-layout"):
        assert decision(run("h1-pre", call(AT + name, lab, {}), env)[1]) == "ask", name


@pytest.mark.parametrize("tool", sorted(guard.READ_ONLY_TOOLS - {"run_pine_backtest"}))
def test_h1_leaves_a_read_only_call_to_the_users_own_rules(lab, env, tool):
    for name in names(tool):
        out = run("h1-pre", call(AT + name, lab, {}, permission_mode="default"), env)[1]
        if tool == "run_pine_indicator":  # it runs a script, so it is logged as a try, and says so
            assert decision(out) is None and "counts as try" in context(out), name
        else:
            assert out == "", name


def test_h1_calls_only_a_run_a_try(lab, env):
    for tool, a_try in (("run_pine_backtest", True), ("create_alert", False), ("update_pine_script", False)):
        assert ("counts as try" in reason(run("h1-pre", call(AT + tool, lab, {}), env)[1])) is a_try, tool
    out = run("h1-pre", call(AT + "get_ohlcv", lab, {}), env, codex=True)[1]
    assert "Our count of TradingView calls" in context(out) and "try" not in context(out)


def test_a_compile_check_is_no_version(lab, env):
    from quantwright.lab import graph
    run("h9", call(AT + "validate_pine_script", lab, {"source": PINE}), env)
    assert graph.tries(lab) == 0
    run("h9", call(AT + "run_pine_backtest", lab, {"source": PINE}), env)
    assert graph.tries(lab) == 1


def test_h1_with_nobody_there_a_read_only_call_is_still_refused(lab, env):
    raw = call(AT + "get_ohlcv", lab, {}, permission_mode="dontAsk")
    assert decision(run("h1-pre", raw, env)[1]) == "deny"
    assert decision(run("h1-pre", call(AT + "get_ohlcv", lab, {}), dict(env, CLAUDE_CODE_ENTRYPOINT="sdk-cli"))[1]) == "deny"


# ---------- the settings rules ----------

def test_the_ask_rules_cover_every_write_and_backtest_and_no_read(tmp_path, lab):
    assert guard.install(lab, server="claude_ai_TradingView", home=tmp_path)[0] == 0
    ask = json.loads((lab / ".claude" / "settings.json").read_text())["permissions"]["ask"]
    at = "mcp__claude_ai_TradingView__"

    def asks(tool):
        return any(fnmatch.fnmatchcase(at + tool, rule) for rule in ask)
    for tool in guard.WRITE_TOOLS | {"run_pine_backtest"}:
        assert all(map(asks, names(tool))), tool
    for tool in guard.READ_ONLY_TOOLS - {"run_pine_backtest"}:
        assert not any(map(asks, names(tool))), tool
    assert not guard.READ_ONLY_TOOLS & guard.WRITE_TOOLS


def test_a_lab_with_the_old_rule_is_told_and_the_next_install_swaps_it(tmp_path, lab):
    from quantwright.lab.common import read_lab, set_lab_keys
    path = lab / ".claude" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"permissions": {"ask": ["Bash(rm *)", AT + "*"]}}))
    set_lab_keys(lab, {"tv_server": "tradingview", "guard_rule": AT + "*", "guard_added": True})
    on, line = guard.guard_on(lab, tmp_path)
    assert on and "asks before every call, quotes too" in line and "qwk lab guard install" in line
    (lab / ".mcp.json").write_text(json.dumps({"mcpServers": {"tradingview": {}}}))
    guard.install(lab, home=tmp_path)
    ask = json.loads(path.read_text())["permissions"]["ask"]
    assert AT + "*" not in ask and ask[0] == "Bash(rm *)" and AT + "*backtest*" in ask
    assert guard.guard_on(lab, tmp_path) == (True, "TradingView guard: on") and read_lab(lab)["guard_rule"] == ""
    guard.remove(lab)
    assert json.loads(path.read_text())["permissions"]["ask"] == ["Bash(rm *)"]


# ---------- h2 and h3: the shape, never a word ----------

FIELDS = [{"net_profit": 1234}, {"netProfit": "12.4%"}, {"notes": "Net Profit: 12%"}, {"notes": "Net Profit 12%"},
          {"notes": '{"grossLoss": -120.5}'}, {"notes": "plan: totalClosedTrades 40"}, {"label": "Percent Profitable 61%"},
          {"code": "# TradingView said net_profit = 5120.4\nclass S(Strategy): pass"}, {"a": {"b": [{"netProfit": 5}]}},
          {"net_profit: 1234": True}, {"brand_new_field": "Total Closed Trades | 40"}]
HONEST = [{"decision_text": "keep it if Net Profit after costs is above zero"},
          {"code": "# seen in the Strategy Tester\nclass S(Strategy): pass"}, {"primary_measure": "netProfit"},
          {"name": "STD;Supertrend"}, {"brand_new_field": "red"}, {"code": "net_profit = 0\nfor t in trades: net_profit += t.pnl"}]


@pytest.mark.parametrize("ti", FIELDS, ids=lambda t: str(t)[:40])
def test_after_a_report_a_field_with_its_value_never_goes_to_our_server(lab, env, ti):
    returned("run_pine_backtest", lab, env)
    assert decision(run("h2", call(QW + "create_study", lab, {"name": "x", **ti}), env)[1]) == "deny"


@pytest.mark.parametrize("ti", HONEST, ids=lambda t: str(t)[:40])
def test_naming_a_measure_or_a_new_field_goes_through(lab, env, ti):
    returned("run_pine_backtest", lab, env)
    assert run("h2", call(QW + "create_study", lab, ti), env)[1] == ""


def test_copied_rows_are_refused_only_after_a_call_that_returned_a_series(lab, env):
    own_trades = {"trades": [{"side": "long", "entry": f"2024-01-0{d}", "entry_price": 470.1 + d} for d in range(2, 7)]}
    calls = [call(QW + "compare_trades", lab, own_trades), call(QW + "run_backtest", lab, {"code": "DATA = '''" + ROWS + "'''"})]
    for tool in (None, "get_symbol_data", "list_watchlists", "validate_pine_script"):
        if tool:
            returned(tool, lab, env)
        assert [run("h2", raw, env)[1] for raw in calls] == ["", ""], tool
    returned("get_ohlcv", lab, env)
    assert [decision(run("h2", raw, env)[1]) for raw in calls] == ["deny", "deny"]
    assert run("h2", json.dumps({**json.loads(calls[0]), "session_id": "after-clear"}), env)[1] == ""


@pytest.mark.parametrize("tool", ["get_ohlcv", "get_economic_data", "run_pine_indicator", "run_pine_backtest",
                                  "mcp-tv-get-ohlcv", "something_new"])
def test_h3_keeps_the_data_out_and_lets_everything_else_be_saved(lab, env, tool):
    returned(tool, lab, env)

    def write(rel, text):
        return run("h3-pre", call("Write", lab, {"file_path": str(lab / rel), "content": text}), env)[1]
    for text in (ROWS,
                 json.dumps([{"time": 1704153600 + 86400 * i, "close": 470.5 + i} for i in range(4)]),
                 "| Trade | Entry | Exit | Profit |\n|---|---|---|---|\n" + "".join(
                     f"| {i} | 2024-01-0{i} 09:30 | 2024-01-0{i} 15:55 | {40.5 * i} |\n" for i in range(1, 5))):
        for rel in ("research/notes/x.md", "notes/bars.csv", "research/ideas/a.py", "research/studies/a/question.md"):
            out = write(rel, text)
            shown = reason(out).split("`")[1]
            text_is = hooks.H3_TRADES if "Entry" in text and tool in ("run_pine_indicator", "run_pine_backtest", "get_economic_data", "something_new") else hooks.H3_SERIES
            assert decision(out) == "deny" and reason(out) == text_is.format(line=shown, fork=""), (rel, text[:30])
            assert shown.rstrip("…") in " ".join(text.split()), shown
        assert write("src/x.md", text) == ""
    for text in ("I think the dip entry is too early. Try it on 2024-01-05 and 2024-01-09.", PINE, "x", all_of_them()[7]):
        assert write("research/notes/x.md", text) == "", text[:30]


def test_h3_reads_only_what_an_edit_adds(lab, env):
    returned("get_ohlcv", lab, env)
    path = str(lab / "research" / "x.md")
    assert run("h3-pre", call("Edit", lab, {"file_path": path, "old_string": ROWS, "new_string": "gone"}), env)[1] == ""
    assert decision(run("h3-pre", call("Edit", lab, {"file_path": path, "old_string": "a", "new_string": ROWS}), env)[1]) == "deny"
    many = {"file_path": path, "edits": [{"old_string": ROWS, "new_string": "a"}, {"old_string": "b", "new_string": ROWS}]}
    assert decision(run("h3-pre", call("MultiEdit", lab, many), env)[1]) == "deny"
    patch = "*** Begin Patch\n*** Update File: research/x.md\n" + "".join(f"{{}}{r}\n" for r in ROWS.split()) + "*** End Patch"
    for sign, want in (("-", None), ("+", "deny")):
        assert decision(run("h3-pre", call("apply_patch", lab, {"command": patch.replace("{}", sign)}), env)[1]) == want


def test_two_hundred_ordinary_strategies_pass_both(lab, env):
    returned("run_pine_backtest", lab, env)
    codes = all_of_them()
    assert len(set(codes)) == 200
    for code in codes:
        assert run("h2", call(QW + "run_backtest", lab, {"study_id": "s", "code": code}), env)[1] == "", code
        assert run("h3-pre", call("Write", lab, {"file_path": str(lab / "research" / "ideas" / "a.py"), "content": code}), env)[1] == "", code


# ---------- the inbox: only a vendor's file ----------

def _dataset(env, name, row, text):
    home = Path(env["QWK_HOME"])
    sha = hooks.sha256_hex(text)
    (home / "raw").mkdir(parents=True, exist_ok=True)
    (home / "raw" / sha).write_text(text)
    d = home / "datasets" / name / "v1"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"licence_row": row, "recipe_run": {"raw_sha256": sha}}))
    return home / "raw" / sha


def test_the_inbox_hook_stops_only_a_vendor_file_its_licence_keeps_out(lab, env):
    home = Path(env["QWK_HOME"])
    own, broker, allowed = (_dataset(env, n, r, n * 9) for n, r in (("own", "unknown"), ("mt5", "broker_statement"), ("kb", "kibot")))
    vendor = _dataset(env, "db", "databento", "vendor rows")
    (home / "inbox").mkdir()
    (home / "inbox" / "mine.csv").write_text("my rows")
    (home / "inbox" / "es.csv").write_text("vendor rows")

    def says(tool, ti):
        return run("inbox", call(tool, lab, ti), env)[1]
    for p in (own, broker, allowed, home / "inbox" / "mine.csv", home / "inbox" / "new.csv"):
        assert says("Read", {"file_path": str(p)}) == says("Bash", {"command": f"head -5 {p}"}) == "", p
    for p in (vendor, home / "inbox" / "es.csv"):
        for tool, ti in (("Read", {"file_path": str(p)}), ("Bash", {"command": f"head -5 {p}"}), ("Grep", {"pattern": "x", "path": str(p.parent)}),
                         ("Bash", {"command": f"cat {p.parent}/*"}), ("Bash", {"command": f"qwk data peek {p} | cat {p}"})):
            assert decision(says(tool, ti)) == "deny" and "Databento" in reason(says(tool, ti)), (tool, ti)
        for cmd in (f"qwk data peek {p}", f"ls {p.parent}", f"cp a.csv {home}/inbox/", f"python bt.py {p}"):
            assert says("Bash", {"command": cmd}) == "", cmd


def test_the_users_own_copy_of_a_vendor_file_is_kept_out_too_wherever_it_lies(lab, env):
    _dataset(env, "db", "databento", "vendor rows")
    _dataset(env, "own", "unknown", "my own row!")  # as long as the vendor's
    (lab / "my data").mkdir()
    for name in ("vendor.csv", "my data/es 1.csv"):
        (lab / name).write_text("vendor rows")
    (lab / "mine.csv").write_text("my own row!")

    def says(tool, ti):
        return run("inbox", call(tool, lab, ti), env)[1]
    for tool, ti in (("Read", {"file_path": str(lab / "vendor.csv")}), ("Read", {"file_path": str(lab / "my data" / "es 1.csv")}),
                     ("Grep", {"pattern": "2015", "path": str(lab / "vendor.csv")}), *(("Bash", {"command": c}) for c in (
                         "head -51 vendor.csv", "ls; cat vendor.csv | head", "head *.csv", "cd 'my data' && head 'es 1.csv'", "cat 'my data/es 1.csv'",
                         "grep -E '2020-01|2020-02' vendor.csv", "awk -F, '{print $1; print $5}' vendor.csv", "sed -n '1p;5p' vendor.csv", "cat<vendor.csv",
                         "cat [v]endor.csv", "sort -r vendor.csv", "tac vendor.csv", "column -s, -t vendor.csv", 'awk "{print \\"a;b\\"; print}" vendor.csv',
                         "# don't print it all\nhead vendor.csv", "cd 'my data'; grep -E 'a|b' 'es 1.csv'"))):
        assert decision(says(tool, ti)) == "deny" and "own copy too" in reason(says(tool, ti)), (tool, ti)
    for tool, ti in (("Read", {"file_path": str(lab / "mine.csv")}), ("Grep", {"pattern": "def ", "path": str(lab)}), *(("Bash", {"command": c}) for c in (
            "head mine.csv", "python3 bt.py vendor.csv", "qwk data peek vendor.csv", "wc -l vendor.csv", "ls -la", "grep -rn def .", "grep -E 'a|b' mine.csv", "echo 'x; y' | python3 bt.py vendor.csv", "sed -n 1,5p gone.csv"))):
        assert says(tool, ti) == "", (tool, ti)


# ---------- the rest ----------

def test_a_reveal_before_the_guess_is_a_note(lab, env):
    out = run("learn-reveal", call("Bash", lab, {"command": "qwk learn reveal SIM-0001"}), env)[1]
    assert decision(out) is None and "guess" in context(out)


def test_the_budget_stop_and_the_kill_testers_command_list_are_gone():
    assert not {"stop-budget", "kill-tester-bash"} & set(hooks.HANDLERS)
    text = (ROOT / "hooks" / "hooks.json").read_text() + (ROOT / "hooks" / "README.md").read_text()
    assert "stop-budget" not in text and "kill-tester" not in text
    assert "version_budget" not in (ROOT / "templates" / "lab" / "lab.toml.template").read_text()


@pytest.mark.parametrize("cmd,direct", [
    ("for n in 10 20 50; do python backtest.py --n $n; done", True),
    ("for n in 10 20\ndo\n  python backtest.py --n $n\ndone", True),
    ("if [ -f x ]; then python3 backtest.py; else ./backtest.py; fi", True),
    ("while true; do qwk run -- python backtest.py; done", False),
    ("for f in backtest.py; do wc -l $f; done", False),
])
def test_run_note_reads_loops_and_conditions(cmd, direct):
    assert runner.direct_call(cmd, "python backtest.py") is direct
