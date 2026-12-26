# SPDX-License-Identifier: MIT
"""The search cap is a `qwk` command, and the search-cap hook ASKS the user
at the cap; it never blocks. On Codex (no ask) and with nobody to ask, it is a note to the agent."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "codex"))

from test_kn1_run import PY, _codex_commands, _install, facts, lab_with_runner, qwk  # noqa: E402
from k2_fixtures import call, decision, env_for  # noqa: E402
from quantwright.lab import hooks  # noqa: E402
from test_kn1_run import NOW  # noqa: E402

RUN = "qwk run --study rsi2 -- python bt.py 12"


def capped(tmp_path, cap=2, runs=("10", "11")):
    lab = lab_with_runner(tmp_path)
    code, out, _ = qwk(lab, "study", "cap", "rsi2", str(cap))
    assert code == 0 and out.startswith(f"Search cap for study 'rsi2': {cap} versions. 0 logged so far.")
    assert "At the cap the agent asks you before running more; it never stops you." in out
    for r in runs:
        qwk(lab, "run", "--study", "rsi2", "--", PY, "bt.py", r)
    return lab


def test_the_cap_is_logged_and_shown_on_each_run(tmp_path):
    lab = capped(tmp_path, runs=())
    _, out, _ = qwk(lab, "run", "--study", "rsi2", "--", PY, "bt.py", "10")
    assert "· search cap 2 (yours): 1 of 2 used ·" in facts(out)
    _, out, _ = qwk(lab, "study", "cap", "rsi2", "5")
    assert "5 versions (it was 2; the log keeps both). 1 logged so far." in out
    events = [json.loads(l) for l in (lab / "research" / "graph" / "events.jsonl").read_text().splitlines()]
    assert [e.get("cap") for e in events if e.get("by") == "qwk study cap"] == [2, 5]


@pytest.mark.parametrize("cap", ["0", "-3"])
def test_a_cap_below_one_is_refused(tmp_path, cap):
    lab = lab_with_runner(tmp_path)
    code, out, err = qwk(lab, "study", "cap", "rsi2", cap)
    assert code == 2 and err.strip() == "The cap is a whole number of 1 or more. Nothing was changed."


def test_at_the_cap_claude_code_asks_and_never_denies(tmp_path):
    lab, env = capped(tmp_path), env_for(tmp_path)
    out = hooks.run("search-cap", call("Bash", lab, {"command": RUN}), env, NOW)[1]
    hso = json.loads(out)["hookSpecificOutput"]
    assert decision(out) == "ask" and hso["permissionDecisionReason"] == hooks.SEARCH_CAP_ASK.format(
        study="rsi2", n=2, s="s", cap=2, reached=" reached")
    assert hso["permissionDecisionReason"].startswith("Search cap reached: study 'rsi2' has 2 versions logged")
    ps = hooks.run("search-cap", call("PowerShell", lab, {"command": RUN.replace("bt.py", ".\\bt.py")}), env, NOW)[1]
    assert decision(ps) == "ask"


def test_below_the_cap_other_studies_and_direct_calls_get_nothing(tmp_path):
    lab, env = capped(tmp_path, runs=("10",)), env_for(tmp_path)
    for cmd in (RUN, "qwk run --study other -- python bt.py", "python bt.py 12", "ls"):
        assert hooks.run("search-cap", call("Bash", lab, {"command": cmd}), env, NOW) == (0, "", ""), cmd


def test_many_settings_in_one_command_ask_before_the_cap_is_passed(tmp_path):
    lab, env = capped(tmp_path, cap=5, runs=("10",)), env_for(tmp_path)
    say = lambda each: hooks.run("search-cap", call("Bash", lab, {"command": f"qwk run --study rsi2 {each} -- python bt.py {{n}} {{m}}"}), env, NOW)[1]  # noqa: E731
    assert say("--each n=1,2,3,4") == "" and say("--each n=1,2 --each m=1,2") == ""
    out = say("--each n=1,2,3 --each 'm=1,2'")
    assert decision(out) == "ask" and json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"].startswith(
        "This one command runs 6 settings and would go past your cap. Search cap: study 'rsi2' has 1 version logged and the cap you set is 5.")


def test_settings_the_shell_fills_in_ask_whenever_there_is_a_cap(tmp_path):
    lab, env = capped(tmp_path, cap=500, runs=("10",)), env_for(tmp_path)
    say = lambda s: hooks.run("search-cap", call("Bash", lab, {"command": f"qwk run --study {s} --each n=$(seq -s, 1 50) -- python bt.py {{n}}"}), env, NOW)[1]  # noqa: E731
    assert say("other") == "" and json.loads(say("rsi2"))["hookSpecificOutput"]["permissionDecisionReason"].startswith(
        "This one command runs several settings, how many can't be read from it, and may go past your cap. Search cap: study 'rsi2' has 1 version logged")


@pytest.mark.parametrize("how", [{"codex": True}, {"permission_mode": "dontAsk"}, {"permission_mode": "bypassPermissions"}])
def test_with_nobody_to_ask_it_is_a_note_never_a_block(tmp_path, how):
    lab, env = capped(tmp_path), env_for(tmp_path)
    codex = how.pop("codex", False)
    code, out, _ = hooks.run("search-cap", call("Bash", lab, {"command": RUN}, **how), env, NOW, codex=codex)
    hso = json.loads(out)["hookSpecificOutput"]
    assert code == 0 and "permissionDecision" not in hso
    assert hso["additionalContext"] == hooks.SEARCH_CAP_NOTE.format(study="rsi2", n=2, s="s", cap=2, reached=" reached")


def test_wired_into_the_one_shell_launch_and_the_codex_port(tmp_path):
    doc = json.loads((HERE.parents[1] / "hooks" / "hooks.json").read_text())
    assert any(h["command"].endswith("+run-note+search-cap") for g in doc["hooks"]["PreToolUse"] for h in g["hooks"])
    import codex_harness as cx
    lab = capped(tmp_path)
    _install(lab, "--no-tradingview")
    cx_doc = json.loads((lab / ".codex" / "hooks.json").read_text())
    [cmd] = _codex_commands(cx_doc, "PreToolUse", "Bash")
    assert "+search-cap --codex" in cmd
    import hostcmd  # through /bin/sh as Codex runs it on POSIX; on Windows with no shell
    env = {"PATH": f"{cx.qwk_shim(tmp_path)}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path / "home"),
           "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}
    ev = {"session_id": "c1", "cwd": str(lab), "hook_event_name": "PreToolUse", "tool_name": "Bash",
          "tool_input": {"command": RUN}}
    r = hostcmd.run(cmd, ev, env, lab)
    hso = json.loads(r.stdout)["hookSpecificOutput"]
    assert r.returncode == 0 and "permissionDecision" not in hso and "Search cap reached" in hso["additionalContext"]


@pytest.mark.parametrize("n, word", [(1, "1 version"), (2, "2 versions")])
def test_the_count_is_singular_for_one_and_plural_otherwise(tmp_path, n, word):
    """"1 version", and "N versions" otherwise."""
    lab = lab_with_runner(tmp_path)
    _, out, _ = qwk(lab, "study", "cap", "rsi2", str(n))
    assert out.startswith(f"Search cap for study 'rsi2': {word}. 0 logged so far.")
    for r in [str(10 + i) for i in range(n)]:
        qwk(lab, "run", "--study", "rsi2", "--", PY, "bt.py", r)
    env = env_for(tmp_path)
    ask = json.loads(hooks.run("search-cap", call("Bash", lab, {"command": RUN}), env, NOW)[1])["hookSpecificOutput"]
    assert f"has {word} logged and the cap you set is {n}." in ask["permissionDecisionReason"]
    note = json.loads(hooks.run("search-cap", call("Bash", lab, {"command": RUN}, permission_mode="dontAsk"), env, NOW)[1])
    assert f"has {word} logged; the user set the cap at {n}." in note["hookSpecificOutput"]["additionalContext"]
