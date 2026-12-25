# SPDX-License-Identifier: MIT
"""Lab commands: `qwk lab seal set`, H8's data.lock lines, the kit's notice, `qwk lab band install` and the band
as a Codex status line provider, and the lockbox's managed Codex hooks."""
from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))

import hostcmd  # noqa: E402
from k2_fixtures import PINE, TV, call, env_for, make_lab  # noqa: E402
from quantwright.lab import band, cli as lab_cli, graph, hooks  # noqa: E402
from quantwright.lab.common import read_lab  # noqa: E402

NOW = dt.datetime(2026, 12, 6, 9, 0, tzinfo=dt.timezone.utc)
# The kit's notice, word for word.
NOTICE = ("This kit is built to keep TradingView's data on your screen: it checks for it before saving a file or calling "
          "QuantWright. It can't recognise a result you paste in yourself or bring from an earlier session. When you approve a plan, the kit saves a fingerprint of that plan on this computer, "
          "so you can register it later.")


def lab_cmd(*args, stdin=None) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", *args], out=out, err=err, stdin=stdin)
    return code, out.getvalue() + err.getvalue()


# ---------- 5. seal set before any study ----------

def test_5_seal_set_stops_a_codex_tradingview_run_into_the_hidden_years(tmp_path):
    lab = make_lab(tmp_path / "lab")
    env = env_for(tmp_path)
    into_2023 = call(TV, lab, {"source": PINE, "date_to": "2023-06-30"})
    assert hooks.run("tv-codex", into_2023, env, NOW) == (0, "", "")  # nothing known: nothing stops it
    code, text = lab_cmd("seal", "set", "2023-01-01", "--lab", str(lab))
    assert code == 0 and "Hidden years from 2023-01-01" in text
    assert not (lab / ".quant" / "state" / "server.json").exists()
    assert read_lab(lab)["seal_date"] == "2023-01-01"
    assert [e["seal_date"] for e in graph.read(lab) if e["type"] == "register"] == ["2023-01-01"]
    code, out, err = hooks.run("tv-codex", into_2023, env, NOW)
    assert code == 2 and "hidden years (from 2023-01-01 on)" in err
    assert hooks.run("tv-codex", call(TV, lab, {"source": PINE, "date_to": "2022-12-30"}), env, NOW)[0] == 0


def test_5b_seal_is_set_once(tmp_path):
    lab = make_lab(tmp_path / "lab")
    assert lab_cmd("seal", "set", "2023-01-01", "--lab", str(lab))[0] == 0
    assert lab_cmd("seal", "set", "2023-01-01", "--lab", str(lab)) == (0, "The hidden years already start on 2023-01-01.\n")
    code, text = lab_cmd("seal", "set", "2024-01-01", "--lab", str(lab))
    assert code == 1 and "Nothing was changed" in text and read_lab(lab)["seal_date"] == "2023-01-01"
    assert lab_cmd("seal", "set", "next year", "--lab", str(lab))[0] == 1


# ---------- 6. H8 lists the locked datasets ----------

def test_6_h8_prints_five_locked_datasets_and_the_rest_as_a_count(tmp_path):
    lab = make_lab(tmp_path / "lab")
    lock = {f"ds_{i:04x}": {"version": 1, "data_root": f"{i:064x}", "symbol": f"SYM{i}", "bar": "1D"} for i in range(7)}
    (lab / ".quant" / "data.lock").write_text(json.dumps(lock), encoding="utf-8")
    _, out, _ = hooks.run("h8", call("x", lab, source="startup"), env_for(tmp_path), NOW)
    rows = [l for l in out.splitlines() if l.startswith("data: ")]
    assert len(rows) == 5 and rows[0] == "data: ds_0000 · SYM0 1D · v1 · root 000000000000"
    assert "+2 more in .quant/data.lock" in out


# ---------- 7. the KIT Q1 notice ----------

