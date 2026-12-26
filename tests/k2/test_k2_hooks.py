# SPDX-License-Identifier: MIT
"""The hooks one by one, and the inbox-read hook.

Each guard has a must-fail case: a planted handler that lets the blocked call through fails the same check.
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import pytest

from quantwright.lab import graph, hooks
from quantwright.lab.hooks import Result

from k2_fixtures import PINE, QW, ROOT, TV, call, context, decision, env_for, make_lab, reason, snapshot

NOW = dt.datetime(2026, 11, 26, 9, 0, tzinfo=dt.timezone.utc)
LAB_PY = sorted((ROOT / "quantwright" / "lab").glob("*.py")) + sorted((ROOT / "hooks").glob("*.py"))


@pytest.fixture
def lab(tmp_path):
    return make_lab(tmp_path / "lab", tv_plan="Essential")


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def run(name, raw, env, now=NOW, **kw):
    return hooks.run(name, raw, env, now, **kw)


# ---------- the guard checks, with their planted twins ----------

def blocks(handler, raw, env, now=NOW, want=("deny",)):
    code, out, err = handler(raw, env, now)
    return code == 2 or decision(out) in want


def _planted_pass(raw, env, now):
    return Result()


# ---------- never "allow" ----------

def test_no_hook_source_holds_an_allow_literal():
    """Static: no string constant "allow" in any hook module or script."""
    for p in LAB_PY:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        consts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        assert "allow" not in [c.strip().lower() for c in consts], p
    for p in (ROOT / "hooks").iterdir():
        if p.suffix in ("", ".json") and p.is_file():
            assert not re.search(r"""["']allow["']""", p.read_text(encoding="utf-8")), p


def test_static_check_catches_a_planted_allow(tmp_path):
    planted = 'def h(ev):\n    return {"permissionDecision": "allow"}\n'
    consts = [n.value for n in ast.walk(ast.parse(planted)) if isinstance(n, ast.Constant)]
    assert "allow" in consts


def test_at_runtime_no_handler_answers_allow_on_any_call(lab, env):
    calls = [call(t, lab, ti) for t, ti in [
        (TV, {"source": PINE}), ("mcp__tradingview__validate_pine_script", {"source": PINE}),
        (QW + "create_study", {"name": "x"}), (QW + "run_backtest", {"study_id": "s", "code": "c"}),
        ("Write", {"file_path": str(lab / "research" / "a.md"), "content": "x"}),
        ("Read", {"file_path": "/etc/hosts"}), ("Bash", {"command": "ls"}), ("ExitPlanMode", {"plan": "p"})]]
    for name in hooks.HANDLERS:
        for raw in calls + ["", "{", "[]", "null"]:
            for codex in (False, True):
                code, out, err = run(name, raw, env, codex=codex)
                assert decision(out) in (None, "ask", "deny") if out.strip().startswith("{") else True
                assert '"allow"' not in out


# ---------- H1 ----------

def test_h1_reason_has_exact_counts_and_says_today_utc(lab, env):
    raw = call(TV, lab, {"source": PINE})
    code, out, _ = run("h1-pre", raw, env)
    assert decision(out) == "ask"
    assert reason(out).startswith("This runs a backtest in TradingView. Our count of TradingView calls from this machine today (UTC): 0. Your plan's "
                                  "limit is 10 a day. This call counts as try 1")
    for _ in range(7):
        run("h1-post", raw, env)
    assert "today (UTC): 7." in reason(run("h1-pre", raw, env)[1])


def test_h1_a_denied_prompt_leaves_the_counter_and_a_new_utc_day_resets_it(lab, env):
    raw = call(TV, lab, {"source": PINE})
    run("h1-post", raw, env)
    for _ in range(3):
        run("h1-pre", raw, env)  # asked, then denied by the user: no PostToolUse
    assert "today (UTC): 1." in reason(run("h1-pre", raw, env)[1])
    tomorrow = dt.datetime(2026, 11, 27, 0, 0, tzinfo=dt.timezone.utc)
    assert "today (UTC): 0." in reason(run("h1-pre", raw, env, tomorrow)[1])


def test_h1_failures_count_and_over_the_cap_still_asks(lab, env):
    raw = call(TV, lab, {"source": PINE})
    for _ in range(10):
        run("h1-post", raw, env)  # PostToolUseFailure runs the same handler
    out = run("h1-pre", raw, env)[1]
    assert decision(out) == "ask"
    assert reason(out).startswith("This runs a backtest in TradingView. Your plan's daily limit is probably used up (10 of 10 by our count). "
                                  "TradingView's own count is the official one.")
    cx = run("h1-pre", raw, env, codex=True)[1]  # Codex can't ask: it says the same and lets the call go
    assert decision(cx) is None and "Your plan's daily limit is probably used up" in cx


def test_h1_no_plan_typed_and_codex_under_the_cap(tmp_path, env):
    lab = make_lab(tmp_path / "np")
    out = run("h1-pre", call(TV, lab, {"source": PINE}), env)[1]
    assert "Your plan's daily limit: not entered." in reason(out)
    cx = json.loads(run("h1-pre", call(TV, lab, {"source": PINE}), env, codex=True)[1])["hookSpecificOutput"]
    assert "permissionDecision" not in cx  # plan L1 test 3: under the cap Codex gets the count as context, no ask
    assert "Your plan's daily limit: not entered." in cx["additionalContext"]


def test_h1_repeat_within_an_hour_warns_about_compile_timeout(lab, env):
    raw = call(TV, lab, {"source": PINE})
    run("h1-post", raw, env, NOW)
    r = reason(run("h1-pre", raw, env, NOW + dt.timedelta(minutes=12))[1])
    assert "Same script as 12 minutes ago. If it hit compile_timeout, don't retry: repeats can block your Pine " \
           "for an hour." in r
    assert "Same script" not in reason(run("h1-pre", raw, env, NOW + dt.timedelta(minutes=61))[1])
    other = call(TV, lab, {"source": PINE + "//x"})
    assert "Same script" not in reason(run("h1-pre", other, env, NOW + dt.timedelta(minutes=5))[1])


def test_h1_asks_before_a_free_tool_gets_the_same_script_twice(lab, env):
    raw = call("mcp__tradingview__validate_pine_script", lab, {"source": PINE})
    def answer(minutes):
        out = run("h1-pre", raw, env, NOW + dt.timedelta(minutes=minutes))[1]
        return json.loads(out)["hookSpecificOutput"].get("permissionDecision") if out else None
    assert answer(0) is None
    run("h1-post", raw, env, NOW)
    assert answer(12) == "ask" and answer(61) is None


def test_h1_ignores_other_servers(lab, env):
    assert run("h1-pre", call(QW + "run_backtest", lab, {}), env)[1] == ""
    assert run("h1-pre", call("mcp__github__create_issue", lab, {}), env)[1] == ""


def test_h1_must_ask_and_a_planted_pass_fails(lab, env):
    raw = call(TV, lab, {"source": PINE})
    assert blocks(lambda r, e, n: run("h1-pre", r, e, n), raw, env, want=("ask",))
    assert not blocks(_planted_pass, raw, env, want=("ask",))


# ---------- H2 ----------

@pytest.mark.parametrize("tool,ti,field", [
    ("create_study", {"name": "Net Profit: 12%"}, "name"),
    ("create_study", {"name": "x", "net_profit": 1234}, "net_profit"),
    ("run_backtest", {"study_id": "s", "code": "c", "label": "Percent Profitable 61%"}, "label"),
    ("create_study", {"name": "x", "decision_text": "plan: totalClosedTrades 40"}, "decision_text"),
    ("compare_trades", {"trades": [{"side": "long", "entry": "2024-01-02", "netProfit": 5}]}, "trades"),
])
def test_h2_denies_tradingview_shaped_calls(lab, env, tool, ti, field):
    assert run("h2", call(QW + tool, lab, ti), env)[1] == ""  # no TradingView report in this session yet
    run("h3-post", call(TV, lab, {"source": PINE}), env)
    out = run("h2", call(QW + tool, lab, ti), env)[1]
    assert decision(out) == "deny"
    assert reason(out) == hooks.H2_RESULT.format(field=field, line=reason(out).split("`")[1], fork="")
    assert "Nothing was sent or counted" in reason(out)


def test_h2_passes_a_normal_call_and_writes_nothing(tmp_path, lab, env):
    before = snapshot(tmp_path)
    for tool, ti in [("create_study", {"name": "RSI 2 on QQQ", "hold_out": {"from": "2024-01-01"}}),
                     ("run_backtest", {"study_id": "s", "code": "class S(Strategy): pass", "symbol": "QQQ",
                                       "timeframe": "1d"}), ("describe_data", {})]:
        assert run("h2", call(QW + tool, lab, ti), env)[1] == ""
    run("h2", call(QW + "create_study", lab, {"name": "netProfit: 5"}), env)
    assert snapshot(tmp_path) == before


def test_h2_passes_every_field_the_server_takes(lab, env):
    """The pilot's bug: create_study with primary_measure was refused as 'TradingView output'."""
    for tool, ti in [
        ("create_study", {"name": "x", "primary_measure": "sharpe"}),
        ("create_study", {"name": "x", "primary_measure": "sharpe", "idempotency_key": "k", "prior_exposure": "none",
                          "predicted_probability": 0.4, "predicted_by": "human", "code_hash": "ab" * 32}),
        ("run_backtest", {"study_id": "s", "code": "c", "detail": "brief", "borrow_rate_per_year": 0.02}),
        # The server's portfolio runs take `symbols` and `rebalance` on run_backtest.
        ("run_backtest", {"study_id": "s", "code": "c", "symbols": ["SPY", "QQQ"], "rebalance": "monthly"}),
        ("get_result", {"run_id": "r", "detail": "brief", "measure": "sharpe"}),
        ("run_held_out_test", {"run_id": "r", "predicted": 0.8, "predicted_by": "human"}),
        ("freeze_strategy", {"run_id": "r", "decision_text": "keep"}),
        ("freeze_strategy", {"run_id": "r", "confirmation_id": "3f1c9a2e-7b41-4d0e-9c55-1a2b3c4d5e6f"}),
        ("get_series", {"series": "h15.fed_funds", "from": "2020-01-01"}),
    ]:
        assert run("h2", call(QW + tool, lab, ti), env)[1] == "", (tool, ti)


def test_h2_a_field_this_kit_does_not_know_goes_through(lab, env):
    assert run("h2", call(QW + "create_study", lab, {"name": "x", "colour": "red", "primary_measure": "netProfit"}), env)[1] == ""


def test_h2_malformed_stdin_fails_open(env):
    """A call h2 can't read goes ahead under Claude Code's own rules, with one line saying so."""
    for raw in ("", "{", "[]", json.dumps({"tool_name": QW + "create_study", "tool_input": "x"})):
        code, out, err = run("h2", raw, env)
        assert code == 0 and out == "" and err.startswith("QuantWright hook h2: couldn't run")


def test_h2_must_block_and_a_planted_pass_fails(lab, env):
    run("h3-post", call(TV, lab, {"source": PINE}), env)
    raw = call(QW + "create_study", lab, {"name": "net_profit=1234"})
    assert blocks(lambda r, e, n: run("h2", r, e, n), raw, env)
    assert not blocks(_planted_pass, raw, env)


# ---------- H3 ----------

BARS = "2024-01-02,472.16,472.65\n2024-01-03,470.43,468.79\n2024-01-04,468.30,467.28\n"


def test_h3_after_a_tradingview_series_its_rows_stay_out_of_notes_and_memory(tmp_path, lab, env):
    w = lambda p, text=BARS: call("Write", lab, {"file_path": str(p), "content": text})  # noqa: E731
    note = lab / "research" / "notes" / "x.md"
    mem = tmp_path / ".claude" / "projects" / "-lab" / "memory" / "m.md"
    assert run("h3-pre", w(note), env)[1] == ""  # no TradingView call yet
    run("h3-post", call(TV, lab, {"source": PINE}), env)
    assert reason(run("h3-pre", w(note), env)[1]) == hooks.H3_SERIES.format(line="2024-01-02,472.16,472.65", fork="")
    assert decision(run("h3-pre", w(lab / "notes" / "a.txt"), env)[1]) == "deny"
    assert decision(run("h3-pre", w(lab / ".claude" / "agent-memory" / "a.md"), env)[1]) == "deny"
    assert decision(hooks.h3_pre(json.loads(w(mem)), env, NOW, home=tmp_path)[1]) == "deny"
    assert run("h3-pre", w(note, "my own note"), env)[1] == ""
    assert run("h3-pre", w(lab / "src" / "x.md"), env)[1] == ""
    nb = {"notebook_path": str(lab / "research" / "n.ipynb"), "new_source": BARS}
    assert decision(run("h3-pre", call("NotebookEdit", lab, nb), env)[1]) == "deny"
    # another session is unaffected, as the one /clear starts is
    assert run("h3-pre", call("Write", lab, {"file_path": str(note), "content": BARS}, session="s2"), env)[1] == ""


def test_h3_must_block_and_a_planted_pass_fails(lab, env):
    run("h3-post", call(TV, lab, {"source": PINE}), env)
    raw = call("Write", lab, {"file_path": str(lab / "research" / "notes" / "x.md"), "content": BARS})
    assert blocks(lambda r, e, n: run("h3-pre", r, e, n), raw, env)
    assert not blocks(_planted_pass, raw, env)


# ---------- H6 ----------

def test_h6_keeps_ids_and_counts_never_trade_rows(lab, env):
    result = {"run_id": "r1", "study_id": "s1", "status": "done", "code_hash": "ab", "created_at": "2026-11-26",
              "summary": {"sharpe": 1.2, "trades": 40, "first_trade_at": "2020-01-02"},
              "trades": [{"entry": "2020-01-02", "exit": "2020-01-05", "exit_type": "stop", "side": "long"}],
              "exit_type_counts": {"stop": 3},
              "research_state": {"n": 23, "runs_left_today": 147, "hold_out": {"state": "unopened"},
                                 "recent_studies": [{"name": "RSI", "study_id": "s1"}]}}
    resp = [{"type": "text", "text": json.dumps(result)}]
    run("h6", call(QW + "run_backtest", lab, {}, tool_response=resp), env)
    ev = [e for e in graph.read(lab) if e["type"] == "run"][-1]
    blob = json.dumps(ev)
    assert ev["result"]["run_id"] == "r1" and ev["result"]["summary"] == {"sharpe": 1.2}
    for bad in ("exit_type", "2020-01-05", "first_trade_at", '"trades"', "entry"):
        assert bad not in blob
    st = json.loads((lab / ".quant" / "state" / "server.json").read_text())
    assert st["research_state"]["n"] == 23
    assert graph.count_line(lab).startswith("N tries: 23 counted on our servers")


def test_h6_failure_is_logged_next_time(lab, env, monkeypatch):
    monkeypatch.setattr("quantwright.lab.ingest.parse_response", lambda r: 1 / 0)
    code, out, err = run("h6", call(QW + "get_result", lab, {}, tool_response={}), env)
    assert code == 0 and "server count is unaffected" in err
    monkeypatch.undo()
    run("h6", call(QW + "get_result", lab, {}, tool_response={"run_id": "r"}), env)
    assert graph.missed_ingests(lab) == 1
    assert "local log missed 1 run; server count unaffected." in run(
        "h8", json.dumps({"cwd": str(lab), "source": "startup"}), env)[1]


# ---------- H8 and its reminder ----------

def test_h8_in_a_lab_prints_the_digest_and_changes_nothing_in_the_lab(lab, env, tmp_path):
    from quantwright.lab.common import set_lab_keys
    set_lab_keys(lab, {"tv_server": "tradingview"})
    before = snapshot(lab)
    code, out, _ = run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env)
    assert code == 0 and len(out) <= 2000
    assert "local logging: on" in out and "TradingView guard: off (the ask rules were removed)" in out
    assert snapshot(lab) == before


