# SPDX-License-Identifier: MIT
"""The launcher and the SessionStart venv."""
from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from quantwright.lab import plugin_venv

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = ROOT / "hooks" / "qw_launch.py"
POSIX = os.name == "posix"
BUILD, RETRY_AFTER = ".qw-build.json", 3600  # the note in the data folder; an hour


class FakeUV:
    """Stands in for uv: records each call (and its env) and makes only the venv's python, which it then answers for
    (a Python 3.11 or newer: exit 0), so nothing it makes has to run on the host."""

    def __init__(self, uv, fail=None, die_on=None):
        self.uv, self.fail, self.die_on, self.calls, self.made = uv, fail, die_on, [], set()

    def __call__(self, args, **kw):
        if os.path.normcase(args[0]) in self.made:
            return subprocess.CompletedProcess(args, 0, "", "")
        if os.path.normcase(args[0]) != os.path.normcase(self.uv):  # Windows: `which` may give uv.EXE for uv.exe
            return subprocess.run(args, **kw)
        self.calls.append((list(args), kw))
        if self.die_on == args[1:3] or self.die_on == args[1:2]:
            raise KeyboardInterrupt  # the process is killed here: nothing after this line runs
        if self.fail == args[1]:
            return subprocess.CompletedProcess(args, 1, "", "error: no matching distribution\n")
        if args[1] == "venv":
            py = plugin_venv.venv_python(Path(args[-1]))
            py.parent.mkdir(parents=True)
            py.write_text("")
            self.made.add(os.path.normcase(str(py)))
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture
def box(tmp_path):
    bindir, root, data = tmp_path / "bin", tmp_path / "root", tmp_path / "data"
    for d in (bindir, root):
        d.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='x'\n")
    uv = bindir / ("uv.exe" if os.name == "nt" else "uv")  # never run: FakeUV answers for it
    uv.write_text("#!/bin/sh\nexit 1\n")
    uv.chmod(0o755)
    env = {"CLAUDE_PLUGIN_DATA": str(data), "HOME": str(tmp_path / "home"),
           "PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"])}
    return {"env": env, "root": root, "data": data, "uv": FakeUV(str(uv))}


def session(b):
    return plugin_venv.ensure(b["env"], b["root"], b["uv"])


def age(b, seconds):
    f = b["data"] / BUILD
    doc = json.loads(f.read_text())
    doc["at"] -= seconds
    f.write_text(json.dumps(doc))


# ---- an installed copy has no pyproject.toml beside it ----
def test_a_an_installed_copy_takes_its_packages_from_the_metadata(box, monkeypatch):
    (box["root"] / "pyproject.toml").unlink()
    monkeypatch.setattr(importlib.metadata, "requires",
                        lambda name: ["duckdb", "numpy>=1.26", "pytest; extra == 'dev'"])
    assert session(box) == (0, plugin_venv.BUILT, "")
    install = [a for a, _ in box["uv"].calls if a[1:3] == ["pip", "install"]][0]
    assert install[-2:] == ["duckdb", "numpy>=1.26"] and "-r" not in install
    n = len(box["uv"].calls)
    assert session(box) == (0, "", "") and len(box["uv"].calls) == n  # and the second session is quiet


# ---- with no qwk the launcher's venv hook builds the venv itself ----
def _plugin_without_nacl(tmp_path):
    root = tmp_path / "plugin"
    for part in ("hooks", "quantwright"):
        shutil.copytree(ROOT / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "pyproject.toml", root)
    (root / "nacl.py").write_text("raise ModuleNotFoundError(\"No module named 'nacl'\", name='nacl')\n")
    return root


