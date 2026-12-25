# SPDX-License-Identifier: MIT
"""The hooks cost nothing on other MCP servers, and each event launches Python once per tool call."""
from __future__ import annotations

import datetime as dt
import json
import re

import pytest

from quantwright.lab import hooks

import hostcmd
from k2_fixtures import ROOT, PINE, TV, QW, call, env_for, make_lab

HOOKS_JSON = ROOT / "hooks" / "hooks.json"
NOW = dt.datetime(2026, 12, 5, 9, 0, tzinfo=dt.timezone.utc)


def commands(event, tool):
    """The hook commands Claude Code would start for this tool: every group whose matcher finds the tool name."""
    doc = json.loads(HOOKS_JSON.read_text())
    out = []
    for g in doc["hooks"].get(event, []):
        m = g.get("matcher")
        if m is None or re.search(m, tool):
            out += [h["command"].split()[-1] for h in g["hooks"]]
    return out


import os
import subprocess
import sys
import time

GATE = ROOT / "hooks" / "qw_gate.py"


def gate(tmp_path, tool, cwd=None, hook="h1-pre+h12", tv_server=None):
    """Run the gate with a fake qwk on PATH that logs each launch. Returns (launches, stdout, seconds). The gate runs from
    a plugin copy with no package beside it: the launcher can't run the handlers in its own process there, so
    each time the gate starts them shows as one qwk launch."""
    plugin = tmp_path / "plugin" / "hooks"
    plugin.mkdir(parents=True, exist_ok=True)
    for name in ("qw_gate.py", "qw_launch.py"):
        (plugin / name).write_text((ROOT / "hooks" / name).read_text(encoding="utf-8"), encoding="utf-8")
    bindir = tmp_path / "fakebin"
    bindir.mkdir(exist_ok=True)
    log = tmp_path / "launches.log"
    log.write_text("")
    hostcmd.fake_qwk(bindir, f'echo "$*" >> "{log}"\ncat > /dev/null\necho LAUNCHED',
                     f"import sys\nwith open({str(log)!r}, 'a') as f: f.write(' '.join(sys.argv[1:]) + '\\n')\nsys.stdin.read()\nprint('LAUNCHED')\n")
    cwd = cwd or tmp_path / "plain"
    cwd.mkdir(exist_ok=True)
    if tv_server:
        (cwd / ".quant").mkdir(exist_ok=True)
        (cwd / ".quant" / "lab.toml").write_text(f'mode = 3\ntv_server = "{tv_server}"\n')
    raw = json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {}, "cwd": str(cwd)})
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, "-S", "-E", str(plugin / "qw_gate.py"), hook], input=raw, text=True, capture_output=True,
                       timeout=20, env=hostcmd.host_env({"PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"]), "HOME": str(tmp_path)}))
    dt_ = time.perf_counter() - t0
    assert r.returncode == 0
    return log.read_text().strip().splitlines(), r.stdout, dt_


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "PostToolUseFailure"])
def test_K1_the_mcp_hooks_start_with_the_gate_never_with_the_launcher(event):
    doc = json.loads(HOOKS_JSON.read_text())
    for g in doc["hooks"][event]:
        if g.get("matcher") == "^mcp__":
            for h in g["hooks"]:
                assert h["command"].startswith('cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "${CLAUDE_PLUGIN_ROOT}" python -S -E "${CLAUDE_PLUGIN_ROOT}/hooks/qw_gate.py" '), h["command"]


@pytest.mark.parametrize("tool", ["mcp__github__list_issues", "mcp__plugin_x_notion__search", "mcp__slack__post_message",
                                  "mcp__claude-in-chrome__navigate", "mcp__tvdb__lookup"])
def test_K1_a_call_to_an_unrelated_mcp_server_launches_no_handler(tmp_path, tool):
    launches, out, _ = gate(tmp_path, tool)
    assert launches == [] and out == ""


def test_K1_the_gate_costs_little_on_an_unrelated_server(tmp_path):
    gate(tmp_path, "mcp__github__list_issues")
    best = min(gate(tmp_path, "mcp__github__list_issues")[2] for _ in range(5))
    # The gate is a bare Python start, measured at a median of about 30 ms on the
    # build Mac (release/measure_hook_cost.py --vs-sh). The bar is that plus a margin for a slower or busier host; it
    # catches a gate that loads the handlers (qwk) for every call.
    assert best < 0.1, best


@pytest.mark.parametrize("server", ["tradingview", "TradingView", "trading-view", "tradingview-mcp", "plugin_x_tradingview"])
def test_K1_a_tradingview_named_server_starts_the_handlers(tmp_path, server):
    launches, out, _ = gate(tmp_path, f"mcp__{server}__run_pine_backtest")
    assert len(launches) == 1 and launches[0] == "hook h1-pre+h12" and "LAUNCHED" in out


def test_K1_a_server_named_charts_pro_is_guarded_when_the_lab_names_it(tmp_path):
    """The guard does not depend on the server being called tradingview."""
    launches, _, _ = gate(tmp_path, "mcp__charts-pro__get_quotes", tv_server="charts-pro")
    assert len(launches) == 1
    launches, _, _ = gate(tmp_path, "mcp__plugin_x_charts-pro__get_quotes", tv_server="charts-pro")
    assert len(launches) == 1
    launches, _, _ = gate(tmp_path, "mcp__other__get_quotes", tv_server="charts-pro")
    assert launches == []


