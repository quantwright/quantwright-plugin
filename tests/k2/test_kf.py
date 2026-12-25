# SPDX-License-Identifier: MIT
"""`qwk` reachable from a plugin-only install (the Python launcher), errata.json as package data with a
date. Each guard has a planted twin that must fail."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import venv

import pytest

from quantwright import doctor, errata
from quantwright.lab import hooks

from k2_fixtures import ROOT, env_for, make_lab

NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
LAUNCH = ROOT / "hooks" / "qw_launch.py"
HOOKS_JSON = ROOT / "hooks" / "hooks.json"
INSTALL_LINE = "QuantWright's guard needs `qwk`. Start a new session so the plugin builds its own environment (this needs uv and Python 3.11 or later). Or install it yourself: `uv tool install quantwright`."
POSIX = os.name == "posix"


def _entries():
    for event, groups in json.loads(HOOKS_JSON.read_text())["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                yield event, g.get("matcher"), h


# ---------- 1. the launcher ----------

def plugin_copy(tmp_path, mutate=None):
    """A plugin folder with only the launcher in it: no `quantwright` package beside it, so step 3 can't work."""
    hooks_dir = tmp_path / "plugin" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    text = LAUNCH.read_text()
    text = mutate(text) if mutate else text
    (hooks_dir / "qw_launch.py").write_text(text)
    return hooks_dir / "qw_launch.py"


@pytest.fixture(scope="module")
def bare_python(tmp_path_factory):
    """An interpreter with no quantwright: a fresh venv (no pip, no site packages) made from this Python. The suite's
    Python has the kit installed (editable), so with it the launcher's step 3, `python -m quantwright`, always works and
    a machine with no install can't be reproduced."""
    d = tmp_path_factory.mktemp("bare") / "venv"
    venv.EnvBuilder(with_pip=False, system_site_packages=False, symlinks=POSIX).create(d)
    py = d / ("bin/python" if POSIX else "Scripts/python.exe")
    assert subprocess.run([str(py), "-I", "-c", "import quantwright"], capture_output=True, timeout=60).returncode != 0  # -I: not via our PYTHONPATH
    return str(py)


def launch(script, name, tmp_path, stdin="{}", path=None, extra=None, python=None):
    env = {"HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home"),
           "PATH": path if path is not None else str(tmp_path / "emptybin"), **(extra or {})}
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "emptybin").mkdir(exist_ok=True)
    return subprocess.run([python or sys.executable, str(script), name], input=stdin, text=True, capture_output=True, env=env,
                          cwd=tmp_path, timeout=60)


