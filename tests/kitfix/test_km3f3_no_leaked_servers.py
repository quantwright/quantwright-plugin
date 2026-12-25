# SPDX-License-Identifier: MIT
"""tests/codex/test_codex_port.py leaves no local server running when its setup fails. A stub QuantWright
server (cx.stub_qw), started before `cx.AppServer(...)` and outside the try/finally that stopped it, outlived a run whose
AppServer failed to start (16 Dec: a kit-venv python on 127.0.0.1 under launchd for hours). Each started process is now
followed at once by a try whose finally stops it, and AppServer stops its own codex process when it can't start."""
from __future__ import annotations

import os
import ast
import subprocess
import sys
from pathlib import Path

import pytest

CODEX = Path(__file__).resolve().parents[1] / "codex"
sys.path.insert(0, str(CODEX))
import codex_harness as cx  # noqa: E402

STARTERS = {"stub_qw", "scripted_provider"}


def _starts(stmt) -> str | None:
    """The name a statement binds to a started process (`stub, url, calls = cx.stub_qw(...)`), else None."""
    if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call):
        f = stmt.value.func
        if isinstance(f, ast.Attribute) and f.attr in STARTERS:
            t = stmt.targets[0]
            return (t.elts[0] if isinstance(t, ast.Tuple) else t).id
    return None


def test_every_started_server_is_stopped_by_the_try_right_after_it():
    tree = ast.parse((CODEX / "test_codex_port.py").read_text(encoding="utf-8"))
    found = 0
    for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
        body = fn.body
        for i, stmt in enumerate(body):
            name = _starts(stmt)
            if not name:
                continue
            found += 1
            nxt = body[i + 1] if i + 1 < len(body) else None
            assert isinstance(nxt, ast.Try), (fn.name, name, "no try right after the start")
            stops = [n for n in ast.walk(ast.Module(body=nxt.finalbody, type_ignores=[]))
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "terminate"
                     and isinstance(n.func.value, ast.Name) and n.func.value.id == name]
            assert stops, (fn.name, name, "the finally does not stop it")
    assert found == 2  # test_11's stub and the guard test's scripted provider


@pytest.mark.skipif(os.name != "posix", reason="the fake codex is a sh script")
def test_an_app_server_that_cannot_start_stops_its_codex_process(tmp_path, monkeypatch):
    fake = tmp_path / "codex"
    fake.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setattr(cx, "CODEX", str(fake))
    monkeypatch.setattr(cx, "SANDBOX_EXEC", None)
    started = []
    real = subprocess.Popen

    def popen(*a, **k):
        p = real(*a, **k)
        started.append(p)
        return p
    monkeypatch.setattr(cx.subprocess, "Popen", popen)

    def no_answer(self, method, params, timeout=90):
        raise TimeoutError("no answer")
    monkeypatch.setattr(cx.AppServer, "req", no_answer)
    home, ch = cx.homes(tmp_path)
    with pytest.raises(TimeoutError):
        cx.AppServer(home, ch, tmp_path)
    [p] = started
    assert p.wait(timeout=5) is not None