def test_h8_outside_a_lab_offers_once(tmp_path, env):
    folder = tmp_path / "plain"
    folder.mkdir()
    raw = json.dumps({"cwd": str(folder), "source": "startup"})
    assert run("h8", raw, env)[1] == f"{hooks.OFFER}\n{hooks.LOOK_FIRST}"
    assert run("h8", raw, env)[1] == ""
    assert snapshot(folder) == {}


def test_h8_shows_tools_changed_and_the_weekly_reminder(lab, env):
    from quantwright.lab.common import set_lab_keys
    set_lab_keys(lab, {"tv_server": "tradingview", "tv_tools": ["run_pine_backtest"], "tv_tools_date": "2026-11-20"})
    run("h1-post", call("mcp__tradingview__run_pine_strategy_v2", lab, {}), env)
    raw = json.dumps({"cwd": str(lab), "source": "startup"})
    out = run("h8", raw, env)[1]
    assert "TradingView tools changed since 2026-11-20; counts may be off." in out
    assert "Reminder: TradingView's terms (§27.3)" in out
    assert "Reminder" not in run("h8", raw, env, NOW + dt.timedelta(days=3))[1]
    assert "Reminder" in run("h8", raw, env, NOW + dt.timedelta(days=7))[1]
    set_lab_keys(lab, {"tv_training_off": "yes"})
    assert "Reminder" not in run("h8", raw, env, NOW + dt.timedelta(days=30))[1]