def fake(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return path


def test_no_qwk_anywhere_no_hook_blocks_and_each_says_how_to_install(tmp_path, bare_python):
    for name in ("h2", "artifact-check"):  # no hook blocks for its own failure
        r = launch(plugin_copy(tmp_path), name, tmp_path, python=bare_python)
        assert r.returncode == 0 and INSTALL_LINE in r.stderr and r.stdout == "", name


def test_no_qwk_anywhere_an_advisory_hook_passes_and_says_the_same_line(tmp_path, bare_python):
    for name in ("h8", "h13b", "inbox", "venv"):
        r = launch(plugin_copy(tmp_path), name, tmp_path, python=bare_python)
        assert r.returncode == 0 and INSTALL_LINE in r.stderr, name


def test_no_hook_in_hooks_json_blocks_on_its_own_failure():
    blocking = {h["command"].split()[-1] for _, _, h in _entries() if h.get("onFailure") == "block"}
    ns = {"__file__": str(LAUNCH)}
    exec(compile(LAUNCH.read_text(), str(LAUNCH), "exec"), ns)
    assert blocking == set() and "GUARDS" not in ns  # every hook fails open


@pytest.mark.skipif(not POSIX, reason="the fake qwk is a sh script")
def test_a_qwk_on_path_is_used_with_stdin_and_exit_code(tmp_path):
    bindir = tmp_path / "bin"
    fake(bindir / "qwk", 'echo "ran: $*"; cat >&2; exit 3')
    r = launch(plugin_copy(tmp_path), "h2", tmp_path, stdin='{"x": 1}', path=f"{bindir}:/bin")
    assert r.returncode == 3 and r.stdout.strip() == "ran: hook h2" and r.stderr == '{"x": 1}'
    assert INSTALL_LINE not in r.stderr


@pytest.mark.skipif(not POSIX, reason="the fake interpreters are sh scripts")
@pytest.mark.parametrize("layout", ["bin/python", "Scripts/python.exe"])
def test_the_plugin_venv_is_found_in_both_layouts(tmp_path, layout):
    venv = tmp_path / "home" / ".claude" / "plugins" / "data" / "quantwright-qw" / "venv"
    fake(venv / layout, 'echo "VENV:$*"')
    r = launch(plugin_copy(tmp_path), "h8", tmp_path)
    assert r.returncode == 0 and "VENV:-P -m quantwright hook h8" in r.stdout


@pytest.mark.skipif(not POSIX, reason="the fake interpreter is a sh script")
def test_claude_plugin_data_names_the_venv(tmp_path):
    data = tmp_path / "data"
    fake(data / "venv" / "bin" / "python", 'echo "DATA:$*"')
    r = launch(plugin_copy(tmp_path), "h2", tmp_path, extra={"CLAUDE_PLUGIN_DATA": str(data)})
    assert r.returncode == 0 and "DATA:-P -m quantwright hook h2" in r.stdout


def test_python_dash_m_quantwright_is_the_last_resort_when_the_package_imports(tmp_path):
    ev = json.dumps({"hook_event_name": "SessionStart", "source": "resume", "session_id": "s1"})
    r = launch(LAUNCH, "h8", tmp_path, stdin=ev, extra={"CLAUDE_PLUGIN_DATA": str(tmp_path / "d")})
    assert r.returncode == 0 and INSTALL_LINE not in r.stderr, r.stderr


def test_the_launcher_passes_a_real_guard_decision_through(tmp_path):
    ev = json.dumps({"tool_name": "mcp__quantwright__run_backtest", "tool_input": {"netProfit": 1}, "session_id": "qwk-doctor"})
    r = launch(LAUNCH, "h2", tmp_path, stdin=ev)
    assert r.returncode == 0 and json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("root", ["/Users/ann/.claude/plugins/cache/quantwright", r"C:\Users\Ann Lee\plugins\quantwright",
                                  "C:/Users/Ann Lee/plugins/quantwright"])
def test_every_hook_command_splits_the_same_on_three_oses(root):
    """Claude Code puts the plugin folder in for ${CLAUDE_PLUGIN_ROOT}. The path is quoted (Windows folders have
    spaces) and uses forward slashes after the root, so a POSIX shell and PowerShell see the same words."""
    for _, _, h in _entries():
        cmd = h["command"]
        gate = "/hooks/qw_gate.py" in cmd  # the gate, started by uv
        assert "\\" not in cmd and not cmd.startswith(("bash", "sh"))
        uv = cmd.startswith('cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "${CLAUDE_PLUGIN_ROOT}" python -S -E "')  # the gate and h2
        head = 16 if uv else 5  # `cd <folder> ;` is 3 words, `uv run ... python -S -E` 13 and `python3 -I` 2
        text = cmd.replace("${CLAUDE_PLUGIN_ROOT}", root)
        for posix in (True, False):
            split = shlex.shlex(text, posix=posix, punctuation_chars=";")
            split.whitespace_split = True
            words = list(split)
            assert len(words) == head + 2 and words[0] == "cd" and words[2] == ";" and words[3] == ("uv" if uv else "python3"), (cmd, words)
            assert words[head].strip('"').endswith("/hooks/qw_gate.py" if gate else "/hooks/qw_launch.py") and words[head + 1] == cmd.split()[-1]


def test_no_sh_wrapper_ships():
    assert not (ROOT / "hooks" / "qwk").exists()
    for p in (ROOT / "hooks").iterdir():
        if p.is_file():
            assert not p.read_bytes().startswith(b"#!/bin/sh") and p.suffix != ".sh", p  # the gate is Python now


# ---------- 2. errata.json is package data ----------

def test_the_package_data_glob_matches_the_errata_file():
    """No wheel can be built offline here (no setuptools in the kit venv), so: the glob setuptools would use."""
    pkg = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["quantwright"]
    shipped = {p for pat in pkg for p in (ROOT / "quantwright").glob(pat)}
    assert errata.PATH in shipped


def test_a_package_data_list_without_the_file_would_not_ship_it_must_fail():
    pkg = [p for p in tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["quantwright"]
           if p != "errata.json"]
    assert errata.PATH not in {p for pat in pkg for p in (ROOT / "quantwright").glob(pat)}


ONLINE = {"as_of": "2026-12-05", "errata": [{"id": "QW-2026-009", "affected_versions": ["0.1.1"],
                                              "affected_functions": ["card.build"], "fixed_version": "0.1.2",
                                              "summary": "Online fixture"}]}


def _doctor(tmp_path, **kw):
    return doctor.checklist(tmp_path, make_lab(tmp_path / "lab"), {}, None, claude_version=lambda: None, **kw)


def test_doctor_reads_the_served_file_when_online(tmp_path):
    seen = {}

    def fetch():
        seen["called"] = True
        return errata.parse(ONLINE)

    items = _doctor(tmp_path, errata_fetch=fetch)
    assert seen and items[-1] == ("No errata affect your cards", True, "")
    assert not any("offline" in i[0] for i in items)


def test_doctor_offline_uses_the_packaged_copy_and_says_its_date(tmp_path):
    def down():
        raise urllib.error.URLError("no network")

    items = _doctor(tmp_path, errata_fetch=down)
    date = errata.load_doc()[0]
    assert (f"Errata as of {date}, offline", True, "") in items
    assert items[-1] == ("No errata affect your cards", True, "")
    assert not any("Couldn't check" in i[0] for i in items)


def test_doctor_default_fetch_is_the_stubbed_one_so_tests_never_use_the_network(tmp_path):
    items = _doctor(tmp_path)  # conftest makes fetch_online fail
    assert any("offline" in i[0] for i in items)


def test_doctor_says_couldnt_check_only_for_an_unreadable_file(tmp_path):
    def down():
        raise OSError("no network")

    def gone():
        raise OSError("missing")

    items = _doctor(tmp_path, errata_fetch=down, errata_source=gone)
    assert items[-1] == (errata.OFFLINE, True, "")


def test_latest_falls_back_when_the_served_file_has_the_wrong_shape():
    assert errata.latest(lambda: errata.parse({"nope": 1}))[2] is False
    assert errata.latest(lambda: errata.parse(ONLINE))[0] == "2026-12-05"
    assert errata.parse([])[0] is None  # the app's old bare list still reads


def test_h8_reads_the_packaged_copy_and_never_the_network(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a hook reached for the network")

    monkeypatch.setattr(errata, "fetch_online", boom)
    monkeypatch.setattr("urllib.request.urlopen", boom)
    lab = make_lab(tmp_path / "lab")
    code, out, _ = hooks.run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env_for(tmp_path), NOW)
    assert code == 0 and "Couldn't check errata" not in out