def test_7_guard_install_and_codex_hook_install_print_the_kit_notice(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    lab = make_lab(tmp_path / "lab")
    code, text = lab_cmd("guard", "install", "--lab", str(lab), "--server", "tradingview")
    assert code == 0 and NOTICE in text
    for extra in ([], ["--all"]):
        lab2 = make_lab(tmp_path / f"lab{len(extra)}")
        code, text = lab_cmd("codex-hook", "install", "--lab", str(lab2), "--server", "tradingview", *extra)
        assert code == 0 and NOTICE in text
        assert 'default_tools_approval_mode = "prompt"' in text and "codex mcp login quantwright" in text


# ---------- 8. qwk lab band install ----------

def test_8_band_install_writes_the_status_line_once_and_keeps_a_users_own(tmp_path):
    lab = make_lab(tmp_path / "lab")
    settings = lab / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"permissions": {"ask": ["x"]}}), encoding="utf-8")
    code, text = lab_cmd("band", "install", "--lab", str(lab))
    assert code == 0 and "Wrote statusLine" in text
    doc = json.loads(settings.read_text(encoding="utf-8"))
    assert doc == {"permissions": {"ask": ["x"]}, "statusLine": band.status_line()}
    first = settings.read_bytes()
    code, text = lab_cmd("band", "install", "--lab", str(lab))
    assert code == 0 and settings.read_bytes() == first and "Left alone" in text
    mine = make_lab(tmp_path / "mine")
    (mine / ".claude").mkdir()
    (mine / ".claude" / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "my.sh"}}))
    code, text = lab_cmd("band", "install", "--lab", str(mine))
    assert code == 0 and "my.sh" in text and "Left alone" in text
    assert json.loads((mine / ".claude" / "settings.json").read_text())["statusLine"]["command"] == "my.sh"


def test_8b_band_status_line_provider_answers_codex(tmp_path):
    """The provider Codex 0.171+ polls: one statusline entrypoint in tools/list, the band for the thread's folder on
    resources/read, a null tree outside a lab."""
    lab = make_lab(tmp_path / "lab")
    snap = lambda cwd: {"_meta": {"com.openai/codex-statusline-state": {"thread": {"workspace": {"cwd": str(cwd)}}}},
                        "uri": band.URI}
    reqs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": snap(lab)},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": snap(tmp_path)}]
    code, text = lab_cmd("band", "mcp", stdin=io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"))
    assert code == 0
    replies = {r["id"]: r for r in map(json.loads, text.splitlines())}
    assert set(replies) == {1, 2, 3, 4}
    [tool] = replies[2]["result"]["tools"]
    assert tool["_meta"]["openai/ui"]["entrypoints"] == [{"type": "statusline", "resourceUri": band.URI}]
    [c] = replies[3]["result"]["contents"]
    assert c["mimeType"] == "application/json" and json.loads(c["text"]) == band.band(lab)
    assert json.loads(replies[4]["result"]["contents"][0]["text"]) is None


# ---------- 10. the lockbox writes Codex's managed hooks ----------

def _lockbox():
    spec = importlib.util.spec_from_file_location("qw_lockbox", ROOT / "lockbox" / "quantwright-lockbox.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_10_lockbox_in_a_temp_root_writes_the_managed_codex_hooks_file(tmp_path):
    root = tmp_path / "root"
    r = subprocess.run([sys.executable, str(ROOT / "lockbox" / "quantwright-lockbox.py"), "install", "--kit", str(ROOT),
                        "--tv-server", "tradingview", "--codex", "--codex-pin-none", "--root", str(root)],
                       input="y\n", capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    system = _lockbox().codex_hooks_path(sys.platform)
    doc = json.loads((root / system.relative_to(system.anchor)).read_text(encoding="utf-8"))
    [pre] = doc["hooks"]["PreToolUse"]
    assert pre["matcher"] == "^mcp__tradingview__" and "onFailure" not in pre["hooks"][0]  # fails open
    cmd = pre["hooks"][0]["command"]
    assert "exit 2" not in cmd
    # the managed command itself denies an unattended TradingView call, with no qwk on PATH
    lab = make_lab(tmp_path / "lab")
    ev = call(TV, lab, {"source": PINE}, permission_mode="bypassPermissions")
    py = tmp_path / "bin"
    py.mkdir()
    if hostcmd.POSIX:
        (py / "python3").symlink_to(sys.executable)
    run = hostcmd.run(cmd, json.loads(ev), {"PATH": os.pathsep.join([str(py), "/usr/bin", "/bin"]), "HOME": str(tmp_path), **env_for(tmp_path)}, lab)
    assert run.returncode == 0 and "without approvals" in run.stderr  # a Codex deny exits 0, the JSON says deny
    assert json.loads(run.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert shlex.split(cmd)[4].endswith("quantwright/lab/hookrun.py")
