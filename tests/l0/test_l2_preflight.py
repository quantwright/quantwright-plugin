# SPDX-License-Identifier: MIT
"""release/l2_preflight.py (hook-level steps a, b, c) and its disableAllHooks twin, with a fake `uv` and `python3` so it runs
offline. The run with the real uv and PyPI is done by hand."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("l2_preflight", ROOT / "release" / "l2_preflight.py")
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

PY = sys.executable
UV = """#!/bin/sh
{leak}
case "$1" in
  venv) shift; for last; do :; done; mkdir -p "$last/bin"; printf '#!/bin/sh\\nexec "{py}" "$@"\\n' > "$last/bin/python"; chmod +x "$last/bin/python"; exit 0 ;;
  pip) exit 0 ;;
  run) shift; while [ "$1" != python ]; do shift; done; shift; exec "{py}" "$@" ;;
esac
exit 1
"""


def fakebin(tmp_path, leak=""):
    b = tmp_path / "bin"
    b.mkdir()
    (b / "uv").write_text(UV.format(py=PY, leak=leak))
    (b / "python3").write_text(f'#!/bin/sh\nexec "{PY}" "$@"\n')
    for f in b.iterdir():
        f.chmod(0o755)
    return f"{b}:/usr/bin:/bin"


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_preflight_passes_on_this_tree(tmp_path):
    assert pf.preflight(ROOT, PY, fakebin(tmp_path), {}) == []


def test_twin_disable_all_hooks_fails_every_step(tmp_path):
    failures = pf.preflight(ROOT, PY, fakebin(tmp_path), {"disableAllHooks": True})
    assert {f[0] for f in failures} == {"a", "b", "c"}


def test_twin_flag_exits_zero_only_because_the_preflight_failed(tmp_path):
    r = subprocess.run([PY, str(ROOT / "release" / "l2_preflight.py"), "--twin", "--path", fakebin(tmp_path)],
                       env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True, text=True)
    assert r.returncode == 0 and "as it must" in r.stdout, r.stdout + r.stderr


@pytest.mark.skipif(os.name != "posix", reason="the fake uv is a sh script")
def test_step_a_catches_a_write_outside_the_data_folder(tmp_path):
    failures = pf.preflight(ROOT, PY, fakebin(tmp_path, leak='mkdir -p "$HOME/.cache" && : > "$HOME/.cache/uv-leak"'), {})
    assert [f for f in failures if "wrote outside" in f]


def test_step_a_catches_the_missing_install_line(tmp_path):
    # no uv on PATH: the venv hook says so and builds nothing, which the pre-flight must call a failure
    b = tmp_path / "bin"
    b.mkdir()
    (b / "python3").write_text(f'#!/bin/sh\nexec "{PY}" "$@"\n')
    (b / "python3").chmod(0o755)
    failures = pf.preflight(ROOT, PY, f"{b}:/usr/bin:/bin", {})
    assert any(f.startswith("a: no venv") for f in failures)


def test_hook_command_reads_the_exact_hooks_json_commands():
    assert pf.hook_command(ROOT, "SessionStart", "venv").endswith('qw_launch.py" venv')
    assert pf.hook_command(ROOT, "PreToolUse", "h2").startswith('cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project')
    with pytest.raises(LookupError):
        pf.hook_command(ROOT, "SessionStart", "nope")


def test_hook_command_on_an_emptied_hooks_json_is_a_lookup_error(tmp_path):
    """A plugin whose hooks.json has no hooks (the hooks-disabled plant) fails the pre-flight cleanly, not with a KeyError."""
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "hooks.json").write_text('{"hooks": {}}')
    with pytest.raises(LookupError, match="no SessionStart hook ending in"):
        pf.hook_command(tmp_path, "SessionStart", "venv")
