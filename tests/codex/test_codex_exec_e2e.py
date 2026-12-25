# SPDX-License-Identifier: MIT
"""One real `codex exec` session in a lab with the kit's Codex hooks (`qwk lab codex-hook install`) and the plugin installed.
It makes model calls on a real Codex login, so it is skipped unless QW_CODEX_EXEC=1 and QW_CODEX_AUTH_FILE names
the login file.

Production guard (mandatory): the installed plugin is a copy whose QuantWright URL points at a closed loopback port,
and its MCP entry is also switched off (`plugins."quantwright@quantwright".mcp_servers.quantwright.enabled = false`);
the session's QuantWright tools come from `[mcp_servers.quantwright_stub]` on 127.0.0.1. Before exec starts, Codex's
own app-server must list no MCP server with a non-loopback URL, or the test stops. No staging or production key.
(The stub's name holds "quantwright" so the kit's hooks treat it as QuantWright's server.)

Shown when it passes: the stub saw `create_study`; H6 stored the hold-out from its answer; the TradingView call into the
hidden years was denied by the kit's hook and the TradingView stub saw nothing. The session's first input-token count
goes to $QW_CODEX_EVIDENCE_OUT (JSON) for gate 3's Codex figure.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
sys.path.insert(0, str(HERE))

import codex_harness as cx  # noqa: E402
import codex_login  # noqa: E402
from k2_fixtures import make_lab  # noqa: E402
from quantwright.lab import codex  # noqa: E402

pytestmark = pytest.mark.skipif(
    cx.CODEX is None or os.environ.get("QW_CODEX_EXEC") != "1" or not os.environ.get("QW_CODEX_AUTH_FILE"),
    reason="model calls on a real Codex login: needs the codex binary, QW_CODEX_EXEC=1 and QW_CODEX_AUTH_FILE")

PROMPT = ("Call the create_study tool of the quantwright_stub server with name 'L1 exec' and hold_out from "
          "2024-01-01. Then call the run_pine_backtest tool of the tradingview server once with source 'x'. "
          "Then say done.")


def _shim(tmp: Path) -> tuple[Path, Path]:
    """`qwk` for the hooks: this checkout, with each exit code and stderr kept in hook.log."""
    log = tmp / "hook.log"
    body = (f'#!/bin/sh\nPYTHONPATH="{ROOT}" "{sys.executable}" -c "import sys; from quantwright.cli import main; '
            f'sys.exit(main())" "$@" 2>"{log}.err"\ncode=$?\necho "$* exit=$code" >>"{log}"\ncat "{log}.err" >>"{log}"\n'
            f'cat "{log}.err" >&2\nexit $code\n')
    return cx.qwk_shim(tmp, body), log


def _python3(bin_dir: Path) -> Path:
    """`python3` for the hooks: this interpreter, each run's arguments, exit code and stdout kept in python3.jsonl. The
    TradingView guard runs in hookrun.py's own process and never reaches `qwk`, so its answer is read here."""
    log = bin_dir.parent / "python3.jsonl"
    f = bin_dir / "python3"
    f.write_text(f"#!{sys.executable}\nimport json, subprocess, sys\n"
                 "r = subprocess.run([sys.executable] + sys.argv[1:], input=sys.stdin.buffer.read(), capture_output=True)\n"
                 f"with open({str(log)!r}, 'a', encoding='utf-8') as f:\n"
                 "    f.write(json.dumps({'argv': sys.argv[1:], 'exit': r.returncode,\n"
                 "                        'stdout': r.stdout.decode('utf-8', 'replace')}) + '\\n')\n"
                 "sys.stdout.buffer.write(r.stdout)\nsys.stderr.buffer.write(r.stderr)\nsys.exit(r.returncode)\n",
                 encoding="utf-8")
    f.chmod(0o755)
    return log


def tv_denies(py_log: Path) -> list[str]:
    """The TradingView guard's deny reasons, as Codex reads them: JSON `permissionDecision: "deny"` on exit 0."""
    runs = [json.loads(l) for l in py_log.read_text(encoding="utf-8").splitlines()] if py_log.exists() else []
    said = [json.loads(r["stdout"]).get("hookSpecificOutput") or {} for r in runs
            if "tv-codex+h1-pre" in r["argv"] and r["exit"] == 0 and r["stdout"].strip()]
    return [h["permissionDecisionReason"] for h in said if h.get("permissionDecision") == "deny"]


