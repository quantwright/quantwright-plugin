# SPDX-License-Identifier: MIT
"""The forced ask before a TradingView backtest becomes an opt-out.

With the opt-out set, an interactive backtest follows the user's own allow rule (our hook decides nothing and never answers
allow). `-p` and `dontAsk` still deny. A call that changes something still asks. Stub server only.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))

from k2_fixtures import PINE, call, context, decision, env_for, make_lab, reason  # noqa: E402

from quantwright.lab import guard, hooks  # noqa: E402
from quantwright.lab.common import read_lab  # noqa: E402
from quantwright.lab.hooks import Result  # noqa: E402

NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
TOOLS = ["run_pine_backtest", "validate_pine_script", "run_pine_indicator", "create_pine_script", "update_pine_script"]
BACKTEST = "mcp__tradingview__run_pine_backtest"
VALIDATE = "mcp__tradingview__validate_pine_script"
SAVE = "mcp__tradingview__create_pine_script"
DELETE = "mcp__tradingview__update_pine_script"


def _ask(lab):
    return json.loads((lab / ".claude" / "settings.json").read_text())["permissions"]["ask"]


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


@pytest.fixture
def lab(tmp_path):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    assert guard.install(lab, tools=TOOLS, home=tmp_path)[0] == 0
    return lab


@pytest.fixture
def opted(tmp_path, lab):
    assert guard.install(lab, tools=TOOLS, home=tmp_path, ask_optout=True)[0] == 0
    return lab


def run(raw, env, **kw):
    return hooks.run("h1-pre", raw, env, NOW, **kw)


def test_without_the_opt_out_a_backtest_and_a_save_ask(lab, env):
    """A second call after "always allow" still prompts: the ask rules stay and our hook asks."""
    assert _ask(lab) == guard.rules_for("tradingview")
    for tool in (BACKTEST, SAVE):
        assert decision(run(call(tool, lab, {"source": PINE}), env)[1]) == "ask"


def test_the_opt_out_takes_the_backtest_rule_away_and_no_other(opted):
    assert set(guard.rules_for("tradingview")) - set(_ask(opted)) == {"mcp__tradingview__*backtest*"}
    assert read_lab(opted)["tv_ask_optout"] == "readonly"


def test_with_the_opt_out_an_interactive_backtest_is_left_to_the_users_own_allow_rule(opted, env):
    out = run(call(BACKTEST, opted, {"source": PINE}, permission_mode="default"), env)[1]
    assert decision(out) is None            # no ask, and never an allow
    assert '"allow"' not in out
    assert "Our count of TradingView calls from this machine today (UTC): 0." in context(out)  # the count stays


def test_with_the_opt_out_a_tool_that_changes_or_deletes_still_asks(opted, env):
    for tool in (SAVE, DELETE):
        assert decision(run(call(tool, opted, {"source": PINE}, permission_mode="default"), env)[1]) == "ask"


def test_with_the_opt_out_p_and_dont_ask_still_deny(opted, env):
    out = run(call(BACKTEST, opted, {"source": PINE}, permission_mode="dontAsk"), env)[1]
    assert decision(out) == "deny" and "Nothing was sent or counted." in reason(out)
    env_p = dict(env, CLAUDE_CODE_ENTRYPOINT="sdk-cli")
    assert decision(run(call(BACKTEST, opted, {"source": PINE}), env_p)[1]) == "deny"


def test_with_the_opt_out_the_budget_warning_stays(opted, env):
    raw = call(BACKTEST, opted, {"source": PINE}, permission_mode="default")
    for _ in range(10):
        hooks.run("h1-post", raw, env, NOW)
    assert "Your plan's daily limit is probably used up (10 of 10 by our count)" in context(run(raw, env)[1])


def test_the_codex_path_is_unchanged_by_the_opt_out(opted, env, tmp_path):
    """Codex gets the count as context under the cap, never an ask; the opt-out
    changes none of it: the same bytes with it on and off."""
    with_optout = run(call(BACKTEST, opted, {"source": PINE}), env, codex=True)[1]
    assert decision(with_optout) is None
    assert "Our count of TradingView calls from this machine today (UTC): 0." in context(with_optout)
    out = hooks.run("tv-codex", call(BACKTEST, opted, {"source": PINE}, permission_mode="dontAsk"), env, NOW)
    assert out[0] == 2
    guard.install(opted, tools=TOOLS, home=tmp_path, ask_optout=False)
    assert run(call(BACKTEST, opted, {"source": PINE}), env, codex=True)[1] == with_optout


def test_the_guard_line_stays_on_with_the_opt_out_and_goes_off_when_a_rule_is_deleted(opted, tmp_path):
    assert guard.guard_on(opted, tmp_path) == (True, "TradingView guard: on")
    p = opted / ".claude" / "settings.json"
    doc = json.loads(p.read_text())
    doc["permissions"]["ask"].remove("mcp__tradingview__*create*")
    p.write_text(json.dumps(doc))
    assert guard.guard_on(opted, tmp_path) == (False, "TradingView guard: off (the ask rules were removed)")


def test_turning_it_off_puts_the_rule_back_and_a_second_install_changes_nothing(opted, tmp_path, env):
    code, _ = guard.install(opted, tools=TOOLS, home=tmp_path, ask_optout=False)
    assert code == 0 and sorted(_ask(opted)) == sorted(guard.rules_for("tradingview"))
    assert decision(run(call(BACKTEST, opted, {"source": PINE}), env)[1]) == "ask"
    before = (opted / ".claude" / "settings.json").read_bytes(), (opted / ".quant" / "lab.toml").read_bytes()
    guard.install(opted, tools=TOOLS, home=tmp_path, ask_optout=False)
    assert ((opted / ".claude" / "settings.json").read_bytes(), (opted / ".quant" / "lab.toml").read_bytes()) == before


def test_the_opt_out_is_idempotent_keeps_the_users_own_rules_and_remove_takes_only_ours(tmp_path, env):
    lab = make_lab(tmp_path / "l2")
    (lab / ".claude").mkdir()
    (lab / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"ask": ["Bash(rm:*)"]}}))
    guard.install(lab, tools=TOOLS, home=tmp_path, ask_optout=True)
    once = (lab / ".claude" / "settings.json").read_bytes()
    guard.install(lab, tools=TOOLS, home=tmp_path, ask_optout=True)
    assert (lab / ".claude" / "settings.json").read_bytes() == once
    assert "Bash(rm:*)" in _ask(lab)
    assert guard.remove(lab)[0] == 0
    assert _ask(lab) == ["Bash(rm:*)"]


def test_the_cli_sets_it(tmp_path):
    from quantwright.lab.cli import main
    lab = make_lab(tmp_path / "l4")
    assert main(["lab", "guard", "install", "--lab", str(lab), "--ask-optout", "on"]) == 0
    assert read_lab(lab)["tv_ask_optout"] == "readonly"


HOSTED = ["mcp-tv-run-pine-backtest", "mcp-tv-validate-pine-script", "mcp-tv-run-pine-indicator",
          "mcp-tv-create-pine-script", "mcp-tv-update-pine-script"]


def test_the_opt_out_reads_the_hosted_servers_names(tmp_path, env):
    """TradingView's hosted server names its tools `mcp-tv-run-pine-backtest` and so on. The opt-out covers them."""
    lab = make_lab(tmp_path / "l5", tv_server="mcp-tradingview", tv_plan="Essential")
    assert guard.install(lab, tools=HOSTED, home=tmp_path, ask_optout=True)[0] == 0
    at = "mcp__mcp-tradingview__"
    asked = {t for t in HOSTED if any(fnmatch.fnmatchcase(at + t, rule) for rule in _ask(lab))}
    assert asked == {"mcp-tv-create-pine-script", "mcp-tv-update-pine-script"}
    for tool in HOSTED:
        out = run(call(at + tool, lab, {"code": PINE}, permission_mode="default"), env)[1]
        assert decision(out) == ("ask" if tool in asked else None), tool


# ---- must-fail: each planted defect fails the same check ----

def _asks_everything(ev, env, now):
    return Result(0, hooks._pre("ask", "planted"))


def _forgets_unattended(ev, env, now):
    return Result()


def test_must_fail_a_hook_that_still_asks_on_the_opted_out_call(opted, env):
    raw = call(BACKTEST, opted, {"source": PINE}, permission_mode="default")
    assert decision(_asks_everything(json.loads(raw), env, NOW)[1]) == "ask"   # would fail the "is None" check above
    assert decision(run(raw, env)[1]) is None


def test_must_fail_a_hook_that_lets_dont_ask_through(opted, env):
    raw = call(BACKTEST, opted, {"source": PINE}, permission_mode="dontAsk")
    assert decision(_forgets_unattended(json.loads(raw), env, NOW)[1]) is None  # would fail the deny check above
    assert decision(run(raw, env)[1]) == "deny"
