# SPDX-License-Identifier: MIT
"""The SessionStart venv: qwk's Python environment in `${CLAUDE_PLUGIN_DATA}`.

Built with `uv` in `${CLAUDE_PLUGIN_DATA}/venv`, so a plugin upgrade doesn't rebuild it and no folder of the
user's is written: uv runs from the data folder and keeps its cache under it. uv never downloads a Python
(`--no-python-downloads`): it uses a Python 3.11 or newer already on the computer, and says so if there is none.
A marker in the venv holds the hash of the shipped `pyproject.toml`:

- same hash and a working interpreter: nothing is done or said (every session after the first);
- a changed hash (an upgrade that changed the dependencies): the install re-runs into the kept venv;
- a missing or broken interpreter: the venv is built again.

It fails open: no `${CLAUDE_PLUGIN_DATA}` (another client) does nothing, no `uv` prints one line, and a failed
step prints one line and leaves no ready marker. A killed or failed build is not retried every session: a
`.qw-build.json` note in the data folder makes the sessions within the next hour say so in one line; the first one
after it tries again. `hooks/qw_launch.py` uses the venv when it
works and falls back to `python -m quantwright` otherwise.
"""
from __future__ import annotations

import os
import importlib.metadata
import shutil
import subprocess
import time
from pathlib import Path

from .common import locked, read_json, sha256_hex, write_json
from .hookrun import find, own_env

KIT_ROOT = Path(__file__).resolve().parents[2]
MARKER = ".qw-ready.json"
BUILD = ".qw-build.json"  # in the data folder, beside the venv: {"state": "building" | "failed", "at": epoch seconds}
RETRY_AFTER = 3600  # seconds a killed or failed build waits before the next session tries again

BUILT = "Set up qwk's Python environment in the plugin's data folder. Later sessions reuse it."
UPDATED = "Updated the packages in qwk's Python environment for this kit version."
NO_UV = ("qwk's Python environment isn't set up: it is built with uv, which wasn't found. QuantWright's MCP guards "
         "start with uv too, so until it is installed they don't run (\"command not found\") and MCP calls go unchecked. Install uv "
         "(macOS or Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`; Windows PowerShell: "
         "`powershell -ExecutionPolicy ByPass -c \"irm https://astral.sh/uv/install.ps1 | iex\"`), then start a new session.")
NO_PYTHON = ("qwk's Python environment needs Python 3.11 or newer on this computer: run `uv python install 3.12` (or "
             "install Python 3 from python.org/downloads), then start a new session.")
FAILED = ("Couldn't set up qwk's Python environment ({step}: {why}). Nothing else changed; it is tried again next "
          "session.")
BACKOFF = ("Skipping qwk's Python environment setup this session: the last attempt {how}. It is tried again in "
           "about {mins} minutes.")


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _runs(py: Path, run) -> bool:
    if not py.exists():
        return False
    try:
        r = run([str(py), "-I", "-c", "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def _ready(venv: Path, want: str, run) -> bool:
    return (read_json(venv / MARKER, {}) or {}).get("pyproject_sha256") == want and _runs(venv_python(venv), run)


def find_uv(env: dict) -> str | None:
    found = find("uv", env.get("PATH"))
    if found:
        return found
    home = Path(env.get("HOME") or Path.home())
    for p in (home / ".local" / "bin" / "uv", home / ".cargo" / "bin" / "uv"):
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def _why(r) -> str:
    lines = [l for l in (r.stderr or r.stdout or "").strip().splitlines() if l.strip()]
    return (lines[-1].strip() if lines else f"exit {r.returncode}")[:200]


def _requirements(root: Path) -> tuple[str, list[str]]:
    """(hash, the `uv pip install` arguments naming the runtime packages). From the plugin's `pyproject.toml` when it
    is there; an installed `quantwright` has none beside it, so then from its package metadata (extras left out)."""
    toml = root / "pyproject.toml"
    if toml.is_file():
        return sha256_hex(toml.read_bytes()), ["-r", str(toml)]
    reqs = sorted(r for r in importlib.metadata.requires("quantwright") or [] if "extra ==" not in r)
    return sha256_hex("\n".join(reqs).encode()), reqs


def _mark(data: Path, state: str | None) -> None:
    if state:
        write_json(data / BUILD, {"state": state, "at": time.time()})
    else:
        (data / BUILD).unlink(missing_ok=True)


def _failed(data: Path, step: str, why: str) -> tuple[int, str, str]:
    _mark(data, "failed")
    return 0, FAILED.format(step=step, why=why), ""


def ensure(env: dict, root: Path = KIT_ROOT, run=subprocess.run) -> tuple[int, str, str]:
    """(exit code, stdout, stderr) for the SessionStart hook. Always exit 0."""
    data = env.get("CLAUDE_PLUGIN_DATA")
    if not data:
        return 0, "", ""
    data = Path(data)
    venv = data / "venv"
    try:
        want, packages = _requirements(root)
    except importlib.metadata.PackageNotFoundError:
        return 0, FAILED.format(step="package list", why="quantwright is not installed"), ""
    if _ready(venv, want, run):
        return 0, "", ""
    uv = find_uv(env)
    if not uv:
        return 0, NO_UV, ""
    data.mkdir(parents=True, exist_ok=True)
    uv_env = {**own_env(env), "UV_CACHE_DIR": str(data / "cache" / "uv"), "VIRTUAL_ENV": "", "PYTHONUTF8": "1"}
    with locked(venv):  # venv.lock in the data folder: two sessions starting at once build it once
        if _ready(venv, want, run):
            return 0, "", ""
        # The lock is ours, so a marker still here belongs to a process that died: a killed build or a failed install.
        # Inside the window it is not retried (one line); after it the marker is stale and the build runs again.
        last = read_json(data / BUILD, {}) or {}
        left = RETRY_AFTER - (time.time() - last.get("at", 0))
        if last.get("state") and left > 0:
            how = "failed" if last["state"] == "failed" else "was cut off"
            return 0, BACKOFF.format(how=how, mins=int(left // 60) + 1), ""
        _mark(data, "building")
        py, built = venv_python(venv), False
        if not _runs(py, run):
            if venv.exists():
                shutil.rmtree(venv)
            try:
                r = run([uv, "venv", "--no-python-downloads", "--python", ">=3.11", str(venv)], cwd=str(data),
                        env=uv_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
            except (OSError, subprocess.SubprocessError) as e:
                return _failed(data, "uv venv", type(e).__name__)
            if r.returncode != 0:
                _mark(data, None)  # no Python is fixed by installing one, not by waiting
                return 0, NO_PYTHON, ""
            built = True
        try:
            r = run([uv, "pip", "install", "--python", str(py), *packages], cwd=str(data),
                    env=uv_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        except (OSError, subprocess.SubprocessError) as e:
            return _failed(data, "uv pip install", type(e).__name__)
        if r.returncode != 0:
            return _failed(data, "uv pip install", _why(r))
        write_json(venv / MARKER, {"pyproject_sha256": want})
        _mark(data, None)
    return 0, BUILT if built else UPDATED, ""