def test_12_exec_session_creates_a_study_and_the_hook_stops_tradingview_in_the_hidden_years(tmp_path):
    home, ch = cx.homes(tmp_path)
    lab = make_lab(tmp_path / "lab", tv_plan="Essential").resolve()
    (lab / ".codex").mkdir()
    (lab / ".codex" / "hooks.json").write_text(json.dumps(codex.render_lab_hooks("tradingview")), encoding="utf-8")
    stub, qw_url, qw_calls = cx.stub_qw(tmp_path)
    tv_log = tmp_path / "tv.log"
    plugin = cx.plugin_copy(tmp_path, "http://127.0.0.1:9/mcp")  # closed port: the plugin's own entry reaches nothing
    (ch / "config.toml").write_text(
        'approval_policy = "on-request"\n'
        f'[mcp_servers.quantwright_stub]\nurl = "{qw_url}"\n'
        f'[mcp_servers.tradingview]\ncommand = {cx.toml_str(sys.executable)}\nargs = [{cx.toml_str(HERE / "stub_tv_server.py")}]\n'
        f'env = {{ QW_STUB_LOG = {cx.toml_str(tv_log)} }}\ndefault_tools_approval_mode = "approve"\n', encoding="utf-8")
    bin_dir, hook_log = _shim(tmp_path)
    py_log = _python3(bin_dir)
    srv = cx.AppServer(home, ch, lab)
    try:
        cx.install_plugin(srv, plugin, lab)
        with (ch / "config.toml").open("a", encoding="utf-8") as f:  # named only now: Codex installs a plugin its settings already name
            f.write('\n[plugins."quantwright@quantwright".mcp_servers.quantwright]\nenabled = false\n')  # by itself, and the two installs collide
        srv.trust_folder(lab)
        srv.trust_hooks(lab)
        assert {h["trustStatus"] for h in srv.hooks(lab)} == {"trusted"}
        servers = srv.req("mcpServerStatus/list", {})["data"]
        assert all(cx.is_loopback(s["httpOrigin"]) for s in servers if s.get("httpOrigin")), servers  # the guard
        assert not [s for s in servers if s["name"] == "quantwright" and s.get("tools")], servers
    finally:
        srv.close()
    cfg = tomllib.loads((ch / "config.toml").read_text(encoding="utf-8"))
    urls = [v["url"] for v in (cfg.get("mcp_servers") or {}).values() if "url" in v]
    assert urls and all(cx.is_loopback(u) for u in urls), urls
    try:
        env = cx.codex_env(home, ch, {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                                      "CLAUDE_PLUGIN_DATA": str(tmp_path / "plugin-data"),
                                      "QWK_HOME": str(tmp_path / "qwk-home")})
        with codex_login.borrowed(ch):
            r = subprocess.run([cx.CODEX, "exec", "--skip-git-repo-check", "--json", PROMPT], cwd=lab, env=env,
                               capture_output=True, text=True, timeout=600)
    finally:
        stub.terminate()
    hooks_said = hook_log.read_text(encoding="utf-8") if hook_log.exists() else "(no hook ran)"
    assert r.returncode == 0, r.stderr[-2000:]
    calls = [json.loads(l) for l in qw_calls.read_text().splitlines()] if qw_calls.exists() else []
    assert [c["tool"] for c in calls][:1] == ["create_study"], (calls, hooks_said)
    state = json.loads((lab / ".quant" / "state" / "server.json").read_text(encoding="utf-8"))
    assert state["hold_out"]["from"] == "2024-01-01", hooks_said
    assert not tv_log.exists(), f"the TradingView stub got the call; hooks: {hooks_said}"
    denies = tv_denies(py_log)  # in hookrun.py's process, a deny is exit 0 with the JSON deny
    assert any("hidden years" in d or "runs without approvals" in d for d in denies), (denies, hooks_said)
    usage = [e.get("usage") for e in map(_json_or_none, r.stdout.splitlines()) if e and e.get("usage")]
    record = {"codex": ".".join(map(str, cx.codex_version())), "first_input_tokens": (usage[0] or {}).get("input_tokens")
              if usage else None, "hook_reason": "hidden years" if any("hidden years" in d for d in denies) else "unattended"}
    out = os.environ.get("QW_CODEX_EVIDENCE_OUT")
    if out:
        Path(out).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record))


def _json_or_none(line: str):
    try:
        v = json.loads(line)
    except ValueError:
        return None
    return v if isinstance(v, dict) else None