@pytest.mark.skipif(not POSIX, reason="the fake uv is a sh script")
def test_b_the_launcher_builds_the_venv_when_qwk_is_missing(tmp_path):
    bindir, home, data, log = tmp_path / "bin", tmp_path / "home", tmp_path / "data", tmp_path / "uv.log"
    bindir.mkdir()
    home.mkdir()
    (bindir / "uv").write_text('#!/bin/sh\necho "$@ UTF8=$PYTHONUTF8" >> "$UVLOG"\n'
                               'if [ "$1" = venv ]; then for a; do last=$a; done; mkdir -p "$last/bin"; '
                               'printf "#!/bin/sh\\nexit 0\\n" > "$last/bin/python"; chmod +x "$last/bin/python"; fi\n')
    (bindir / "uv").chmod(0o755)
    env = {"PATH": f"{bindir}:/usr/bin:/bin", "HOME": str(home), "USERPROFILE": str(home), "UVLOG": str(log),
           "CLAUDE_PLUGIN_DATA": str(data)}
    root = _plugin_without_nacl(tmp_path)
    r = subprocess.run([sys.executable, str(root / "hooks" / "qw_launch.py"), "venv"], input=b"{}", env=env, capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode()
    assert json.loads(r.stdout)["systemMessage"] == plugin_venv.BUILT
    calls = log.read_text().splitlines()
    assert calls[0].startswith("venv ") and calls[1].startswith("pip install ") and all(c.endswith("UTF8=1") for c in calls)
    assert str(root / "pyproject.toml") in calls[1] and b"uv tool install" not in r.stderr


# ---- UTF-8 mode for the build and for the hook children ----
def test_c_the_build_runs_with_python_utf8_on(box):
    session(box)
    assert len(box["uv"].calls) == 2 and all(kw["env"].get("PYTHONUTF8") == "1" for _, kw in box["uv"].calls)


def test_c_a_hook_child_gets_python_utf8_on(tmp_path):
    sys.path.insert(0, str(ROOT / "tests" / "k2"))
    import hostcmd  # on Windows the fake qwk is a qwk.cmd running a Python script
    bindir = tmp_path / "bin"
    hostcmd.fake_qwk(bindir, 'printf "%s" "$PYTHONUTF8"',
                     "import os, sys\nsys.stdout.write(os.environ.get('PYTHONUTF8', ''))\n")
    env = hostcmd.host_env({"PATH": os.pathsep.join([str(bindir), "/usr/bin", "/bin"]), "HOME": str(tmp_path)})
    r = subprocess.run([sys.executable, str(LAUNCH), "h8"], input=b"{}", env=env, capture_output=True, timeout=60)
    assert r.stdout == b"1"


# ---- a killed build is not retried every session ----
def test_d_after_a_killed_build_the_next_sessions_back_off_with_one_line(box):
    box["uv"].die_on = ["pip", "install"]
    with pytest.raises(KeyboardInterrupt):
        session(box)
    box["uv"].die_on = None
    n = len(box["uv"].calls)
    code, out, err = session(box)
    assert code == 0 and out.startswith("Skipping qwk's Python environment setup") and "\n" not in out
    assert "was cut off" in out and len(box["uv"].calls) == n


# ---- a failed install is not retried every session ----
def test_e_after_a_failed_install_the_next_session_backs_off(box):
    box["uv"].fail = "pip"
    assert session(box)[1].startswith("Couldn't set up qwk's Python environment (uv pip install")
    box["uv"].fail = None
    n = len(box["uv"].calls)
    out = session(box)[1]
    assert out.startswith("Skipping qwk's Python environment setup") and "failed" in out and len(box["uv"].calls) == n
    age(box, RETRY_AFTER + 1)  # an hour later it tries again, and works
    assert session(box)[1] == plugin_venv.UPDATED and len(box["uv"].calls) > n


# ---- a marker left by a dead build is cleared once it is stale ----
def test_f_a_stale_marker_is_cleared_and_the_build_runs(box):
    box["data"].mkdir()
    (box["data"] / BUILD).write_text(json.dumps({"state": "building", "at": time.time() - 2 * RETRY_AFTER}))
    assert session(box) == (0, plugin_venv.BUILT, "")
    assert not (box["data"] / BUILD).exists()


# ---- the README says what a plugin-only install does, and keeps the gated install line ----
def test_j_the_readme_describes_the_plugin_only_path():
    t = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "the plugin builds its own Python environment" in t
    assert "With the plugin alone, the skills that run `qwk` have nothing to run" not in t
    assert "Your own terminal does not: there, type\n```\nuv tool install quantwright\n```" in t