# ---------- H9 ----------

ROWS = "2024-01-02,470.1\n2024-01-03,468.4\n2024-01-04,467.9\n"

# The live server's names (TradingView's hosted server) next to the documented bare ones.
HOSTED_RUN = ["mcp__mcp-tradingview__mcp-tv-run-pine-backtest", "mcp__mcp-tradingview__mcp-tv-run-pine-indicator"]


@pytest.mark.parametrize("tool", [TV] + HOSTED_RUN)
def test_h9_logs_a_tv_self_version_from_the_source_only(lab, env, tool):
    raw = call(tool, lab, {"source": PINE}, tool_response={"net_profit": "TV-RESULT-31415", "trades": [1, 2]})
    run("h3-post+h9", raw, env)  # as hooks.json calls them
    ev = [e for e in graph.read(lab) if e["type"] == "version"][-1]
    assert ev["code_hash"] == hashlib.sha256(PINE.encode()).hexdigest()
    assert ev["route"] == "tv-self" and ev["result"] == "result not recorded"
    assert "TV-RESULT" not in json.dumps(ev) and "net_profit" not in json.dumps(ev)
    # copied rows stay out of files from here on
    assert decision(run("h3-pre", call("Write", lab, {"file_path": str(lab / "research" / "a.md"), "content": ROWS}), env)[1]) == "deny"


