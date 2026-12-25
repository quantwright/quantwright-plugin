# SPDX-License-Identifier: MIT
"""`qwk lint` and the TradingView guard.

The browser lint lives in the app. Checked here is the part that makes the two agree (one rules file, its hash) and `qwk lint` giving the same findings in-process and as a command.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys

import pytest

from d29_common import ROOT

from k2_fixtures import PINE, QW, TV, call, decision, env_for, make_lab, reason

import lint as L

from quantwright import cli
from quantwright.lab import cli as lab_cli
from quantwright.lab import hooks

PINE_DIR = ROOT / "pine"
RULES = L.load_rules(L.RULES_FILE)
NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
CLEAN = '//@version=6\nstrategy("x")\nstrategy.entry("L", strategy.long)\n'


def run_lint(args: list[str]) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(PINE_DIR / "lint.py"), *args], capture_output=True, text=True)
    return r.returncode, r.stdout


# ---------- exit codes ----------

def test_at_1b_28_clean_finding_and_unparseable_exit_codes(tmp_path):
    clean, bad, v4, broken = (tmp_path / n for n in ("c.pine", "b.pine", "v4.pine", "x.py"))
    clean.write_text(CLEAN)
    bad.write_text('//@version=6\nstrategy("x")\nif ta.rsi(close, 14) > 101\n    strategy.entry("L", strategy.long)\n')
    v4.write_text('//@version=4\nstrategy("x")\n')
    broken.write_text("def f(:\n")
    assert run_lint([str(clean)])[0] == 0
    code, out = run_lint([str(bad)])
    assert code == 1 and "found 1" in out
    code, out = run_lint([str(v4)])
    assert code == 2 and out.startswith("Not checked: no //@version=5 or 6 line")
    code, out = run_lint([str(broken)])
    assert code == 2 and out.strip() == "Not checked: Python syntax error on line 1."


def test_at_1b_28_qwk_lint_gives_the_same_codes(tmp_path, capsys):
    clean, bad = tmp_path / "c.pine", tmp_path / "b.pine"
    clean.write_text(CLEAN)
    bad.write_text(RULES[0]["must_catch"])
    assert cli.main(["lint", str(clean)]) == 0
    assert cli.main(["lint", str(bad)]) == 1
    assert cli.main(["lint", str(tmp_path / "nothing.txt")]) == 2
    assert "Not checked" in capsys.readouterr().out


def test_at_1b_28_must_fail_a_lint_that_calls_an_unreadable_file_clean(tmp_path, monkeypatch):
    broken = tmp_path / "x.py"
    broken.write_text("def f(:\n")
    monkeypatch.setattr(L, "report", lambda res: (0, "We checked 0 known look-ahead patterns: found none of them"))
    assert L.main([str(broken)]) == 0  # the planted defect: exit 0 on a parse failure
    monkeypatch.undo()
    assert L.main([str(broken)]) == 2


# ---------- one rules file, same findings ----------

INDEX = json.loads((ROOT / "lens/fixtures/expected/index.json").read_text(encoding="utf-8"))
TWENTY = [c for c in INDEX["cases"] if c["status"] == "ok"]


def test_at_1b_29_the_rules_file_is_the_one_the_browser_lint_reads():
    src = (PINE_DIR / "lint-rules.SOURCE").read_text(encoding="utf-8").split()
    assert src[0] == "sha256" and src[1] == hashlib.sha256((PINE_DIR / "lint-rules.json").read_bytes()).hexdigest()


def test_at_1b_29_twenty_fixtures_give_the_same_findings_in_process_and_from_qwk_lint(tmp_path):
    assert len(TWENTY) == 20
    for c in TWENTY:
        text = (ROOT / "lens" / c["input"]).read_bytes().decode("utf-8")
        res = L.lint_text(text, "pine", RULES)
        f = tmp_path / (c["name"] + ".pine")
        f.write_bytes(text.encode("utf-8"))
        code, out = run_lint([str(f)])
        assert code == (2 if res["status"] == "not_checked" else (1 if res["findings"] else 0)), c["name"]
        assert code == 2 or f"found {len(res['findings'])}" in out or "found none" in out, c["name"]
        assert out == L.report(res)[1] + "\n", c["name"]


def test_at_1b_29_must_fail_a_drifted_rules_copy_is_caught(tmp_path):
    drift = tmp_path / "lint-rules.json"
    doc = json.loads((PINE_DIR / "lint-rules.json").read_text())
    doc["rules"][0]["pattern"] = doc["rules"][0]["pattern"] + "x"
    drift.write_text(json.dumps(doc))
    want = (PINE_DIR / "lint-rules.SOURCE").read_text().split()[1]
    assert hashlib.sha256(drift.read_bytes()).hexdigest() != want


# ---------- a fixture for every rule, and no banned tool string ----------

def rule_fixture_problems(rules: list[dict]) -> list[str]:
    bad = []
    for r in rules:
        if not (r.get("must_catch") and r.get("must_pass")):
            bad.append(f"{r['id']}: no planted fixture")
            continue
        if r["id"] not in [f["id"] for f in L.lint_text(r["must_catch"], r["language"], rules)["findings"]]:
            bad.append(f"{r['id']}: its fixture isn't caught")
    return bad


def test_at_1b_30_every_rule_has_a_planted_fixture_it_catches():
    assert len(RULES) >= 11 and rule_fixture_problems(RULES) == []


def test_at_1b_30_must_fail_a_rule_without_a_fixture():
    planted = copy.deepcopy(RULES)
    planted.append(dict(planted[0], id="PINE-NEW-999", must_catch=""))
    assert rule_fixture_problems(planted) == ["PINE-NEW-999: no planted fixture"]


def test_at_1b_30_no_banned_pine_tool_string_in_the_repo():
    banned = ["pine" + "-tools", "pine" + "-facade"]
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    allowed = {"packaging/denied-dependencies.json"}  # the deny list has to name what it denies
    hits = [(f, b) for f in files if f not in allowed and (ROOT / f).is_file()
            for b in banned if b in (ROOT / f).read_bytes().decode("utf-8", "replace").lower()]
    assert hits == []


# ---------- every unattended or looping context still asks ----------

CONTEXTS = {
    "a /loop iteration": {"permission_mode": "default", "loop": True},
    "claude -p (headless)": {"permission_mode": "default", "headless": True},
    "dontAsk": {"permission_mode": "dontAsk"},
    "a background subagent": {"permission_mode": "default", "agent_id": "sub-1", "agent_type": "general-purpose"},
}


@pytest.fixture
def lab(tmp_path):
    return make_lab(tmp_path / "lab", tv_plan="Essential")


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


@pytest.mark.parametrize("name", sorted(CONTEXTS))
def test_at_1b_31_each_context_gets_ask_never_allow(lab, env, name):
    raw = call(TV, lab, {"source": PINE}, **CONTEXTS[name])
    code, out, _ = hooks.run("h1-pre", raw, env, NOW)
    assert code == 0 and decision(out) == "ask"
    assert "allow" not in json.dumps(json.loads(out)["hookSpecificOutput"]).lower().replace("allowed", "")


def test_at_1b_31_a_second_call_after_always_allow_still_asks(lab, env):
    raw = call(TV, lab, {"source": PINE}, permission_suggestions=[{"type": "addRules", "behavior": "allow"}])
    assert decision(hooks.run("h1-pre", raw, env, NOW)[1]) == "ask"
    hooks.run("h1-post", raw, env, NOW)  # the first call ran
    assert decision(hooks.run("h1-pre", raw, env, NOW + dt.timedelta(minutes=2))[1]) == "ask"


def test_at_1b_31_the_ask_rule_is_what_makes_p_and_dontask_deny(tmp_path):
    from quantwright.lab import guard
    lab = make_lab(tmp_path / "lab")
    guard.install(lab, home=tmp_path)
    ask = json.loads((lab / ".claude" / "settings.json").read_text())["permissions"]["ask"]
    assert ask == guard.rules_for("tradingview") and "allow" not in json.loads((lab / ".claude" / "settings.json").read_text())["permissions"]


def test_at_1b_31_on_codex_an_unattended_session_is_denied(lab, env):
    for mode in ("dontAsk", "bypassPermissions"):
        code, _, err = hooks.run("tv-codex", call(TV, lab, {"source": PINE}, permission_mode=mode), env, NOW)
        assert code == 2 and mode in err


def test_at_1b_31_must_fail_a_handler_that_allows(lab, env, monkeypatch):
    raw = call(TV, lab, {"source": PINE}, **CONTEXTS["dontAsk"])
    monkeypatch.setattr(hooks, "_pre", lambda d, r, *_: json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": r}}))
    assert decision(hooks.run("h1-pre", raw, env, NOW)[1]) == "allow"  # the planted defect the checks above reject


def test_at_1b_31_n4_optout_lets_the_users_own_allow_rule_decide_for_backtests(capsys):
    # `--ask-optout`'s behaviour is tested in tests/kp. Here: the install offers it.
    lab_cli.main(["lab", "guard", "install", "--help"])
    out = capsys.readouterr().out
    assert "--ask-optout" in out and "follow your own allow rule" in " ".join(out.split())


# ---------- the repeat warning, and no retry after compile_timeout ----------

def test_at_1b_35_a_second_call_with_the_same_source_inside_an_hour_carries_the_warning(lab, env):
    raw = call(TV, lab, {"source": PINE})
    assert "Same script" not in reason(hooks.run("h1-pre", raw, env, NOW)[1])
    hooks.run("h1-post", raw, env, NOW)
    for minutes, warns in ((1, True), (59, True), (61, False)):
        r = reason(hooks.run("h1-pre", raw, env, NOW + dt.timedelta(minutes=minutes))[1])
        assert ("Same script as %d minutes ago. If it hit compile_timeout, don't retry" % minutes in r) == warns
    other = call(TV, lab, {"source": PINE + "//other"})
    assert "Same script" not in reason(hooks.run("h1-pre", other, env, NOW + dt.timedelta(minutes=5))[1])


def test_at_1b_35_the_hash_is_of_the_source_only_and_the_result_is_never_read(lab, env):
    """H1 stores a hash of the user's own source; a stub compile_timeout result is not read or stored."""
    raw = call(TV, lab, {"source": PINE}, tool_response={"error": "compile_timeout", "netProfit": 12345})
    hooks.run("h1-post", raw, env, NOW)
    stored = "".join(p.read_text() for p in (tmp_path_data(env)).rglob("*.json"))
    assert hashlib.sha256(PINE.encode()).hexdigest() in stored
    assert "12345" not in stored and "compile_timeout" not in stored


def tmp_path_data(env):
    from pathlib import Path
    return Path(env["CLAUDE_PLUGIN_DATA"])


def test_at_1b_35_lab_md_and_the_skills_say_never_retry_a_compile_timeout():
    lab_md = (ROOT / "templates" / "lab" / "LAB.md").read_text(encoding="utf-8").lower()
    skills = " ".join(f.read_text(encoding="utf-8").lower() for f in (ROOT / "skills").glob("*/SKILL.md"))
    assert re.search(r"never retry a .?compile_timeout", lab_md) and re.search(r"never retry a .?compile_timeout", skills)
