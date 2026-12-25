# SPDX-License-Identifier: MIT
"""`qwk run -- <runner>` logs each version and prints the plain facts; the
results contract in lab.toml; the run-note hook adds one note (never a decision) when the runner is called directly,
in Claude Code (Bash and PowerShell) and in Codex (`qwk lab codex-hook install`)."""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
sys.path.insert(0, str(ROOT / "tests" / "codex"))

from k2_fixtures import call, decision, env_for, make_lab, vendor_file  # noqa: E402
from quantwright import cli  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402
from quantwright.lab import codex, hooks  # noqa: E402

NOW = dt.datetime(2026, 12, 10, 9, 0, tzinfo=dt.timezone.utc)
PY = sys.executable
BT = ("import json, sys\n"
      "fast = sys.argv[1] if len(sys.argv) > 1 else '10'\n"
      "print('ran', fast)\n"
      "json.dump({'net': -0.012, 'hold': 0.004, 'trades': 31}, open('results.json', 'w'))\n")


def lab_with_runner(tmp_path: Path, extra: str = 'runner_results = "results.json"') -> Path:
    lab = make_lab(tmp_path / "lab", extra=f'runner = "python bt.py"\n{extra}').resolve()
    (lab / "bt.py").write_text(BT, encoding="utf-8")
    return lab


def qwk(lab: Path, *args) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    os.chdir(lab)
    try:
        code = cli.main(list(args), cli.Deps(out=out, err=err))
    finally:
        os.chdir(old)
    return code, out.getvalue(), err.getvalue()


def facts(out: str) -> str:
    [line] = [l for l in out.splitlines() if l.startswith("qwk run: ")]
    return line


# ---------- qwk run ----------

def test_qwk_run_logs_the_version_and_prints_the_facts_line(tmp_path):
    lab = lab_with_runner(tmp_path)
    code, out, _ = qwk(lab, "run", "--study", "rsi2", "--", PY, "bt.py", "10")
    assert code == 0 and out.startswith("ran 10\n")  # the runner's own output passes through first
    assert re.fullmatch(r"qwk run: version 1 of study 'rsi2' \(logged on your machine\) \u00b7 1 version logged by qwk run since "
                        r"\d\d:\d\d UTC \u00b7 net -1\.2% vs holding \+0\.4% \u00b7 31 trades", facts(out))
    events = [json.loads(l) for l in (lab / "research" / "graph" / "events.jsonl").read_text().splitlines()]
    assert [(e["type"], e["study"], e["source"]) for e in events] == [("version", "rsi2", "qwk run")]


def test_the_same_command_code_and_data_is_not_a_new_try_and_changed_code_is(tmp_path):
    lab = lab_with_runner(tmp_path)
    qwk(lab, "run", "--", PY, "bt.py", "10")
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py", "10")
    assert re.search(r"same command and same figures as logged run run-[0-9a-f]{12}: not a new try \(1 version logged",
                     facts(out))
    assert "1 version logged by qwk run since " in facts(out)  # a repeat logs nothing
    (lab / "bt.py").write_text(BT + "# a change\n", encoding="utf-8")
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py", "10")
    assert facts(out).startswith("qwk run: version 2 of study 'default'")
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py", "12")  # another setting on the command line is another version
    assert facts(out).startswith("qwk run: version 3 of study 'default'") and "3 versions logged by qwk run since " in facts(out)


def test_with_nothing_after_the_dashes_it_runs_the_labs_runner(tmp_path):
    lab = lab_with_runner(tmp_path)
    (lab / ".quant" / "lab.toml").write_text((lab / ".quant" / "lab.toml").read_text().replace(
        'runner = "python bt.py"', f'runner = "{PY} bt.py"'), encoding="utf-8")
    code, out, _ = qwk(lab, "run")
    assert code == 0 and facts(out).startswith("qwk run: version 1 of study 'default'")