def test_only_h13_and_h6_read_tool_response():
    """Static: `tool_response` is read only in h13 (its `.plan`) and h6 (our own tools)."""
    allowed = {"h13", "h6"}
    for p in LAB_PY:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            reads = [n for n in ast.walk(fn) if isinstance(n, ast.Constant) and n.value == "tool_response"]
            if reads:
                assert p.name == "hooks.py" and fn.name in allowed, (p.name, fn.name)
    src = ast.get_source_segment((ROOT / "quantwright/lab/hooks.py").read_text(), next(
        n for n in ast.walk(ast.parse((ROOT / "quantwright/lab/hooks.py").read_text()))
        if isinstance(n, ast.FunctionDef) and n.name == "h13"))
    assert "tool_input" not in src and '"plan"' in src


# ---------- H10 ----------

def _edit(lab, rel, text, env):
    p = lab / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return run("h10", call("Write", lab, {"file_path": str(p)}), env)


def _versions(lab):
    return [e for e in graph.read(lab) if e["type"] == "version"]


def test_h10_one_version_per_new_content(lab, env):
    _edit(lab, "pine/a.pine", PINE, env)
    _edit(lab, "pine/a.pine", PINE + "//x\n", env)
    _edit(lab, "pine/a.pine", PINE, env)
    assert len(_versions(lab)) == 2
    _edit(lab, "research/ideas/rsi/s.py", "x = 1\n", env)
    assert len(_versions(lab)) == 3
    _edit(lab, "research/notes.md", "words", env)
    _edit(lab, "src/other.py", "x = 2\n", env)
    assert len(_versions(lab)) == 3
    assert _versions(lab)[0]["note"] == "edited, not run"


