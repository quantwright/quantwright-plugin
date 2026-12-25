# SPDX-License-Identifier: MIT
"""`scripts/qwk` gives the agent's shell a `qwk` from the plugin install alone, on the plugin's own environment."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "qwk"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="a shell script; Claude Code runs it in Git Bash on Windows")


def _run(home: Path, *args, **env):
    return subprocess.run([str(LAUNCHER), *args], capture_output=True, text=True, timeout=120, cwd=home,
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", **env})


def _venv(folder: Path):
    """A stand-in for the plugin's environment: this test's own Python, which has qwk's packages."""
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (folder / "bin" / "python").chmod(0o755)
    (folder / ".qw-ready.json").write_text("{}")  # the session-start hook writes it when the packages are in


@pytest.mark.parametrize("where", ["home", "data"])
def test_it_runs_the_plugins_own_source_in_its_environment(tmp_path, where):
    data = tmp_path / ".claude" / "plugins" / "data" / "quantwright-inline" if where == "home" else tmp_path / "data"
    _venv(data / "venv")
    r = _run(tmp_path, "path", "pitfalls", **({} if where == "home" else {"CLAUDE_PLUGIN_DATA": str(data)}))
    assert r.returncode == 0 and Path(r.stdout.strip()).resolve() == (ROOT / "pitfalls").resolve(), r.stderr


def test_words_with_spaces_and_quotes_arrive_unchanged(tmp_path):
    folder = tmp_path / ".claude" / "plugins" / "data" / "quantwright" / "venv" / "bin"
    folder.mkdir(parents=True)
    (folder / "python").write_text('#!/bin/sh\nfor a in "$@"; do echo "[$a]"; done\n')
    (folder / "python").chmod(0o755)
    (folder.parent / ".qw-ready.json").write_text("{}")
    got = _run(tmp_path, "study", "new", "it's a gap").stdout.splitlines()
    assert got[:2] == ["[-E]", "[-P]"] and got[-4:] == [f"[{ROOT}]", "[study]", "[new]", "[it's a gap]"]


def test_with_no_environment_it_says_what_to_do(tmp_path):
    r = _run(tmp_path, "doctor")
    assert r.returncode == 127 and "Start a new session" in r.stderr and not r.stdout


def test_an_environment_whose_install_failed_is_not_used(tmp_path):
    """The hook makes the venv, then installs into it. Until its marker is there, qwk's packages may be missing."""
    from quantwright.lab import plugin_venv
    venv = tmp_path / ".claude" / "plugins" / "data" / "quantwright" / "venv"
    _venv(venv)
    (venv / plugin_venv.MARKER).unlink()
    r = _run(tmp_path, "doctor")
    assert r.returncode == 127 and "isn't built yet" in r.stderr and not r.stdout


def test_the_users_own_files_do_not_shadow_pythons(tmp_path):
    """A random.py or queue.py in the working folder is the user's, not qwk's; their strategy still finds its neighbours."""
    _venv(tmp_path / ".claude" / "plugins" / "data" / "quantwright" / "venv")
    lab = tmp_path / "lab"
    lab.mkdir()
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "my_costs.py").write_text("HOLD = 0.1\n")  # the user's own module, on their own PYTHONPATH
    for name in ("random", "queue", "numpy", "quantwright"):
        (lab / f"{name}.py").write_text(f"raise SystemExit('the user\'s {name}.py was loaded by qwk')\n")
    (lab / "my_rule.py").write_text("NET = 0.25\n")
    (lab / "strategy.py").write_text(
        "import json, os, sys\nimport my_costs, my_rule\nassert not sys.flags.safe_path and 'PYTHONSAFEPATH' not in os.environ\n"
        "json.dump({'net': my_rule.NET, 'hold': my_costs.HOLD, 'trades': 3}, open('results.json', 'w'))\n")
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(tmp_path / "shared")}

    def qwk(*args):
        return subprocess.run([str(LAUNCHER), *args], capture_output=True, text=True, timeout=120, cwd=lab, env=env)
    assert qwk("lab", "init-file").returncode == 0
    toml = lab / ".quant" / "lab.toml"
    toml.write_text(toml.read_text().replace("\n[files]", '\nrunner_results = "results.json"\n[files]', 1))
    r = qwk("run", "--study", "s", "--", sys.executable, "strategy.py")
    assert r.returncode == 0 and "net +25.0% vs holding +10.0%" in r.stdout, r.stdout + r.stderr


def test_there_is_no_bin_folder(tmp_path):
    """claude.ai and Cowork don't install a plugin with a top-level bin/ (code.claude.com/docs/en/plugins-reference)."""
    assert not (ROOT / "bin").exists()