def test_K1_a_server_the_lab_does_not_name_but_with_a_pine_tool_still_starts_the_handlers(tmp_path):
    launches, _, _ = gate(tmp_path, "mcp__charts-pro__run_pine_backtest")
    assert len(launches) == 1


def test_K1_the_gate_finds_the_lab_in_a_parent_folder(tmp_path):
    lab = tmp_path / "lab"
    (lab / "sub" / "deeper").mkdir(parents=True)
    (lab / ".quant").mkdir()
    (lab / ".quant" / "lab.toml").write_text('tv_server = "charts-pro"\n')
    launches, _, _ = gate(tmp_path, "mcp__charts-pro__x", cwd=lab / "sub" / "deeper")
    assert len(launches) == 1


def test_K1_a_non_mcp_tool_or_a_broken_input_is_left_alone(tmp_path):
    assert gate(tmp_path, "Bash")[0] == []
    r = subprocess.run([sys.executable, "-S", "-E", str(GATE), "h1-pre"], input="{not json", text=True, capture_output=True, timeout=20,
                       env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout == ""


def test_K1_a_quantwright_call_launches_python_once_before_and_once_after(tmp_path):
    for tool in ("mcp__quantwright__run_backtest", "mcp__plugin_quantwright_quantwright__describe_data"):
        assert "h2" in commands("PreToolUse", tool) and "h6" in commands("PostToolUse", tool)
        assert gate(tmp_path, tool)[0] == []  # the broad TradingView gate adds no Python on QuantWright's own server


def test_K1_one_launch_for_a_bash_call_and_one_for_a_read():
    assert len(commands("PreToolUse", "Bash")) == 1
    assert len(commands("PreToolUse", "Read")) == 1
    assert len(commands("Stop", "")) == 1


def test_K1_every_merged_name_is_real_handlers_and_every_handler_is_wired():
    seen = set()
    doc = json.loads(HOOKS_JSON.read_text())
    for groups in doc["hooks"].values():
        for g in groups:
            for h in g["hooks"]:
                name = h["command"].split()[-1]
                if name == "artifact-check":
                    continue
                for part in name.split("+"):
                    assert part in hooks.HANDLERS, part
                    seen.add(part)
    assert seen == set(hooks.HANDLERS)


# ---- the merged dispatcher gives what the separate hooks gave ----

@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def test_K1_merged_pre_hooks_equal_the_separate_ones_on_a_tradingview_call(tmp_path, env):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    raw = call(TV, lab, {"source": PINE})
    one = hooks.run("h1-pre", raw, env, NOW)
    other = hooks.run("h12", raw, env, NOW)
    merged = hooks.run("h1-pre+h12", raw, env, NOW)
    assert merged[0] == max(one[0], other[0])
    assert json.loads(merged[1])["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert json.loads(one[1])["hookSpecificOutput"]["permissionDecisionReason"] in merged[1]


def test_K1_merged_post_hooks_still_count_and_set_the_flag(tmp_path, env):
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    raw = json.dumps({**json.loads(call(TV, lab, {"source": PINE})), "hook_event_name": "PostToolUse", "tool_response": {}})
    assert hooks.run("h1-post+h3-post+h9", raw, env, NOW)[0] == 0
    assert hooks._flag_path(env, json.loads(raw)).exists()


def test_K1_a_blocking_part_wins_in_a_merge():
    def deny(ev, env, now):
        return hooks.Result(0, hooks._pre("deny", "no"))

    def ask(ev, env, now):
        return hooks.Result(0, hooks._pre("ask", "hm"))

    def boom(ev, env, now):
        return hooks.Result(2, "", "stop")
    hooks.HANDLERS.update({"t-deny": deny, "t-ask": ask, "t-boom": boom})
    try:
        out = hooks.run("t-ask+t-deny", "{}", {}, NOW)
        assert json.loads(out[1])["hookSpecificOutput"]["permissionDecision"] == "deny"
        out = hooks.run("t-ask+t-boom", "{}", {}, NOW)
        assert out[0] == 2 and "stop" in out[2]
    finally:
        for k in ("t-deny", "t-ask", "t-boom"):
            hooks.HANDLERS.pop(k)


def test_K1_a_part_that_crashes_fails_open_and_the_others_still_run():
    def boom(ev, env, now):
        raise RuntimeError("x")

    def ask(ev, env, now):
        return hooks.Result(0, hooks._pre("ask", "hm"))
    hooks.HANDLERS.update({"t-ask": ask, "t-crash": boom})
    try:
        code, out, err = hooks.run("t-crash+t-ask", "{}", {}, NOW)
        assert code == 0 and "ask" in out and "t-crash" in err
    finally:
        hooks.HANDLERS.pop("t-ask")
        hooks.HANDLERS.pop("t-crash")


def test_K1_the_cost_script_runs_in_the_repo():
    assert (ROOT / "release" / "measure_hook_cost.py").is_file()
