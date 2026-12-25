# SPDX-License-Identifier: MIT
"""hooks.json and the runner, the count band, and the lockbox (static parts)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from quantwright.lab import band, graph, hooks, lockbox
from quantwright.lab.common import set_lab_keys

from k2_fixtures import PINE, QW, ROOT, TV, call, decision, env_for, make_lab

HOOKS_JSON = ROOT / "hooks" / "hooks.json"


def _entries():
    doc = json.loads(HOOKS_JSON.read_text())
    for event, groups in doc["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                yield event, g.get("matcher"), h


# ---------- hooks.json ----------

def test_every_hook_entry_names_a_real_handler_through_the_plugin_wrappers():
    seen = set()
    for event, matcher, h in _entries():
        assert h["type"] == "command" and isinstance(h.get("timeout"), int)
        cmd = h["command"]
        assert "CLAUDE_PLUGIN_DATA" not in cmd  # qwk only through the wrapper
        # No shell wrapper; the gate for the broad MCP hooks is Python started by uv
        assert cmd.startswith(('cd "${CLAUDE_PLUGIN_ROOT}"; python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/qw_launch.py" ', 'cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "${CLAUDE_PLUGIN_ROOT}" python -S -E "${CLAUDE_PLUGIN_ROOT}/hooks/qw_gate.py" ',
                               'cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "${CLAUDE_PLUGIN_ROOT}" python -S -E "${CLAUDE_PLUGIN_ROOT}/hooks/qw_launch.py" h2')), cmd
        name = cmd.split()[-1]
        if name != "artifact-check":
            for part in name.split("+"):  # one launch may run several handlers, joined with +
                assert part in hooks.HANDLERS, part
                seen.add(part)
    assert seen == set(hooks.HANDLERS)


def test_no_hook_sets_onfailure_block():
    """The artifact check and the MCP guards once set onFailure "block".
    Every hook fails open, so none carries it; the artifact check still blocks once on its finding."""
    must = {"h2": "PreToolUse", "artifact-check": "PostToolUse", "h1-pre+h12": "PreToolUse"}
    found = {}
    for event, matcher, h in _entries():
        key = "artifact-check" if "artifact-check" in h["command"] else h["command"].split()[-1]
        assert key == "artifact-check" or "h2" not in key.split("+") or key == "h2"  # a guard is never merged
        if key in must:
            found[key] = (event, matcher, h.get("onFailure"))
        assert h.get("onFailure") != "block", key
    assert found["h2"] == ("PreToolUse", "^mcp__.+__(describe_data|create_study|run_backtest|get_result|run_held_out_test|compare_trades|delete_study|freeze_strategy|list_freezes|withdraw_freeze|analyze_run|get_job|share_result|get_series)$", "continue")
    assert found["artifact-check"] == ("PostToolUse", "^(Write|Edit)$", None)
    assert found["h1-pre+h12"] == ("PreToolUse", "^mcp__", "continue")


def test_the_events_and_matchers_follow_the_hooks_table():
    # The TradingView hooks match TradingView-named servers only; each event starts Python once (handlers joined with +)
    pairs = {(e, h["command"].split()[-1]) for e, m, h in _entries()}
    pairs |= {(e, p) for e, n in list(pairs) for p in n.split("+")}
    for want in [("PreToolUse", "h1-pre"), ("PostToolUse", "h1-post"), ("PostToolUse", "h3-post"),
                 ("PostToolUseFailure", "h1-post"), ("PostToolUse", "h9"), ("PreToolUse", "h12"),
                 ("PostToolUse", "h13"), ("PostToolUse", "h10"), ("SessionStart", "h8"), ("Stop", "run-turn"),
                 ("PreToolUse", "h3-pre")]:
        assert want in pairs, want


def test_the_session_start_digest_is_not_cancelled_by_a_stalled_start():
    """h8 needs no venv, lock or network, but under a starved machine (nice 19 + taskpolicy -b) its two Python starts
    stalled for 8-10 s: Claude Code cancelled it at the old 10 s timeout (2 of 53 sessions, 4 hook runs) and the
    init offer and the lab lines were lost. The SessionStart hooks run in parallel and the session waits for the venv
    hook (600 s), so a longer h8 timeout adds no wait on a first session. 60 s is 6x the worst h8 seen (9.2 s)."""
    t = {h["command"].split()[-1]: h["timeout"] for e, m, h in _entries() if e == "SessionStart"}
    assert t["venv"] >= t["h8"] >= 60, t


def _qwk_hook(name, raw, env):
    """`qwk hook <name>` as a Python entry point: the same code the `qwk` command runs, on any OS."""
    env = {**env, "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")}
    return subprocess.run([sys.executable, "-m", "quantwright.cli", "hook", name], input=raw, capture_output=True,
                          text=True, env=env, timeout=60)


def test_the_runner_end_to_end(tmp_path):
    env = {**os.environ, **env_for(tmp_path)}
    lab = make_lab(tmp_path / "lab")
    r = _qwk_hook("h2", "{", env)
    assert r.returncode == 0 and r.stdout == "" and "QuantWright hook h2: couldn't run" in r.stderr  # fails open
    r = _qwk_hook("h1-pre", call(TV, lab, {"source": PINE}), env)
    assert r.returncode == 0 and decision(r.stdout) == "ask"


def test_h2_never_blocks_when_python_itself_fails(tmp_path):
    """If Python dies before the handler runs, the exit is neither 0 nor 2, and hooks.json sets no onFailure on
    H2, so Claude Code treats it as a non-blocking error and the call goes ahead."""
    env = {**os.environ, **env_for(tmp_path), "PYTHONPATH": str(tmp_path)}
    (tmp_path / "sitecustomize.py").write_text("raise SystemExit(1)\n")
    r = subprocess.run([sys.executable, "-m", "quantwright.cli", "hook", "h2"],
                       input=call(QW + "describe_data", tmp_path), capture_output=True, text=True, env=env, timeout=30)
    assert r.returncode not in (0, 2)
    assert [h for e, m, h in _entries() if h["command"].endswith("qw_launch.py\" h2")][0]["onFailure"] == "continue"


# ---------- the band ----------

def test_band_shows_both_left_today_figures_and_each_moves_by_one(tmp_path):
    env = env_for(tmp_path)
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    set_lab_keys(lab, {"tv_server": "tradingview"})
    st = lab / ".quant" / "state" / "server.json"
    st.parent.mkdir(parents=True)
    now = dt.datetime.now(dt.timezone.utc)
    st.write_text(json.dumps({"research_state": {"n": 20, "runs_left_today": 147, "hold_out": {"state": "unopened"}},
                              "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}))
    for i in range(3):
        graph.append(lab, "version", {"content_hash": str(i)})
    b = band.band(lab, env, now)
    assert b == ("N 23 (20 counted · 3 logged) · hidden years: unopened · TradingView: 10 of 10 left today (our count) "
                 "· server: 147 runs left today")
    hooks.run("h1-post", call(TV, lab, {"source": PINE}), env, now)
    st.write_text(json.dumps({"research_state": {"n": 21, "runs_left_today": 146, "hold_out": {"state": "unopened"}},
                              "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}))
    b2 = band.band(lab, env, now)
    assert "TradingView: 9 of 10 left today (our count)" in b2 and "server: 146 runs left today" in b2
    later = now + dt.timedelta(hours=25)
    assert band.band(lab, env, later).endswith(f"server counts as of {now.date().isoformat()}")


@pytest.mark.parametrize("planned,ran,text", [
    (20, 23, "Planned 20 versions, ran 23: 3 more than planned."),
    (20, 20, "Planned 20 versions, ran 20: as planned."),
    (20, 17, "Planned 20 versions, ran 17: 3 fewer than planned.")])
def test_plan_versus_done(planned, ran, text):
    assert band.plan_vs_done(planned, ran) == text


# ---------- the lockbox ----------

def _script():
    spec = importlib.util.spec_from_file_location("qw_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def codex_template_problems(text: str, servers: dict) -> list[str]:
    doc = tomllib.loads(text)
    bad = []
    if "never" in doc.get("allowed_approval_policies", ["never"]):
        bad.append('"never" is still allowed')
    if doc.get("features", {}).get("hooks") is not True:
        bad.append("hooks not pinned on")
    rules = [tuple(r["pattern"]) for r in doc.get("rules", {}).get("prefix_rules", []) if r.get("decision") == "prompt"]
    for cmd in (("qwk", "unseal"), ("qwk", "rule-freeze")):
        if cmd not in rules:
            bad.append(f"{' '.join(cmd)} does not prompt")
    pinned = set(doc.get("mcp_servers", {}))
    if pinned and pinned != set(servers):
        bad.append(f"pins {sorted(pinned)} but the config has {sorted(servers)}: the others would be switched off")
    return bad


def test_codex_requirements_parse_and_list_every_server():
    servers = {"tradingview": {"command": "npx"}, "quantwright": {"url": "https://quantwright.com/api/mcp"},
               "github": {"command": "gh-mcp"}}
    text = _script().render_codex(servers)
    assert codex_template_problems(text, servers) == []
    assert codex_template_problems(_script().render_codex(None), servers) == []  # pins nothing


def test_a_planted_template_pinning_only_tradingview_fails():
    servers = {"tradingview": {"command": "npx"}, "quantwright": {"url": "https://q"}}
    planted = _script().render_codex({"tradingview": servers["tradingview"]})
    assert codex_template_problems(planted, servers)
    with_never = _script().render_codex(servers).replace('"untrusted"', '"never", "untrusted"')
    assert codex_template_problems(with_never, servers)


def test_claude_policy_holds_only_the_rule_and_the_budget_and_seal_hooks():
    doc = _script().render_claude(Path("/opt/kit"), "tradingview")
    assert doc["permissions"] == {"ask": ["mcp__tradingview__*"]}
    cmds = {h["command"].split()[-1] for groups in doc["hooks"].values() for g in groups for h in g["hooks"]}
    assert cmds == {"h1-pre", "h1-post", "h12"}
    assert "allowManagedHooksOnly" not in json.dumps(doc) and "sudo" not in json.dumps(doc)
    assert _script().render_claude(Path("/k"), "tv", True)["permissions"]["disableBypassPermissionsMode"] == "disable"


def test_script_warns_before_writing():
    text = (ROOT / "lockbox" / "quantwright-lockbox.py").read_text()
    for must in ("codex exec", "every project and every OS user", "Your own computer only", "Write these files?"):
        assert must in text


@pytest.mark.skipif(os.name != "posix", reason="who owns a file is asked on macOS and Linux only")
def test_status_label_exact_and_a_user_owned_file_is_not_installed(tmp_path):
    mine = tmp_path / "quantwright.json"
    mine.write_text("{}")
    if hasattr(os, "geteuid") and os.geteuid() == 0:  # a test run as root, as in a container: give the file to somebody else
        os.chown(mine, 1000, 1000)
    assert lockbox.status(mine, wsl=False, cloud=False) == (
        "Lockbox not installed (the policy file isn't owned by root). Your guards are the normal ones (best effort).")
    root_owned = Path("/etc/hosts")  # root-owned and not group- or world-writable on macOS and Linux
    if root_owned.exists() and root_owned.stat().st_uid == 0 and not root_owned.stat().st_mode & 0o022:
        assert lockbox.status(root_owned, wsl=False, cloud=False) == lockbox.LABEL
    assert lockbox.status(root_owned, wsl=True, cloud=False) == lockbox.WSL
    assert lockbox.status(tmp_path / "absent.json", wsl=False, cloud=False) is None


def test_no_shipped_text_claims_locked_or_unbypassable():
    """The user-facing strings never say "locked" (except "not locked") or "can't be bypassed"."""
    import ast
    texts = [(ROOT / "lockbox" / "README.md").read_text(encoding="utf-8")]
    for p in (ROOT / "quantwright" / "lab" / "lockbox.py", ROOT / "lockbox" / "quantwright-lockbox.py",
              ROOT / "quantwright" / "lab" / "hooks.py"):
        texts += [n.value for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    for t in texts:
        low = t.lower()
        assert "bypassed" not in low, t
        assert not re.search(r"(?<!not )\blocked\b", low), t


def test_the_lockbox_is_in_no_plugin_folder_and_the_plugin_writes_no_policy():
    """The bundle holds no lockbox script and no managed-settings or requirements writer."""
    spec = importlib.util.spec_from_file_location("bb", ROOT / "packaging" / "build_bundle.py")
    bb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bb)
    files = bb.bundle_files(ROOT)
    assert not [p for p in files if "lockbox" in p.relative_to(ROOT).parts]
    for p in files:
        if p.suffix in (".py", ".sh", "") and p.is_file():
            t = p.read_text(encoding="utf-8", errors="ignore")
            if "managed-settings" in t or "requirements.toml" in t:
                assert "write_text" not in t and "open(" not in t, p


# ---- an unreadable ~/.claude.json is no traceback ----

def test_an_unreadable_claude_json_gives_the_no_tradingview_line(tmp_path, monkeypatch):
    from quantwright.lab import guard, initlab
    home, lab = tmp_path / "home", tmp_path / "lab"
    home.mkdir()
    lab.mkdir()
    (home / ".claude.json").write_text('{"mcpServers": {"tradingview": {}}}')
    real = Path.read_text

    def blocked(self, *a, **k):
        if self.name == ".claude.json":
            raise PermissionError(1, "Operation not permitted", str(self))
        return real(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", blocked)
    assert guard.mcp_servers(lab, home) == {}
    assert "No TradingView MCP server found." in initlab.plan_text(lab, home)
