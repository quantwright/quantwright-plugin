# SPDX-License-Identifier: MIT
"""release/rehearse.py: it stops at the first failure, says so, and a passing one ends with what it can't prove. The full
rehearsal is run by hand (it installs from PyPI or uv's cache); these cases need neither."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import zipfile

import pytest
from gate_kit import ROOT

from release import rehearse


def make(tmp_path):
    a = argparse.Namespace(commit="HEAD", previous=tmp_path / "old.whl", python="3.13", tests=[])
    return rehearse.Rehearsal(a, tmp_path)


@pytest.fixture(autouse=True)
def no_uv(monkeypatch):
    real = subprocess.run
    monkeypatch.setattr(rehearse.subprocess, "run", lambda cmd, **k: real(["true"], **k) if cmd[0] == "uv" else real(cmd, **k))


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="the tree the wheel is tested from has no git history")
def test_it_stops_at_the_first_failure(tmp_path, capsys):
    assert rehearse.main(["0" * 40, "--previous", str(tmp_path / "old.whl")]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[1].startswith(" 1 FAIL") and out[-1] == "stopped at step 1; nothing after it ran"
    assert not any("can't prove" in line for line in out)


def test_what_it_cannot_prove_names_the_approval_publishing_and_windows():
    for word in ("approval", "trusted publishing", "Windows", "Claude Code"):
        assert word in rehearse.NOT_PROVEN


def test_red_a_wheel_with_something_else_in_it(tmp_path):
    r = make(tmp_path)
    r.dist.mkdir()
    r.run = lambda *a, **k: "ok"
    for name, bad in (("quantwright/cli.py", False), ("K2-SCOPE.md", True), ("tests/test_a.py", True), ("quantwright/_kit/pine/tests/a.py", True)):
        with zipfile.ZipFile(r.dist / "quantwright-1-py3-none-any.whl", "w") as z:
            z.writestr(name, "x")
        if bad:
            with pytest.raises(rehearse.Failed):
                r.contents()
        else:
            r.contents()


def test_red_a_card_that_says_another_figure(tmp_path):
    r = make(tmp_path)
    (tmp_path / "bt.py").write_text(rehearse.BACKTEST)
    subprocess.run([sys.executable, "bt.py"], cwd=tmp_path, check=True)
    want = json.loads((tmp_path / "results.json").read_text())
    good = {"strategy_return": want["net"], "buy_hold_return": want["hold"], "trades": want["trades"]}
    r.qwk = lambda *a, **k: json.dumps({"metrics": good})
    r.card(tmp_path)
    for key in good:
        r.qwk = lambda *a, key=key, **k: json.dumps({"metrics": {**good, key: good[key] + 1}})
        with pytest.raises(rehearse.Failed):
            r.card(tmp_path)