def test_no_command_and_no_runner_is_a_short_refusal(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    code, out, err = qwk(lab, "run")
    assert code == 2 and out == "" and "qwk run needs the runner command after `--`" in err and "Nothing was run." in err


def test_a_failed_run_logs_nothing_and_keeps_its_exit_code(tmp_path):
    lab = lab_with_runner(tmp_path)
    code, out, _ = qwk(lab, "run", "--", PY, "-c", "import sys; sys.exit(3)")
    assert code == 3
    assert facts(out).startswith("qwk run: the runner exited with code 3, so nothing was logged \u00b7 0 versions logged by qwk run since ")
    assert not (lab / "research" / "graph" / "events.jsonl").exists()


def test_the_stdout_pattern_contract(tmp_path):
    lab = lab_with_runner(tmp_path, extra="runner_stdout = 'NET=(?P<net>\\S+) HOLD=(?P<hold>\\S+) N=(?P<trades>\\d+)'")
    code, out, _ = qwk(lab, "run", "--", PY, "-c", "print('NET=2.5% HOLD=-0.010 N=7')")
    assert code == 0 and facts(out).endswith("net +2.5% vs holding -1.0% \u00b7 7 trades")


@pytest.mark.parametrize("extra,why", [
    ('runner_results = "results.json"', "results not read: results.json was not written by this run"),
    ("", "results not read: have the backtest write `results.json` in this folder on each run"),
])
def test_results_that_this_run_did_not_write_are_not_read(tmp_path, extra, why):
    lab = lab_with_runner(tmp_path, extra=extra)
    (lab / "results.json").write_text('{"net": 0.5}', encoding="utf-8")
    old = dt.datetime.now().timestamp() - 3600
    os.utime(lab / "results.json", (old, old))
    _, out, _ = qwk(lab, "run", "--", PY, "-c", "print('no results file')")
    assert why in facts(out) and "net" not in facts(out).split("\u00b7", 1)[1].split("not read")[0]


def test_the_stop_hook_starts_the_turn_count_again(tmp_path):
    lab = lab_with_runner(tmp_path)
    qwk(lab, "run", "--", PY, "bt.py")
    stop = json.dumps({"session_id": "s1", "cwd": str(lab), "hook_event_name": "Stop"})
    time.sleep(1.1)  # the count goes by the second: the run before isn't in it
    assert hooks.run("h13b+run-turn", stop, env_for(tmp_path), NOW)[0] == 0
    _, out, _ = qwk(lab, "run", "--", PY, "bt.py", "again")
    assert "\u00b7 1 version logged by qwk run since " in facts(out)


# ---------- the run-note hook ----------

DIRECT = [
    ("Bash", "python bt.py 10"),
    ("Bash", "cd /x && python3 ./bt.py --fast 12 | tail -5"),
    ("Bash", "FAST=3 uv run python bt.py"),
    ("PowerShell", "& python.exe .\\bt.py 10"),
    ("PowerShell", "$env:FAST=3; py -3 .\\bt.py"),
    ("PowerShell", "& \"C:\\Users\\me\\lab\\bt.py\""),
]
NOT_DIRECT = [
    ("Bash", "qwk run -- python bt.py 10"),
    ("Bash", "qwk run --study x -- python3 ./bt.py"),
    ("PowerShell", "qwk run -- python.exe .\\bt.py"),
    ("Bash", "python other.py"),
    ("Bash", "cat bt.py"),
    ("Bash", "git diff bt.py"),
    ("Read", "python bt.py"),
]


def note(lab, env, tool, command):
    return hooks.run("run-note", call(tool, lab, {"command": command}), env, NOW)


@pytest.mark.parametrize("tool,command", DIRECT)
def test_a_direct_call_of_the_runner_gets_one_note_and_no_decision(tmp_path, tool, command):
    lab, env = lab_with_runner(tmp_path), env_for(tmp_path)
    code, out, _ = note(lab, env, tool, command)
    doc = json.loads(out)["hookSpecificOutput"]
    assert code == 0 and decision(out) is None and doc["hookEventName"] == "PreToolUse"
    assert doc["additionalContext"] == hooks.RUN_NOTE.format(runner="python bt.py")
    assert doc["additionalContext"].startswith("Not logged: this runs the lab's backtest runner (`python bt.py`) directly")


@pytest.mark.parametrize("tool,command", NOT_DIRECT)
def test_qwk_run_and_other_commands_get_nothing(tmp_path, tool, command):
    lab, env = lab_with_runner(tmp_path), env_for(tmp_path)
    assert note(lab, env, tool, command) == (0, "", "")


def test_no_runner_in_lab_toml_or_no_lab_says_nothing(tmp_path):
    env = env_for(tmp_path)
    lab = make_lab(tmp_path / "lab").resolve()
    assert note(lab, env, "Bash", "python bt.py") == (0, "", "")
    (tmp_path / "bare").mkdir()
    assert note(tmp_path / "bare", env, "Bash", "python bt.py") == (0, "", "")


def test_the_note_is_wired_into_the_one_shell_launch_and_the_stop_hook():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text())
    shell = [(g["matcher"], h["command"]) for g in doc["hooks"]["PreToolUse"] for h in g["hooks"]
             if "run-note" in h["command"]]
    assert len(shell) == 1
    matcher, command = shell[0]
    assert re.search(matcher, "Bash") and re.search(matcher, "PowerShell") and not re.search(matcher, "Read")
    assert command.endswith("inbox+learn-reveal+run-note+search-cap")
    [stop] = [h["command"] for g in doc["hooks"]["Stop"] for h in g["hooks"]]
    assert stop.endswith("+run-turn")
    # with the inbox's deny, the note still rides along and the deny still wins
    assert "permissionDecision" not in json.dumps(doc)


