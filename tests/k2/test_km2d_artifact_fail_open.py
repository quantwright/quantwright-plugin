# SPDX-License-Identifier: MIT
"""The artifact check fails open on its own failure (no qwk, a crash, qwk's handlers can't load, a time-out), on
Claude Code (hooks/hooks.json through hooks/qw_launch.py) and on Codex (the lab's `.codex/hooks.json` through
quantwright/lab/hookrun.py): the edit goes ahead with one line on stderr. Its real finding, a bad card figure in a
saved report, still blocks exactly as before (exit 2, "qwk artifact check: ..." on stderr; on Codex, exit 0 with the
JSON `decision: "block"` and that line as its reason)."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys

import pytest

from quantwright.lab.codex import render_lab_hooks

import hostcmd
from k2_fixtures import ROOT

LAUNCH = ROOT / "hooks" / "qw_launch.py"
POSIX = os.name == "posix"
BAD = '<html><script type="application/json" id="qw-card">{}</script><p>Results verified.</p></html>'
# (sh body, its Windows twin for hostcmd.fake_qwk): on Windows the commands start with no shell (tests/k2/hostcmd.py)
REAL_QWK = (f'PYTHONPATH="{ROOT}" exec "{sys.executable}" -c "import sys; from quantwright.cli import main; sys.exit(main())" "$@"',
            hostcmd.REAL_QWK_PY)
CRASH_QWK = ('echo "Traceback (most recent call last):" >&2; echo "RuntimeError: planted" >&2; exit 2',
             hostcmd.py_fail(["Traceback (most recent call last):", "RuntimeError: planted"], 2))
MISSING_DEP_QWK = ('echo "ModuleNotFoundError: No module named \'numpy\'" >&2; exit 1',
                   hostcmd.py_fail(["ModuleNotFoundError: No module named 'numpy'"], 1))


def claude_entry():
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    [h] = [h for g in doc["hooks"]["PostToolUse"] for h in g["hooks"] if h["command"].endswith(" artifact-check")]
    return h


def codex_entry():
    doc = render_lab_hooks(None)
    [h] = [h for g in doc["hooks"]["PostToolUse"] for h in g["hooks"] if "artifact-check" in h["command"]]
    return h


def host(tmp_path, qwk_body=None):
    """A lab folder holding a report with a bad card figure, and a PATH with `python3` (this Python) and, if given, a
    `qwk` that runs `qwk_body`."""
    lab = tmp_path / "lab"
    lab.mkdir(exist_ok=True)
    (lab / "report.html").write_text(BAD, encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    if POSIX:  # on Windows hostcmd starts `python3` as this interpreter
        (bindir / "python3").symlink_to(sys.executable)
    if qwk_body:
        hostcmd.fake_qwk(bindir, *qwk_body)
    env = {"PATH": f"{bindir}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path / "home"),
           "CLAUDE_PLUGIN_DATA": str(tmp_path / "pd")}
    return lab, env


def claude(tmp_path, qwk_body=None, python=None):
    """The Claude Code hook as hooks.json runs it, from a plugin copy with no package beside the launcher (so step 3,
    `python -m quantwright`, can't stand in for the missing qwk), on a Write of the bad report."""
    lab, env = host(tmp_path, qwk_body)
    plugin = tmp_path / "plugin" / "hooks"
    plugin.mkdir(parents=True)
    (plugin / "qw_launch.py").write_text(LAUNCH.read_text(encoding="utf-8"), encoding="utf-8")
    ev = {"hook_event_name": "PostToolUse", "cwd": str(lab), "tool_name": "Write",
          "tool_input": {"file_path": str(lab / "report.html")}}
    r = subprocess.run([python or sys.executable, str(plugin / "qw_launch.py"), "artifact-check"], input=json.dumps(ev),
                       capture_output=True, text=True, env=hostcmd.host_env(env), cwd=lab, timeout=120)
    return r.returncode, r.stdout, r.stderr


def codex(tmp_path, qwk_body=None):
    """The Codex hook as the rendered `.codex/hooks.json` runs it, on an apply_patch that adds the bad report."""
    lab, env = host(tmp_path, qwk_body)
    ev = {"hook_event_name": "PostToolUse", "cwd": str(lab), "tool_name": "apply_patch",
          "tool_input": {"command": f"*** Begin Patch\n*** Add File: report.html\n+{BAD}\n*** End Patch\n"}}
    r = hostcmd.run(codex_entry()["command"], ev, env, lab, 120)
    return r.returncode, r.stdout, r.stderr


def one_line(code, out, err):
    return code == 0 and out == "" and len(err.strip().splitlines()) == 1


@pytest.fixture(scope="module")
def bare_python(tmp_path_factory):
    """An interpreter with no quantwright (a fresh venv from this Python), as on a machine with no install."""
    import venv
    d = tmp_path_factory.mktemp("bare") / "venv"
    venv.EnvBuilder(with_pip=False, system_site_packages=False, symlinks=POSIX).create(d)
    return str(d / ("bin/python" if POSIX else "Scripts/python.exe"))


# ---------- the config: nothing blocks on the hook's own failure ----------

def test_neither_side_blocks_when_the_artifact_check_itself_fails():
    h = claude_entry()
    assert "onFailure" not in h and h["timeout"] >= 30, h
    h = codex_entry()
    assert "onFailure" not in h and "exit 2" not in h["command"] and h["timeout"] >= 30, h
    assert shlex.split(h["command"])[4].endswith("quantwright/lab/hookrun.py"), h


# ---------- (a) its own failure: the edit goes ahead with one line ----------

def test_claude_code_no_qwk_lets_the_edit_through_with_one_line(tmp_path, bare_python):
    res = claude(tmp_path, python=bare_python)
    assert one_line(*res) and "qwk" in res[2], res


def test_codex_no_qwk_lets_the_edit_through_with_one_line(tmp_path):
    res = codex(tmp_path)
    assert one_line(*res) and "couldn't run (no qwk)" in res[2], res


@pytest.mark.parametrize("side", [claude, codex])
def test_a_qwk_that_crashes_with_exit_2_lets_the_edit_through_with_one_line(tmp_path, side):
    """An old or broken qwk whose crash exits 2 (argparse, a Refused) is not a finding."""
    res = side(tmp_path, CRASH_QWK)
    assert one_line(*res) and "couldn't run (qwk exit 2)" in res[2] and "Traceback" not in res[2], res


@pytest.mark.parametrize("side", [claude, codex])
def test_a_check_that_raises_inside_qwk_lets_the_edit_through_with_one_line(tmp_path, side):
    """The real qwk, but its record of what it already flagged is unreadable: the check raises, so it decides nothing."""
    (tmp_path / "lab" / ".quant").mkdir(parents=True)
    (tmp_path / "lab" / ".quant" / "artifact-hook.json").write_text("{", encoding="utf-8")
    res = side(tmp_path, REAL_QWK)
    assert one_line(*res) and "couldn't run (JSONDecodeError)" in res[2] and "Traceback" not in res[2], res


def test_codex_a_qwk_that_dies_on_a_missing_dependency_lets_the_edit_through(tmp_path):
    res = codex(tmp_path, MISSING_DEP_QWK)
    assert one_line(*res) and "couldn't run (qwk exit 1)" in res[2], res


# ---------- (b) its real finding still blocks ----------

def test_a_bad_card_figure_is_still_denied(tmp_path):
    code, out, err = claude(tmp_path, REAL_QWK)
    assert code == 2 and err.startswith("qwk artifact check: ") and "couldn't run" not in err, (code, out, err)


def test_codex_a_bad_card_figure_is_still_blocked(tmp_path):
    """On Codex the finding is the JSON `decision: "block"` on exit 0 (see the next test), its reason the same line."""
    code, out, err = codex(tmp_path, REAL_QWK)
    assert code == 0 and err.startswith("qwk artifact check: ") and "couldn't run" not in err, (code, out, err)
    assert json.loads(out) == {"decision": "block", "reason": err.strip()}, (code, out, err)


def _codex_post_reads(code: int, out: str, err: str) -> str | None:
    """The reason Codex 0.163 blocks a PostToolUse with, or None (codex-rs hooks/src/events/post_tool_use.rs:188-282,
    engine/output_parser.rs:207-239): on exit 0 the JSON `decision: "block"` with a non-empty `reason`, any field
    outside its schema making the hook failed (schema.rs:143-155, deny_unknown_fields); on exit 2 the stderr; any other
    exit a failed hook."""
    if code == 0:
        doc = json.loads(out) if out.strip() else {}
        ok = set(doc) <= {"decision", "reason", "continue", "stopReason", "systemMessage", "hookSpecificOutput"}
        return doc.get("reason") if ok and doc.get("decision") == "block" else None
    return (err.strip() or None) if code == 2 else None


def test_codex_a_bad_card_figure_still_blocks_when_powershell_starts_the_hook(tmp_path):
    """Codex on Windows starts every hook with PowerShell -Command, which turns a native exit 2 into 1 (about_Pwsh),
    a failed hook to Codex. Here PowerShell's rule is applied to the hook's own exit: the finding must still block."""
    code, out, err = codex(tmp_path, REAL_QWK)
    reason = _codex_post_reads(code if code in (0, 1) else 1, out, err)
    assert reason and reason.startswith("qwk artifact check: "), (code, out, err)
