# SPDX-License-Identifier: MIT
"""`codex exec`, where nobody can answer: Codex runs a call by the server's labels. A study or a backtest goes through; the test on
the hidden years, labelled destructive, is refused. No model: a scripted provider on 127.0.0.1."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_harness as cx  # noqa: E402
import stub_qw_server  # noqa: E402


@pytest.mark.skipif(cx.CODEX is None, reason="needs the codex binary (no model call)")
@pytest.mark.parametrize("destructive", [False, True])
def test_a_study_runs_unattended_and_a_destructive_call_does_not(tmp_path, monkeypatch, destructive):
    lab = tmp_path / "lab"
    lab.mkdir()
    if destructive:  # the same stand-in with the held-out test's label
        text = Path(stub_qw_server.__file__).read_text(encoding="utf-8")
        (tmp_path / "stub_qw_server.py").write_text(text.replace('"destructiveHint": False', '"destructiveHint": True'), encoding="utf-8")
        monkeypatch.setattr(cx, "HERE", tmp_path)
    stub, url, calls = cx.stub_qw(tmp_path)
    monkeypatch.undo()
    prov, port, _ = cx.scripted_provider(tmp_path, [
        [{"type": "function_call", "name": "create_study", "namespace": "mcp__quantwright_stub", "arguments": {"name": "x"}}],
        [{"type": "message", "text": "done"}]])
    home, ch = cx.homes(tmp_path)
    (ch / "config.toml").write_text(f'{cx.provider_config(port)}[mcp_servers.quantwright_stub]\nurl = "{url}"\n', encoding="utf-8")
    try:
        r = subprocess.run([cx.CODEX, "exec", "-s", "read-only", "--skip-git-repo-check", "--json", "go"], cwd=lab, env=cx.codex_env(home, ch),
                           capture_output=True, text=True, encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
    finally:
        stub.terminate()
        prov.terminate()
    assert r.returncode == 0, r.stderr[-2000:]
    got = [json.loads(x)["tool"] for x in calls.read_text().splitlines()] if calls.exists() else []
    assert got == ([] if destructive else ["create_study"]), r.stdout
    # Codex 0.163 says "requires approval", 0.180 "interactive approval is unavailable in exec mode".
    assert any(words in r.stdout for words in ("requires approval", "approval is unavailable")) is destructive