def test_the_merged_launch_keeps_the_inbox_deny_and_adds_the_note(tmp_path):
    lab, env = lab_with_runner(tmp_path), env_for(tmp_path)
    vendor = vendor_file(env)
    out = hooks.run("inbox+learn-reveal+run-note",
                    call("Bash", lab, {"command": f"python bt.py; head {vendor}"}), env, NOW)[1]
    hso = json.loads(out)["hookSpecificOutput"]
    assert hso["permissionDecision"] == "deny" and hso["additionalContext"].startswith("Not logged:")


# ---------- the Codex port ----------

def _install(lab: Path, *args) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), *args], out=out, err=err)
    return code, out.getvalue() + err.getvalue()


def _codex_commands(doc: dict, event: str, target: str) -> list[str]:
    return [h["command"] for g in doc["hooks"].get(event, [])
            if not g.get("matcher") or re.search(g["matcher"], target) for h in g["hooks"]]


def test_the_codex_port_carries_run_note_and_run_turn(tmp_path):
    lab = lab_with_runner(tmp_path)
    assert _install(lab, "--server", "tradingview")[0] == 0
    doc = json.loads((lab / ".codex" / "hooks.json").read_text())
    for tool in ("Bash", "PowerShell"):
        assert any("+run-note" in c and c.endswith(" --codex") for c in _codex_commands(doc, "PreToolUse", tool)), tool
    assert any("+run-turn --codex" in c for c in _codex_commands(doc, "Stop", ""))


def test_without_tradingview_codex_still_gets_every_other_hook(tmp_path):
    lab = lab_with_runner(tmp_path)
    code, text = _install(lab)
    assert code == 1 and "--no-tradingview" in text and not (lab / ".codex").exists()
    code, text = _install(lab, "--no-tradingview")
    assert code == 0 and "no TradingView server" in text
    doc = json.loads((lab / ".codex" / "hooks.json").read_text())
    assert codex.PLACEHOLDER not in json.dumps(doc) and "tv-codex" not in json.dumps(doc)
    assert any("+run-note" in c and c.endswith(" --codex") for c in _codex_commands(doc, "PreToolUse", "Bash"))


def test_the_codex_command_gives_the_note_as_context(tmp_path):
    """Through the rendered command and a `qwk` that runs this checkout, as Codex runs a hook: JSON on stdin."""
    import codex_harness as cx
    lab = lab_with_runner(tmp_path)
    _install(lab, "--no-tradingview")
    doc = json.loads((lab / ".codex" / "hooks.json").read_text())
    [cmd] = _codex_commands(doc, "PreToolUse", "Bash")
    env = {"PATH": f"{cx.qwk_shim(tmp_path)}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path / "home"),
           "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}
    ev = {"session_id": "c1", "cwd": str(lab), "hook_event_name": "PreToolUse", "tool_name": "Bash",
          "tool_input": {"command": "python bt.py 10"}}
    r = subprocess.run(["/bin/sh", "-c", cmd], input=json.dumps(ev), capture_output=True, text=True, env=env,
                       cwd=str(lab), timeout=60)
    hso = json.loads(r.stdout)["hookSpecificOutput"]
    assert r.returncode == 0 and "permissionDecision" not in hso and hso["additionalContext"].startswith("Not logged:")


def test_the_contract_documented_in_the_lab_toml_template_works_as_written(tmp_path):
    """Uncommenting the template's runner lines gives TOML that qwk run reads, with the stdout pattern as documented."""
    import tomllib
    text = (ROOT / "templates" / "lab" / "lab.toml.template").read_text(encoding="utf-8")
    lines = [l[2:] for l in text.splitlines() if re.match(r"# runner(_results|_stdout)? = ", l)]
    assert [l.split(" =")[0] for l in lines] == ["runner", "runner_results", "runner_stdout"]
    doc = tomllib.loads("\n".join(lines))
    assert doc["runner_results"] == "results.json"
    lab = make_lab(tmp_path / "lab", extra=[l for l in lines if l.startswith("runner_stdout")][0]).resolve()
    _, out, _ = qwk(lab, "run", "--", PY, "-c", "print('net=-0.5% hold=0.02 trades=12')")
    assert facts(out).endswith("net -0.5% vs holding +2.0% · 12 trades")