def test_h10_returns_a_planted_lookahead_with_its_line(lab, env):
    rules = json.loads((ROOT / "pine" / "lint-rules.json").read_text())["rules"]
    leak = next(r["must_catch"] for r in rules if r["id"] == "PINE-LA-001")
    ctx = context(_edit(lab, "pine/leak.pine", leak, env)[1])
    line = next(i for i, ln in enumerate(leak.splitlines(), 1) if "request.security" in ln)
    assert f"line {line}:" in ctx
    assert context(_edit(lab, "pine/clean.pine", PINE, env)[1]) == ""
    assert _edit(lab, "research/x.md", leak, env)[1] == ""


def test_h10_caps_findings_at_three(lab, env):
    rules = json.loads((ROOT / "pine" / "lint-rules.json").read_text())["rules"]
    leak = next(r["must_catch"] for r in rules if r["id"] == "PY-LA-001")
    body = "\n".join([leak] * 5) + "\n"
    ctx = context(_edit(lab, "research/ideas/a/many.py", body, env)[1])
    assert len([ln for ln in ctx.splitlines() if ln.startswith("line ")]) == 3
    assert re.search(r"and \d+ more: run qwk lint$", ctx)


# ---------- H12 ----------

@pytest.mark.parametrize("tool", [TV, "mcp__mcp-tradingview__mcp-tv-run-pine-backtest"])
def test_h12_asks_without_the_seal_guard_and_codex_denies(tmp_path, env, tool):
    lab = make_lab(tmp_path / "sl", extra='seal_date = "2024-01-01"')
    plain = call(tool, lab, {"source": PINE})
    out = run("h12", plain, env)[1]
    assert decision(out) == "ask"
    assert reason(out) == ("This run would include your hidden years (from 2024-01-01 on). Turn on the template's "
                           "seal guard first.")
    assert decision(run("h12", plain, env, codex=True)[1]) == "deny"
    guarded = PINE + 'seal_date = input.time(0, "seal_date")\n'
    assert run("h12", call(tool, lab, {"source": guarded}), env)[1] == ""
    assert run("h12", call(tool, lab, {"source": PINE, "date_to": "2023-06-30"}), env)[1] == ""


