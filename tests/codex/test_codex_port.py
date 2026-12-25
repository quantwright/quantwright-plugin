# SPDX-License-Identifier: MIT
"""The kit's hooks ported to Codex (`qwk lab codex-hook install`, the default). Each test feeds a payload Codex itself sent
(tests/codex/fixtures, recorded on 0.163.0 with no model: release/evidence/codex-0.163-step0.md) through the command
the rendered `.codex/hooks.json` names, with a `qwk` that runs this checkout. Tests that run the `codex` binary skip
when it is absent, or older than the feature needs; none makes a model call or leaves loopback."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
sys.path.insert(0, str(HERE))

import codex_harness as cx  # noqa: E402
import hostcmd  # noqa: E402
from k2_fixtures import make_lab  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402
from quantwright.lab import hooks  # noqa: E402

FIX = HERE / "fixtures"


def fixture(name: str, lab: Path, **change) -> dict:
    ev = json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))
    ev["cwd"] = str(lab)
    ev.update(change)
    return ev


def install_all(lab: Path, server: str = "tradingview") -> tuple[dict, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", "codex-hook", "install", "--lab", str(lab), "--server", server], out=out, err=err)
    assert code == 0, err.getvalue()
    return json.loads((lab / ".codex" / "hooks.json").read_text(encoding="utf-8")), out.getvalue()


def commands(doc: dict, ev: dict) -> list[str]:
    """The commands Codex would run for this event: matcher as a regex search on the tool name (SessionStart: on the
    source); no matcher matches all."""
    name = ev["hook_event_name"]
    target = ev.get("source", "") if name == "SessionStart" else ev.get("tool_name", "")
    return [h["command"] for g in doc["hooks"].get(name, [])
            if not g.get("matcher") or re.search(g["matcher"], target) for h in g["hooks"]]


@pytest.fixture
def run_env(tmp_path):
    """`python3` is this interpreter (a wrapper first on PATH), so the hooks run on the kit venv's Python, not
    on whatever /usr/bin/python3 is (or isn't) on the machine. On Windows (no /bin/sh) hostcmd starts the commands
    with no shell, `python3` as this interpreter, and the `qwk` is a qwk.cmd running this checkout."""
    if os.name == "posix":
        py = tmp_path / "py"
        py.mkdir()
        (py / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        (py / "python3").chmod(0o755)
        path = f"{py}{os.pathsep}{cx.qwk_shim(tmp_path)}{os.pathsep}/usr/bin{os.pathsep}/bin"
    else:
        path = str(cx.qwk_shim(tmp_path))
    env = {"PATH": path, "HOME": str(tmp_path / "home"), "CLAUDE_PLUGIN_DATA": str(tmp_path / "plugin-data"),
           "QWK_HOME": str(tmp_path / "qwk-home")}
    (tmp_path / "home").mkdir()
    return env


@pytest.mark.skipif(os.name != "posix", reason="checks the /bin/sh wrapper; on Windows hostcmd runs this interpreter")
def test_0_the_hook_commands_run_on_this_interpreter(tmp_path, run_env):
    """The rendered commands start `python3`; on the test PATH that is this interpreter (the kit venv's), never
    the system's /usr/bin/python3, whose absence or sandboxing failed tests 1, 2, 3, 9 and the port test."""
    r = subprocess.run(["/bin/sh", "-c", 'python3 -c "import sys; print(sys.prefix)"'], capture_output=True, text=True,
                       env=run_env, cwd=str(tmp_path), timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == sys.prefix, (r.stdout, r.stderr)


def run_hooks(doc: dict, ev: dict, env: dict, cwd: Path) -> list[tuple[int, str, str]]:
    """Each matching command through /bin/sh, as Codex runs a hook command: JSON on stdin, in the session's cwd. On
    Windows with no shell (hostcmd)."""
    cmds = commands(doc, ev)
    assert cmds, f"no hook in the file matches {ev['hook_event_name']} {ev.get('tool_name')}"
    out = []
    for c in cmds:
        r = hostcmd.run(c, ev, env, cwd)
        out.append((r.returncode, r.stdout.strip(), r.stderr.strip()))
    return out


def decision(out: str) -> str | None:
    return ((json.loads(out) if out else {}).get("hookSpecificOutput") or {}).get("permissionDecision")


def context(out: str) -> str:
    return ((json.loads(out) if out else {}).get("hookSpecificOutput") or {}).get("additionalContext", "")


# ---------- 1. apply_patch into research/ after a TradingView call ----------

def test_1_codex_apply_patch_of_tradingview_rows_into_research_is_denied(tmp_path, run_env):
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    sid = json.loads((FIX / "pre_apply_patch_add.json").read_text())["session_id"]
    rows = "+2024-01-02,470.1,1200\n+2024-01-03,468.4,1100\n+2024-01-04,467.9,1300\n"
    note = fixture("pre_apply_patch_add", lab)
    write = fixture("pre_apply_patch_add", lab)
    write["tool_input"]["command"] = write["tool_input"]["command"].replace("+a note\n", rows)
    assert run_hooks(doc, write, run_env, lab) == [(0, "", "")]  # no TradingView call yet: nothing decided
    run_hooks(doc, fixture("post_tv_backtest", lab, session_id=sid), run_env, lab)
    assert decision(run_hooks(doc, note, run_env, lab)[0][1]) is None  # a note of the user's own is saved
    [(code, out, _)] = run_hooks(doc, write, run_env, lab)
    assert code == 0 and decision(out) == "deny"
    assert "building a dataset or archive" in out and "Nothing was sent" not in out
    # the same patch sent through the shell (`apply_patch <<EOF`) is denied too; a .pine file in the patch is not
    shell = fixture("pre_bash_apply_patch_heredoc", lab, session_id=sid)
    shell["tool_input"]["command"] = shell["tool_input"]["command"].replace("+a note\n", rows)
    assert decision(run_hooks(doc, shell, run_env, lab)[0][1]) == "deny"
    pine = fixture("pre_apply_patch_add", lab, tool_input={"command": "*** Begin Patch\n*** Add File: research/x.pine\n"
                                                                      "+//@version=6\n*** End Patch\n"})
    assert decision(run_hooks(doc, pine, run_env, lab)[0][1]) is None


# ---------- 2. the hold-out from create_study stops a TradingView run into the hidden years ----------

def test_2_create_study_hold_out_reaches_the_tradingview_guard(tmp_path, run_env):
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    tv = fixture("pre_tv_backtest", lab, tool_input={"source": "x", "date_to": "2025-06-30"})
    assert run_hooks(doc, tv, run_env, lab)[0][0] == 0  # no hold-out known yet
    assert run_hooks(doc, fixture("post_create_study", lab), run_env, lab)[0][0] == 0
    state = json.loads((lab / ".quant" / "state" / "server.json").read_text(encoding="utf-8"))
    assert state["hold_out"] == {"from": "2024-01-01", "study_id": "st_stub_1"}
    [(code, out, err)] = run_hooks(doc, tv, run_env, lab)
    assert code == 0 and decision(out) == "deny" and "hidden years (from 2024-01-01 on)" in err  # a deny exits 0
    before = fixture("pre_tv_backtest", lab, tool_input={"source": "x", "date_to": "2023-12-29"})
    assert run_hooks(doc, before, run_env, lab)[0][0] == 0


# ---------- 3. the TradingView count: context under the cap, deny over it, never ask ----------

def test_3_codex_count_is_context_under_the_cap_and_deny_over_it(tmp_path, run_env):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential").resolve()
    doc, _ = install_all(lab)
    tv = fixture("pre_tv_backtest", lab)
    [(code, out, err)] = run_hooks(doc, tv, run_env, lab)
    assert code == 0 and decision(out) is None and '"ask"' not in out
    assert "Our count of TradingView calls from this machine today (UTC): 0" in context(out)
    for _ in range(10):
        run_hooks(doc, fixture("post_tv_backtest", lab), run_env, lab)
    [(code, out, err)] = run_hooks(doc, tv, run_env, lab)
    assert code == 0 and "10 of 10" in context(out) and decision(out) is None and '"ask"' not in out + err


def test_3b_an_ask_never_reaches_codex(tmp_path):
    """The host adapter: H12's Claude Code `ask` (a seal date, no guard input) is a deny on Codex, and any other ask a
    handler gives turns into a note with the same words: Codex would mark the hook failed and run the call."""
    lab = make_lab(tmp_path / "lab", extra='seal_date = "2024-01-01"').resolve()
    env = {"CLAUDE_PLUGIN_DATA": str(tmp_path / "pd"), "QWK_HOME": str(tmp_path / "qh")}
    ev = json.dumps(fixture("pre_tv_backtest", lab))
    assert decision(hooks.run("h12", ev, env)[1]) == "ask"  # Claude Code
    assert decision(hooks.run("h12", ev, env, codex=True)[1]) == "deny"
    assert decision(hooks.run("h1-pre", ev, env, codex=True)[1]) is None
    assert hooks._codex_out(hooks._pre("ask", "why")) == hooks._context("PreToolUse", "why")


# ---------- 4. H2 needs no qwk, and fails open ----------

def test_4_h2_command_with_no_qwk_on_path_answers_from_the_kit_source(tmp_path):
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    ev = fixture("post_create_study", lab, hook_event_name="PreToolUse")
    ev.pop("tool_response")
    [cmd] = commands(doc, ev)
    py = tmp_path / "py"
    py.mkdir()
    if os.name == "posix":
        (py / "python3").symlink_to(sys.executable)
        bare = {"PATH": f"{py}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path)}
    else:  # hostcmd: `python3` is this interpreter, and nothing is on PATH
        bare = {"PATH": str(py), "HOME": str(tmp_path)}
    r = hostcmd.run(cmd, ev, bare, Path.cwd())
    assert r.returncode == 0 and decision(r.stdout) is None, (cmd, r.returncode, r.stderr)
    ev.update(tool_input={"name": "Net Profit: 12.5%"}, session_id="qwk-doctor")  # h2 knows this session as a probe
    r = hostcmd.run(cmd, ev, bare, Path.cwd())
    assert r.returncode == 0 and decision(r.stdout) == "deny", (r.stdout, r.stderr)


def test_4b_no_hook_fails_closed(tmp_path):
    """The artifact check, the last hook with `|| exit 2` and onFailure block, fails open too."""
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    rows = [(g.get("matcher", ""), h) for groups in doc["hooks"].values() for g in groups for h in g["hooks"]]
    assert [m for m, h in rows if h.get("onFailure") == "block" or "exit 2" in h["command"]] == []
    assert not re.search(r'"(allow|ask)"', json.dumps(doc))


# ---------- 9. H2 refuses a report's figures, not a name ----------

def test_9_h2_on_codex_denies_a_report_figure_and_not_a_script_name(tmp_path, run_env):
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    ev = fixture("post_create_study", lab, hook_event_name="PreToolUse", tool_input={"name": "RSI 2, net profit 12.5%"})
    ev.pop("tool_response")
    assert run_hooks(doc, ev, run_env, lab) == [(0, "", "")]  # no TradingView report in this session yet
    run_hooks(doc, fixture("post_tv_backtest", lab, session_id=ev["session_id"]), run_env, lab)
    [(code, out, _)] = run_hooks(doc, ev, run_env, lab)
    assert code == 0 and decision(out) == "deny" and "'name'" in out
    for name in ("RSI 2 on QQQ", "PUB;3f2a91 copy"):
        ev["tool_input"] = {"name": name}
        assert run_hooks(doc, ev, run_env, lab) == [(0, "", "")]


# ---------- the rest of the port, through the same commands ----------

def test_port_h6_h8_h10_h13b_through_the_rendered_commands(tmp_path, run_env):
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    [(code, out, _)] = run_hooks(doc, fixture("session_start", lab), run_env, lab)
    assert code == 0 and out.startswith("QuantWright lab (kit")  # SessionStart stdout is context on Codex
    (lab / "research" / "ideas").mkdir(parents=True)
    (lab / "research" / "ideas" / "x.py").write_text("print(1)\n", encoding="utf-8")
    patch = {"command": "*** Begin Patch\n*** Add File: research/ideas/x.py\n+print(1)\n*** End Patch\n"}
    assert run_hooks(doc, fixture("post_apply_patch_update", lab, tool_input=patch), run_env, lab)[0][0] == 0
    events = [json.loads(l) for l in (lab / "research" / "graph" / "events.jsonl").read_text().splitlines()]
    assert [e.get("path") for e in events if e["type"] == "version"] == ["research/ideas/x.py"]
    [(code, out, _)] = run_hooks(doc, fixture("stop", lab), run_env, lab)
    assert code == 0 and '"ask"' not in out


# ---------- 11. Codex lists the plugin's skills and MCP entry (app-server, no model) ----------

@pytest.mark.skipif(cx.CODEX is None, reason="the codex binary is not installed here")
def test_11_codex_lists_every_skill_and_the_quantwright_mcp_entry_and_none_of_claudes_hooks(tmp_path):
    stub, url, calls = cx.stub_qw(tmp_path)
    try:  # the stub stops even when the setup below fails (an AppServer that can't start leaked it)
        home, ch = cx.homes(tmp_path)
        lab = make_lab(tmp_path / "lab").resolve()
        plugin = cx.plugin_copy(tmp_path, url)
        srv = cx.AppServer(home, ch, lab)
        try:
            cx.install_plugin(srv, plugin, lab)
            skills = srv.req("skills/list", {"cwds": [str(lab)], "forceReload": True})["data"][0]["skills"]
            ours = sorted(s["name"] for s in skills if s["name"].startswith("quantwright:"))
            assert len(ours) == len(list((ROOT / "skills").glob("*/SKILL.md"))) == 17
            servers = srv.req("mcpServerStatus/list", {})["data"]
            assert all(cx.is_loopback(s.get("httpOrigin") or "http://127.0.0.1") for s in servers), servers  # guard
            qw = [s for s in servers if s["name"] == "quantwright"]
            assert qw and qw[0]["pluginId"] == "quantwright@quantwright" and "create_study" in qw[0]["tools"]
            assert [h for h in srv.hooks(lab) if h["source"] == "plugin"] == []  # Claude Code's hooks.json never loads
        finally:
            srv.close()
    finally:
        stub.terminate()


# ---------- needs a newer Codex: written now, skipped below the version ----------

@cx.needs((0, 173, 0), "onFailure (the guard carries none, so a timeout is a failed hook)")
def test_guard_that_times_out_lets_the_tradingview_call_go(tmp_path):
    """A turn against the scripted provider: the TradingView guard hangs past its timeout. It carries no
    onFailure block, so the stub TradingView server sees the call (never stricter than plain Codex)."""
    lab = make_lab(tmp_path / "lab").resolve()
    doc, _ = install_all(lab)
    for g in doc["hooks"]["PreToolUse"]:
        for h in g["hooks"]:
            h["timeout"] = 1
    (lab / ".codex" / "hooks.json").write_text(json.dumps(doc), encoding="utf-8")
    shim = tmp_path / "hang"
    shim.mkdir()
    (shim / "python3").write_text("#!/bin/sh\nsleep 5\n")  # the guard runs python3 (hookrun.py); it hangs
    (shim / "python3").chmod(0o755)
    tv_log = tmp_path / "tv.log"
    prov, port, _ = cx.scripted_provider(tmp_path, [
        [{"type": "function_call", "name": "run_pine_backtest", "namespace": "mcp__tradingview",
          "arguments": {"source": "x"}}], [{"type": "message", "text": "done"}]])
    try:  # the provider stops even when the setup below fails
        home, ch = cx.homes(tmp_path)
        (ch / "config.toml").write_text(
            'approval_policy = "on-request"\n' + cx.provider_config(port) +
            f'[mcp_servers.tradingview]\ncommand = {cx.toml_str(sys.executable)}\nargs = [{cx.toml_str(HERE / "stub_tv_server.py")}]\n'
            f'env = {{ QW_STUB_LOG = {cx.toml_str(tv_log)} }}\ndefault_tools_approval_mode = "approve"\n', encoding="utf-8")
        srv = cx.AppServer(home, ch, lab, {"PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"})
        try:
            srv.trust_folder(lab)
            srv.trust_hooks(lab)
            srv.turn(lab)
        finally:
            srv.close()
    finally:
        prov.terminate()
    assert tv_log.exists(), "the guard timed out and the TradingView call was blocked"


@cx.needs((0, 171, 0), "custom status lines from an MCP provider")
def test_codex_sees_the_band_as_a_status_line_provider(tmp_path):
    home, ch = cx.homes(tmp_path)
    lab = make_lab(tmp_path / "lab").resolve()
    (ch / "config.toml").write_text(
        f'[mcp_servers.quantwright-band]\ncommand = {cx.toml_str(cx.qwk_shim(tmp_path) / "qwk")}\nargs = ["lab", "band", "mcp"]\n',
        encoding="utf-8")
    feats = subprocess.run([cx.CODEX, "features", "list"], capture_output=True, text=True,
                           env=cx.codex_env(home, ch), timeout=60).stdout
    assert "tui_extensions_statusline" in feats
    srv = cx.AppServer(home, ch, lab)
    try:
        [band] = [s for s in srv.req("mcpServerStatus/list", {})["data"] if s["name"] == "quantwright-band"]
        meta = band["tools"]["band"].get("_meta") or band["tools"]["band"].get("meta") or {}
        assert meta["openai/ui"]["entrypoints"] == [{"type": "statusline", "resourceUri": "ui://quantwright/band"}]
    finally:
        srv.close()
