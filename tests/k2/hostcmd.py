# SPDX-License-Identifier: MIT
"""Start a hook command the way it is started on this OS, with fake `qwk`s this OS can start.

On macOS and Linux, Codex runs a hook command through /bin/sh, and so do these tests, unchanged. Native Windows has no
/bin/sh: there the command starts with no shell, as test_km2_fail_open.run_cmd starts Claude Code's. Its words are
split, the folder it goes to first is where it starts, `python3` is the given interpreter (this one unless a test passes
another) and any other program is looked up on the hook's PATH. The shell Codex itself uses on Windows is tested by .github/k8 and by the Codex tests.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

POSIX = os.name == "posix"
ROOT = Path(__file__).resolve().parents[2]
# what every Windows session has: cmd.exe starts a .cmd fake, and Python needs SystemRoot
WIN_ENV = {} if POSIX else {k: os.environ[k] for k in ("SystemRoot", "ComSpec", "PATHEXT") if k in os.environ}
HANG = object()  # fake_qwk's body for a qwk that never answers
REAL_QWK_PY = (f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nfrom quantwright.cli import main\n"
               "sys.exit(main())\n")  # Windows twin of the sh REAL_QWK: this checkout's CLI


def host_env(env: dict) -> dict:
    """`env` as the hook gets it here: on Windows with WIN_ENV, and HOME as USERPROFILE too (Path.home() there)."""
    if POSIX:
        return env
    return {**WIN_ENV, **({"USERPROFILE": env["HOME"]} if "HOME" in env else {}), **env}


def argv(cmd: str, env: dict, python3: str | None = None) -> list[str]:
    if POSIX:
        return ["/bin/sh", "-c", cmd]
    words = shlex.split(cmd)
    if words[0] == "python3":
        return [python3 or sys.executable] + words[1:]
    exe = shutil.which(words[0], path=env.get("PATH"))
    assert exe, f"{cmd!r} needs {words[0]!r}, which this host does not have"
    return [exe] + words[1:]


def goes_to(cmd: str, cwd) -> tuple[str, str]:
    """(the folder the command goes to first, the command it runs there): `cd "<folder>"; ` does the same in every shell."""
    m = re.fullmatch(r'cd "([^"]+)"; (.+)', cmd)
    return m.groups() if m else (str(cwd), cmd)


def run(cmd: str, ev: dict, env: dict, cwd, timeout: float = 60, python3: str | None = None):
    """The hook command with `ev` as JSON on stdin, in `cwd`; the CompletedProcess (text, UTF-8)."""
    if not POSIX:
        cwd, cmd = goes_to(cmd, cwd)
    return subprocess.run(argv(cmd, env, python3), input=json.dumps(ev), capture_output=True, text=True,
                          encoding="utf-8", env=host_env(env), cwd=str(cwd), timeout=timeout)


def fake_qwk(bindir: Path, sh_body: str, py_body) -> Path:
    """`qwk` in `bindir`. On POSIX a sh script running `sh_body`, as before. On Windows `qwk.cmd` (`uv tool install`
    writes qwk.exe; a .cmd is found through PATHEXT and started the same way) running the Python `py_body` with this
    interpreter. With HANG it is one cmd.exe that never ends, the twin of `exec sleep`: a .cmd that started a Python
    would leave that Python holding the hook's pipes after the kill, so the wait for them would outlast the time-out
    under test."""
    bindir.mkdir(parents=True, exist_ok=True)
    if POSIX:
        f = bindir / "qwk"
        f.write_text("#!/bin/sh\n" + sh_body + "\n", encoding="utf-8")
        f.chmod(0o755)
        return f
    f = bindir / "qwk.cmd"
    if py_body is HANG:
        f.write_text("@echo off\r\n:wait\r\ngoto wait\r\n", encoding="utf-8")
    else:
        script = bindir / "qwk-fake.py"  # not qwk.py: no PATHEXT may find it as `qwk`
        script.write_text(py_body, encoding="utf-8")
        f.write_text(f'@"{sys.executable}" "{script}" %*\r\n@exit /b %ERRORLEVEL%\r\n', encoding="utf-8")
    return f


def py_fail(lines: list[str], code: int) -> str:
    """The Python body of a qwk that prints `lines` on stderr and exits `code` (the sh `echo ... >&2; exit N`)."""
    return f"import sys\nsys.stderr.write({''.join(l + chr(10) for l in lines)!r})\nsys.exit({code})\n"