def test_h12_must_ask_and_a_planted_pass_fails(tmp_path, env):
    lab = make_lab(tmp_path / "sl", extra='seal_date = "2024-01-01"')
    raw = call(TV, lab, {"source": PINE})
    assert blocks(lambda r, e, n: run("h12", r, e, n), raw, env, want=("ask",))
    assert not blocks(_planted_pass, raw, env, want=("ask",))


# ---------- H13 ----------

def test_h13_registers_the_approved_plan_salted_and_writes_its_text_nowhere(tmp_path, lab, env):
    approved, injected = "Test RSI(2) on QQQ, 20 versions.", "Test RSI(2) on QQQ, 50 versions."
    raw = call("ExitPlanMode", lab, {"plan": injected}, tool_response={"plan": approved, "filePath": "/p.md"})
    code, out, _ = run("h13", raw, env)
    ev = [e for e in graph.read(lab) if e["type"] == "register"][-1]
    assert ev["plan_hash"] == hashlib.sha256((ev["salt"] + approved).encode()).hexdigest()
    assert ev["plan_hash"] != hashlib.sha256(approved.encode()).hexdigest()  # salted, not a bare hash
    assert "decision_text" in context(out) and "permissionDecision" not in out
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert "RSI(2)" not in p.read_text(errors="ignore"), p


def test_h13_a_rejected_plan_gives_nothing(lab, env):
    assert run("h13", call("ExitPlanMode", lab, {"plan": "x"}), env) == (0, "", "")
    assert not [e for e in graph.read(lab) if e["type"] == "register"]


# ---------- malformed stdin ----------

@pytest.mark.parametrize("name", sorted(hooks.HANDLERS))
def test_malformed_stdin_follows_the_failure_column(name, env):
    code, out, err = run(name, "{not json", env)
    assert code == 0 and out == "" and err.startswith(f"QuantWright hook {name}:")  # every handler fails open


# ---------- the server's count as it is sent, {lines: [text]} ----

RC2_LINES = ["Runs left today: 146 (account-wide).", "Runs left today on QQQ: 46.", "Studies left today: 9.",
             "Nasdaq-100, all your studies: 16 tries counted, all time, 12 of them robustness checks the server ran "
             "on its own; hidden years not opened yet.",
             "Gold, all your studies: 1 try counted, all time; no hidden years held back.",
             "Recent studies:", "- qqq-rsi2-dip (study_id chat_x)"]


def test_kit5_the_session_line_reads_the_count_rc2_sends_as_lines(lab, env):
    result = {"run_id": "r1", "study_id": "s1", "status": "ran", "research_state": {"lines": RC2_LINES}}
    run("h6", call(QW + "run_backtest", lab, {}, tool_response=[{"type": "text", "text": json.dumps(result)}]), env)
    assert graph.server_n(lab) == 17
    line = graph.count_line(lab)
    assert line.startswith("N tries: 17 counted on our servers (all time)") and "none counted" not in line
    code, out, _ = run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env)
    assert code == 0 and "N tries: 17 counted on our servers (all time)" in out and "none counted" not in out


def test_kit5_without_a_cached_count_the_line_says_it_isnt_read_here(lab, env):
    quantwright_record = __import__("quantwright").record
    quantwright_record("v1", "s", lab=lab)
    line = graph.count_line(lab)
    assert "none counted on our servers" not in line
    assert line == ("N tries: the server's count isn't read here (each QuantWright result carries it in "
                    "research_state), 1 logged on your machine")
    from quantwright.lab import band
    assert band.band(lab).startswith("N 1 (server count not read here · 1 logged)")
