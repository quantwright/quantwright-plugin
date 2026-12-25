# SPDX-License-Identifier: MIT
"""No Codex hook answers "ask": on Codex an ask marks the hook failed and the call goes ahead
(release/evidence/codex-0.163-step0.md). Two stops deny (the hidden years, nobody there); the TradingView count, used up
or not, is context with no decision, since Codex's own `default_tools_approval_mode = "prompt"` is the
human step there. Run through the real entry points: the commands the installed `.codex/hooks.json` names (through
/bin/sh, with a `qwk` that runs this checkout) and `hooks.run(..., codex=True)`, on the payloads Codex sent."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "tests" / "k2"))

import codex_harness as cx  # noqa: E402
import hostcmd  # noqa: E402
from k2_fixtures import make_lab  # noqa: E402
from quantwright.lab import hooks  # noqa: E402
from test_codex_port import FIX, commands, context, decision, fixture, install_all, run_env, run_hooks  # noqa: E402,F401

STATES = ("fresh", "after_tradingview", "over_the_cap", "sealed", "unattended")


def _lab_in(state: str, tmp_path: Path, env: dict) -> tuple[Path, dict]:
    extra = 'seal_date = "2024-01-01"' if state == "sealed" else ""
    lab = make_lab(tmp_path / state, tv_plan="Essential", extra=extra).resolve()
    doc, _ = install_all(lab)
    if state in ("after_tradingview", "over_the_cap"):
        for _ in range(10 if state == "over_the_cap" else 1):
            run_hooks(doc, fixture("post_tv_backtest", lab), env, lab)
    return lab, doc


def _tv(lab: Path, state: str) -> dict:
    ev = fixture("pre_tv_backtest", lab)
    if state == "unattended":
        ev["permission_mode"] = "bypassPermissions"
    return ev


@pytest.mark.parametrize("state,why", [
    ("sealed", "2024-01-01"),
    ("unattended", "without approvals"),
])
def test_each_stop_condition_denies_on_codex_with_its_message(tmp_path, run_env, state, why):
    lab, doc = _lab_in(state, tmp_path, run_env)
    [(code, out, err)] = run_hooks(doc, _tv(lab, state), run_env, lab)
    assert code == 0 and decision(out) == "deny" and why in out, (code, out, err)  # exit 0, see the next test


PWSH = shutil.which("pwsh") or shutil.which("powershell")


def _codex_reads(code: int, out: str, err: str) -> str | None:
    """What Codex 0.163 makes of a PreToolUse hook's answer (codex-rs hooks/src/events/pre_tool_use.rs): the JSON on
    exit 0, a block with the stderr reason on exit 2, and any other exit a failed hook, so the call goes ahead."""
    if code == 0:
        return decision(out)
    return "deny" if code == 2 and err.strip() else None


@pytest.mark.parametrize("state,why", [
    ("sealed", "2024-01-01"),
    ("unattended", "without approvals"),
])
def test_each_stop_condition_still_denies_through_codex_on_windows_powershell(tmp_path, run_env, state, why):
    """On Windows Codex 0.163 starts every hook command as `<PowerShell> -NoProfile -Command "<command>"` (codex-rs
    shell_detect.rs: PowerShell on Windows; session/mod.rs build_hooks_config), and -Command turns a native exit code
    other than 0 or 1 into 1 (about_Pwsh). So an exit-2 deny reaches Codex as exit 1, a failed hook, and the call goes
    ahead; only the JSON deny on exit 0 holds. Here PowerShell's rule is applied to the hook's own exit."""
    lab, doc = _lab_in(state, tmp_path, run_env)
    [(code, out, err)] = run_hooks(doc, _tv(lab, state), run_env, lab)
    assert _codex_reads(code if code in (0, 1) else 1, out, err) == "deny" and why in out, (code, out, err)


@pytest.mark.skipif(PWSH is None, reason="needs PowerShell (pwsh on the Linux and Windows CI runners)")
def test_the_unattended_deny_holds_when_powershell_starts_the_hook_as_codex_does(tmp_path, run_env):
    """The same, through a real PowerShell, started as Codex starts a hook on Windows: the JSON on stdin, in the lab."""
    lab, doc = _lab_in("unattended", tmp_path, run_env)
    [cmd] = commands(doc, _tv(lab, "unattended"))
    env = hostcmd.host_env({**run_env, "PATH": run_env["PATH"] + os.pathsep + os.environ["PATH"]})
    r = subprocess.run([PWSH, "-NoProfile", "-Command", cmd], input=json.dumps(_tv(lab, "unattended")),
                       capture_output=True, text=True, encoding="utf-8", env={**os.environ, **env}, cwd=str(lab),
                       timeout=120)
    assert _codex_reads(r.returncode, r.stdout, r.stderr) == "deny", (r.returncode, r.stdout, r.stderr)


@pytest.mark.parametrize("state,says", [("fresh", "Our count of TradingView calls from this machine today (UTC): 0"),
                                        ("over_the_cap", "probably used up (10 of 10 by our count)")])
def test_the_count_is_context_with_no_decision(tmp_path, run_env, state, says):
    lab, doc = _lab_in(state, tmp_path, run_env)
    [(code, out, _)] = run_hooks(doc, _tv(lab, state), run_env, lab)
    assert code == 0 and decision(out) is None and says in context(out)


def test_any_ask_a_handler_gives_becomes_a_note_with_the_same_message(tmp_path, monkeypatch):
    """The dispatcher's mapping, for an ask no handler gives today: alone and joined with `+`."""
    lab = make_lab(tmp_path / "lab").resolve()
    env = {"CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}
    monkeypatch.setitem(hooks.HANDLERS, "h9", lambda ev, env, now: hooks.Result(0, hooks._pre("ask", "why this"), ""))
    ev = json.dumps(fixture("pre_tv_backtest", lab))
    assert decision(hooks.run("h9", ev, env)[1]) == "ask"  # Claude Code keeps its ask
    for name in ("h9", "h9+h3-pre"):
        out = hooks.run(name, ev, env, codex=True)[1]
        assert decision(out) is None and context(out) == "why this"


def test_no_codex_hook_output_anywhere_says_ask(tmp_path, run_env):
    """Every command in the installed file, on every recorded payload, in each lab state; then every handler through
    `hooks.run(..., codex=True)` on the same payloads."""
    seen = 0
    for state in STATES:
        lab, doc = _lab_in(state, tmp_path, run_env)
        for f in sorted(FIX.glob("*.json")):
            ev = fixture(f.stem, lab)
            if state == "unattended":
                ev["permission_mode"] = "bypassPermissions"
            for code, out, err in (run_hooks(doc, ev, run_env, lab) if commands(doc, ev) else []):
                seen += 1
                assert '"ask"' not in out, (state, f.stem, out)  # SessionStart's stdout is plain text, not JSON
            for name in [*hooks.HANDLERS, *hooks.CODEX_ONLY]:
                out = hooks.run(name, json.dumps(ev), dict(run_env), codex=True)[1]
                assert '"ask"' not in out, (state, f.stem, name, out)
    assert seen > 20


@pytest.mark.skipif(cx.CODEX is None, reason="needs the codex binary (no model call: a scripted provider on 127.0.0.1)")
def test_codex_session_with_approval_policy_never_has_its_tradingview_call_blocked(tmp_path):
    """The TradingView letter's fact 2, end to end in Codex's app-server: approval_policy "never" (nobody is asked),
    the kit's hooks installed and trusted, a scripted TradingView call. The guard must deny it; the stub never runs."""
    lab = make_lab(tmp_path / "lab").resolve()
    install_all(lab)
    seen = tmp_path / "payloads.jsonl"
    (tmp_path / "real").mkdir()
    real = shutil.which("qwk", path=str(cx.qwk_shim(tmp_path / "real")))  # qwk.cmd on Windows
    shim = cx.qwk_shim(tmp_path, f'#!/bin/sh\nin=$(cat)\nprintf "%s\\n" "$in" >>"{seen}"\n'
                                 f'printf "%s" "$in" | "{real}" "$@"\n',
                       f"import subprocess, sys\ndata = sys.stdin.buffer.read()\n"
                       f"with open({str(seen)!r}, 'ab') as f:\n    f.write(data + b'\\n')\n"
                       f"sys.exit(subprocess.run([{real!r}] + sys.argv[1:], input=data).returncode)\n")
    tv_log = tmp_path / "tv.log"
    prov, port, _ = cx.scripted_provider(tmp_path, [
        [{"type": "function_call", "name": "run_pine_backtest", "namespace": "mcp__tradingview",
          "arguments": {"source": "x"}}], [{"type": "message", "text": "done"}]])
    home, ch = cx.homes(tmp_path)
    (ch / "config.toml").write_text(
        'approval_policy = "never"\n' + cx.provider_config(port) +
        f'[mcp_servers.tradingview]\ncommand = {cx.toml_str(sys.executable)}\nargs = [{cx.toml_str(HERE / "stub_tv_server.py")}]\n'
        f'env = {{ QW_STUB_LOG = {cx.toml_str(tv_log)} }}\n', encoding="utf-8")
    srv = cx.AppServer(home, ch, lab, {"PATH": f"{shim}{os.pathsep}{os.environ['PATH']}",
                                       "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")})
    try:
        srv.trust_folder(lab)
        srv.trust_hooks(lab)
        srv.turn(lab)
    finally:
        srv.close()
        prov.terminate()
    modes = {json.loads(l).get("permission_mode") for l in seen.read_text().splitlines() if l.strip()}
    assert not tv_log.exists(), f"the TradingView call ran with approval_policy never; permission_mode seen: {modes}"
    assert modes & hooks.UNATTENDED, modes
