# SPDX-License-Identifier: MIT
"""Hooks through `qwk hook`, the H13b figures check, the hooks README table and the Codex trust step. Each guard has a planted twin that must fail."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

import pytest

from quantwright import doctor, hookgate
from quantwright.lab import graph, hooks

import hostcmd
from k2_fixtures import PINE, QW, TV, ROOT, env_for, make_lab, vendor_file

NOW = dt.datetime(2026, 12, 2, 9, 0, tzinfo=dt.timezone.utc)
HOOKS_JSON = ROOT / "hooks" / "hooks.json"
README = ROOT / "hooks" / "README.md"
CODEX_DOC = ROOT / "docs" / "codex-onboarding.md"


def _commands(doc):
    for event, groups in doc["hooks"].items():
        for g in groups:
            for h in g["hooks"]:
                yield event, g.get("matcher"), h["command"]


# ---------- no hook needs a shell ----------

def shell_hooks(doc) -> list[str]:
    """Hook commands that are not the Python launcher: a bare sh or bash script, or a path to a wrapper."""
    return [c for _, _, c in _commands(doc) if not re.fullmatch(r'cd "\$\{CLAUDE_PLUGIN_ROOT\}"; ((python3 -I|uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "\$\{CLAUDE_PLUGIN_ROOT\}" python -S -E) "\$\{CLAUDE_PLUGIN_ROOT\}/hooks/qw_launch\.py"|uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "\$\{CLAUDE_PLUGIN_ROOT\}" python -S -E "\$\{CLAUDE_PLUGIN_ROOT\}/hooks/qw_gate\.py") [a-z0-9+-]+', c)]


def test_every_hook_is_a_qwk_hook_and_no_sh_wrapper_ships():
    assert shell_hooks(json.loads(HOOKS_JSON.read_text())) == []
    assert not (ROOT / "hooks" / "qw-hook").exists() and not (ROOT / "hooks" / "qwk").exists()


def test_K_M2b_the_gate_before_an_mcp_call_fails_open_when_it_cannot_start():
    """A hook that can't start (no uv) or times out is a non-blocking error unless onFailure is "block". The gate never blocks for its own failure, so QuantWright is never stricter than
    plain Claude Code."""
    doc = json.loads(HOOKS_JSON.read_text())
    [entry] = [h for g in doc["hooks"]["PreToolUse"] if g["matcher"] == "^mcp__" for h in g["hooks"]]
    assert "qw_gate.py" in entry["command"] and entry.get("onFailure") == "continue"


def test_a_bare_sh_hook_is_found_must_fail():
    """Must-fail: the old `sh ".../qw-hook"` form is flagged."""
    doc = json.loads(HOOKS_JSON.read_text())
    doc["hooks"]["Stop"][0]["hooks"][0]["command"] = 'sh "${CLAUDE_PLUGIN_ROOT}/hooks/qw-hook" h13b'
    assert shell_hooks(doc)


# ---------- every hook starts where there is Python but no sh ----------

UV = shutil.which("uv")
needs_uv = pytest.mark.skipif(UV is None and not os.environ.get("QW_HOOK_JOBS"), reason="the gate starts through uv")


def bare_python(tmp_path):
    """A Python with no packages of its own (a new venv). The test's own interpreter may have the wheel installed, with
    a `qwk` beside it (the windows-hooks CI legs install it there): `uv run` puts the folder of the Python it picked first
    on the hook's PATH, and the launcher's `python -m quantwright` would import it."""
    venv = tmp_path / "bare-venv"
    if not venv.exists():
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True,
                       timeout=120)
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def no_sh_host(tmp_path, store_stub=False):
    """A PATH with `uv`, `python3` and a `qwk` (a Python script, as pip writes it, running this checkout and logging each
    launch), and no `sh`: a Windows computer without Git Bash. The first `python3` is a venv with no packages (so the
    only `qwk` is ours); this interpreter's comes after it, for `uv venv`, which skips a venv's Python.
    With `store_stub`, the first `python3` and `python` on PATH are the Microsoft Store's stub, which only prints where
    to install Python. Returns (env, launch log)."""
    bindir = tmp_path / "pyonly"
    bindir.mkdir()
    (bindir / "python3").symlink_to(sys.executable)
    (bindir / "uv").symlink_to(UV)
    log = tmp_path / "qwk-launches.log"
    log.write_text("")
    qwk = bindir / "qwk"
    qwk.write_text(f"#!{sys.executable}\nimport sys\nwith open({str(log)!r}, 'a') as f:\n    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
                   f"sys.path.insert(0, {str(ROOT)!r})\nfrom quantwright.cli import main\nsys.exit(main(sys.argv[1:]))\n")
    qwk.chmod(0o755)
    path = os.pathsep.join([str(bare_python(tmp_path).parent), str(bindir)])
    if store_stub:
        stub = tmp_path / "WindowsApps"
        stub.mkdir()
        for name in ("python3", "python"):
            (stub / name).write_text(f"#!{sys.executable}\nimport sys\nprint('Python was not found; run without "
                                     "arguments to install from the Microsoft Store.', file=sys.stderr)\nsys.exit(9009)\n")
            (stub / name).chmod(0o755)
        path = os.pathsep.join([str(stub), path])
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {**env_for(tmp_path), "PATH": path, "HOME": str(tmp_path / "home"),
           "USERPROFILE": str(tmp_path / "home"), "CLAUDE_PLUGIN_ROOT": str(ROOT), "QW_TESTS": "1",
           "UV_OFFLINE": "1"}  # no test reaches PyPI: the venv hook's install fails open offline
    assert shutil.which("sh", path=env["PATH"]) is None
    return env, log


def run_hook(cmd, ev, env, cwd):
    """The command in the folder it goes to first, with no `sh`: the program is looked up on the hook's PATH."""
    cwd, cmd = hostcmd.goes_to(cmd.replace("${CLAUDE_PLUGIN_ROOT}", str(ROOT)), cwd)
    words = shlex.split(cmd)
    exe = shutil.which(words[0], path=env["PATH"])
    assert exe, f"{cmd!r} needs {words[0]!r}, which this host does not have"
    r = subprocess.run([exe] + words[1:], input=json.dumps(ev), text=True, capture_output=True, env=env, cwd=cwd,
                       timeout=120)
    return r.returncode, r.stdout, r.stderr


def _decision(out):
    d = json.loads(out) if out.strip() else {}
    return (d.get("hookSpecificOutput") or {}).get("permissionDecision") or d.get("decision")


@needs_uv
@pytest.mark.skipif(os.name != "posix", reason="the fake qwk is a script with a #! line")
def test_P10_every_hook_command_returns_its_fixture_decision_with_python_and_no_sh(tmp_path):
    env, log = no_sh_host(tmp_path)
    lab = make_lab(tmp_path / "lab", tv_plan="Essential")
    graph.append(lab, "run", {"tool": "run_backtest", "result": {"run_id": "run_7", "card": {"sharpe": 1.24}}})
    (lab / "research" / "ideas").mkdir(parents=True)
    (lab / "research" / "ideas" / "orb.pine").write_text(PINE)
    (lab / "report.html").write_text("<p>no card</p>")
    data = tmp_path / "plugin-data"

    def ev(event, tool=None, ti=None, session="s1", **kw):
        return {"hook_event_name": event, "session_id": session, "cwd": str(lab),
                **({"tool_name": tool, "tool_input": ti or {}} if tool else {}), **kw}

    def budget():
        return sorted(p.read_text() for p in (data / "tv-budget").glob("*.json"))

    raw = vendor_file(env)

    def h3_flag(session):
        return hooks._flag_path(env, {"session_id": session}).exists()

    def tv_seen(e):  # h3-pre acts only after a TradingView call in the session; h3-post (tested below) sets the flag
        hooks.run("h3-post", json.dumps(ev("PostToolUse", TV, session="s3")), env)
        return e

    fixtures = {  # hook name -> (event, check of (exit code, stdout))
        "venv": (ev("SessionStart", source="startup"),
                 lambda c, o: c == 0 and o.startswith("Couldn't set up qwk's Python environment (uv pip install")),
        "h8": (ev("SessionStart", source="startup"), lambda c, o: c == 0 and o.strip() != ""),
        "h3-fork": (ev("SessionStart", source="fork", session="s-fork"), lambda c, o: c == 0 and o == "" and h3_flag("s-fork")),
        "h2": (tv_seen(ev("PreToolUse", QW + "run_backtest", {"netProfit": 1}, session="s3")), lambda c, o: _decision(o) == "deny"),
        "h1-pre+h12": (ev("PreToolUse", TV, {"source": PINE}), lambda c, o: c == 0 and _decision(o) == "ask"),
        "h3-pre": (tv_seen(ev("PreToolUse", "Write", {"file_path": str(lab / "research" / "n.md"), "content": "2024-01-02,470.1,1200\n2024-01-03,468.4,1100\n2024-01-04,467.9,1300\n"}, session="s3")),
                   lambda c, o: c == 0 and _decision(o) == "deny"),
        "inbox": (ev("PreToolUse", "Read", {"file_path": str(raw)}),
                  lambda c, o: c == 0 and _decision(o) == "deny"),
        "inbox+learn-reveal+run-note+search-cap": (ev("PreToolUse", "Bash", {"command": f"head {raw}"}),
                                                   lambda c, o: c == 0 and _decision(o) == "deny"),
        "h1-post+h3-post+h9": (ev("PostToolUse", TV, {"source": PINE}, session="s-post", tool_response={}),
                               lambda c, o: c == 0 and _decision(o) is None and h3_flag("s-post")),
        "h6": (ev("PostToolUse", QW + "describe_data", tool_response={}), lambda c, o: c == 0 and _decision(o) is None),
        "h10": (ev("PostToolUse", "Write", {"file_path": str(lab / "research" / "ideas" / "orb.pine")}),
                lambda c, o: c == 0 and any(e.get("note") == "edited, not run" for e in graph.read(lab))),
        "artifact-check": (ev("PostToolUse", "Write", {"file_path": str(lab / "report.html")}),
                           lambda c, o: c == 0 and o == ""),
        "h13": (ev("PostToolUse", "ExitPlanMode", tool_response={"plan": "Test the opening range."}),
                lambda c, o: c == 0 and "additionalContext" in o),
        "h1-post": (ev("PostToolUseFailure", TV, {"source": PINE}), None),  # checked below: the count moves
        "h13b+run-turn": (ev("Stop", last_assistant_message="Sharpe 1.42 [observed: run_7]"),
                             lambda c, o: c == 0 and _decision(o) == "block"),
    }
    names = [cmd.split()[-1] for _, _, cmd in _commands(json.loads(HOOKS_JSON.read_text()))]
    assert sorted(names) == sorted(fixtures)
    for event, matcher, cmd in _commands(json.loads(HOOKS_JSON.read_text())):
        name = cmd.split()[-1]
        e, check = fixtures[name]
        target = e.get("tool_name", e.get("source", ""))
        assert e["hook_event_name"] == event and (matcher is None or re.search(matcher, target)), name
        before = budget() if name == "h1-post" else None
        code, out, err = run_hook(cmd, e, env, lab)
        if name == "h1-post":
            assert code == 0 and out == "" and budget() != before, (name, err)
        else:
            assert check(code, out), (name, code, out, err)
    # every other command reached qwk; the hooks before an MCP call, and what sets their marks, run in the launcher from the
    # plugin's source
    in_process = {"h2", "h1-pre+h12", "h3-fork", "h1-post"}
    assert log.read_text().count("hook ") == len([n for n in names if n not in in_process])


@needs_uv
@pytest.mark.skipif(os.name != "posix", reason="the fake qwk is a script with a #! line")
def test_P10_a_call_to_another_mcp_server_returns_nothing_and_starts_no_handler(tmp_path):
    """With the Python gate: still one command per event for any MCP tool, and for a server that is not
    TradingView (and no pine tool, and no lab naming it) the gate answers nothing and launches no `qwk`."""
    env, log = no_sh_host(tmp_path)
    lab = make_lab(tmp_path / "lab", tv_server="charts-pro")
    doc = json.loads(HOOKS_JSON.read_text())
    for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        for tool in ("mcp__github__list_issues", "mcp__plugin_x_notion__search", "mcp__tvdb__lookup"):
            cmds = [h["command"] for g in doc["hooks"][event] if re.search(g["matcher"], tool) for h in g["hooks"]]
            assert len(cmds) == 1, (event, tool, cmds)
            e = {"hook_event_name": event, "session_id": "s1", "cwd": str(lab), "tool_name": tool, "tool_input": {}}
            assert run_hook(cmds[0], e, env, lab) == (0, "", ""), (event, tool)
    assert log.read_text() == ""


def h2_command():
    doc = json.loads(HOOKS_JSON.read_text())
    [cmd] = [cmd for e, _, cmd in _commands(doc) if e == "PreToolUse" and cmd.split()[-1] == "h2"]
    return cmd


def test_P10_h2_starts_through_uv_like_the_gate():
    """Started with `uv run`, h2 finds a real Python past the Store's stub on Windows without Git
    Bash, so it runs there. It fails open (no onFailure), so a stub could no longer block a call anyway."""
    assert h2_command().startswith('cd "${CLAUDE_PLUGIN_ROOT}"; uv run -q --no-project --no-config --no-python-downloads -p 3 --directory "${CLAUDE_PLUGIN_ROOT}" python -S -E ')


def gate_commands(event=None):
    doc = json.loads(HOOKS_JSON.read_text())
    return {cmd.split()[-1]: cmd for e, _, cmd in _commands(doc) if "qw_gate.py" in cmd and event in (None, e)}


def over_the_cap(lab, env):
    """A lab on the Essential plan whose TradingView calls today already reach the plan's daily limit."""
    now = dt.datetime.now(dt.timezone.utc)
    path = hooks._budget_path(env, now)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"count": hooks.TV_CAPS["essential"], "recent": []}))
    return lab


@needs_uv
@pytest.mark.skipif(os.name != "posix", reason="the fake qwk is a script with a #! line")
def test_P10_the_gate_finds_a_real_python_past_the_store_stub(tmp_path):
    """Windows' first `python3` on PATH is often the Store's stub. The gate's and h2's commands do not ask PATH for
    `python3`: with the stub first, a TradingView call over the cap still gets the handler's answer, a QuantWright call
    passes with nothing said, and one carrying TradingView output is still denied by h2."""
    env, log = no_sh_host(tmp_path, store_stub=True)
    lab = over_the_cap(make_lab(tmp_path / "lab", tv_plan="Essential"), env)
    pre = gate_commands("PreToolUse")["h1-pre+h12"]
    tv = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(lab), "tool_name": TV,
          "tool_input": {"source": PINE}}
    code, out, err = run_hook(pre, tv, env, lab)
    assert code == 0 and _decision(out) == "ask" and "probably used up" in out, (code, out, err)
    qw = dict(tv, tool_name=QW + "describe_data", tool_input={})
    assert run_hook(pre, qw, env, lab) == (0, "", "")
    h2 = h2_command()
    assert run_hook(h2, qw, env, lab) == (0, "", "")  # a QuantWright call passes h2 too, past the stub
    bad = dict(qw, tool_name=QW + "run_backtest", tool_input={"netProfit": 1})
    hooks.run("h3-post", json.dumps(dict(tv, hook_event_name="PostToolUse")), env)
    code, out, err = run_hook(h2, bad, env, lab)
    assert code == 0 and _decision(out) == "deny", (code, out, err)
    assert log.read_text() == ""  # they ran in the launcher from the plugin's source, no qwk started


WINDOWS_LEG = os.environ.get("QW_HOOK_JOBS", "")
WINDOWS_LINE = ("Windows: the other hooks need a working python3 (python.org or the Store's Python app); Git Bash alone "
                "does not provide one.")


def test_P10_the_windows_line_is_the_same_in_both_readmes_and_doctor():
    """One sentence for Windows, word for word, so the kit never says two things."""
    assert hookgate.WINDOWS_PY3 == WINDOWS_LINE
    for doc in (ROOT / "README.md", README):
        assert WINDOWS_LINE in doc.read_text(encoding="utf-8"), doc
        assert "with or without Git Bash" not in doc.read_text(encoding="utf-8")


@pytest.mark.skipif(WINDOWS_LEG not in ("windows-no-git-bash", "windows-git-bash"),
                    reason="runs in the windows-hooks CI job, once per leg")
def test_P10_windows_shell_runs_the_uv_started_hooks(tmp_path):
    """.github/workflows/windows-hooks.yml: each uv-started command as Claude Code's shell on that leg runs it (PowerShell
    without Git Bash, Git's bash with it), the hook's JSON piped in. A TradingView call over the cap gets the handler's
    answer; a QuantWright call passes the gate and h2 with nothing said."""
    if WINDOWS_LEG == "windows-no-git-bash":
        shell = shutil.which("pwsh") or shutil.which("powershell")
        assert shell and shutil.which("sh") is None  # System32's bash.exe, if any, is WSL's, not Git's
    else:
        shell = next((os.path.join(d, "bash.exe") for d in os.environ["PATH"].split(os.pathsep)
                      if "git" in d.lower() and os.path.isfile(os.path.join(d, "bash.exe"))), None)
        assert shell, "Git Bash is not on PATH"  # not System32's bash.exe, which is WSL's
    env = {**os.environ, **env_for(tmp_path), "CLAUDE_PLUGIN_ROOT": ROOT.as_posix()}
    lab = over_the_cap(make_lab(tmp_path / "lab", tv_plan="Essential"), env)
    root = ROOT.as_posix()

    def run(cmd, ev):
        cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", root)
        if WINDOWS_LEG == "windows-no-git-bash":
            argv = [shell, "-NoProfile", "-NonInteractive", "-Command", cmd]
        else:
            argv = [shell, "-c", cmd]
        r = subprocess.run(argv, input=json.dumps(ev), capture_output=True, text=True, env=env, cwd=lab, timeout=300)
        return r.returncode, r.stdout, r.stderr

    tv = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(lab), "tool_name": TV,
          "tool_input": {"source": PINE}}
    code, out, err = run(gate_commands("PreToolUse")["h1-pre+h12"], tv)
    assert code == 0 and _decision(out) == "ask" and "probably used up" in out, (code, out, err)
    qw = dict(tv, tool_name=QW + "describe_data", tool_input={})
    for name, cmd in {**gate_commands(), "h2": h2_command()}.items():
        e = dict(qw, hook_event_name="PreToolUse" if name in ("h1-pre+h12", "h2") else "PostToolUse")
        assert run(cmd, e)[:2] == (0, ""), name


def _doctor_items(tmp_path, path, **extra):
    env = {"PATH": path, "HOME": str(tmp_path), "UV_PYTHON_INSTALL_DIR": str(tmp_path / "no-pythons"),
           "UV_CACHE_DIR": str(tmp_path / "uv-cache"), "UV_OFFLINE": "1", **extra}
    return doctor.checklist(tmp_path, make_lab(tmp_path / "lab"), env, None, claude_version=lambda: None)


def _doctor_gate_item(tmp_path, path, **extra):
    items = _doctor_items(tmp_path, path, **extra)
    [item] = [i for i in items if i[0].startswith("MCP guards")]
    return item, doctor.render(items)


def test_P10_doctor_says_plainly_when_the_gate_cannot_start_for_want_of_uv(tmp_path):
    (tmp_path / "empty").mkdir()
    (label, ok, nxt), (code, text) = _doctor_gate_item(tmp_path, str(tmp_path / "empty"))
    assert not ok and "`uv` is not on PATH" in label and "MCP calls go ahead unchecked" in label
    assert code == 1 and "Next step: Install uv (one command" in text


@needs_uv
def test_P10_doctor_says_plainly_when_uv_finds_no_python(tmp_path):
    only_uv = tmp_path / "only-uv"
    only_uv.mkdir()
    (only_uv / ("uv.exe" if os.name == "nt" else "uv")).symlink_to(UV)
    # only uv's own Pythons, of which there are none: on Windows uv also finds the Pythons in the registry, which PATH
    # can't hide, so this is how "uv finds no Python" is set up on every host
    (label, ok, nxt), (code, text) = _doctor_gate_item(tmp_path, str(only_uv), UV_PYTHON_PREFERENCE="only-managed")
    assert not ok and "can't start" in label and "MCP calls go ahead unchecked" in label
    assert nxt.startswith("Run `uv python install 3.12` (or install Python 3)")


@needs_uv
def test_P10_doctor_passes_the_gate_when_uv_finds_a_python(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / ("uv.exe" if os.name == "nt" else "uv")).symlink_to(UV)
    path = str(bindir)
    if os.name == "nt":  # this Python's own folder: a python.exe linked elsewhere doesn't find its DLL
        path = os.pathsep.join([path, os.path.dirname(sys.executable)])
    else:
        (bindir / "python3").symlink_to(sys.executable)
    (label, ok, nxt), _ = _doctor_gate_item(tmp_path, path)
    assert ok and label == hookgate.OK


@pytest.mark.skipif(os.name != "posix", reason="the stub is a script with a #! line")
def test_P10_doctor_says_when_python3_does_not_run_for_the_other_hooks(tmp_path):
    stub = tmp_path / "WindowsApps"
    stub.mkdir()
    (stub / "python3").write_text(f"#!{sys.executable}\nimport sys\nsys.exit(9009)\n")
    (stub / "python3").chmod(0o755)
    for path, ok in ((str(tmp_path / "nothing"), False), (str(stub), False)):
        [item] = [i for i in _doctor_items(tmp_path, path) if i[0].startswith("Other hooks")]
        assert item[1] is ok and "do nothing" in item[0] and item[2].endswith(WINDOWS_LINE)
    real = tmp_path / "real"
    real.mkdir()
    (real / "python3").symlink_to(sys.executable)
    [item] = [i for i in _doctor_items(tmp_path, str(real)) if i[0].startswith("Other hooks")]
    assert item == (hookgate.PY3_OK, True, "")


@pytest.mark.skipif(shutil.which("git") is None, reason="makes a git repository, and one Windows leg has no Git")
def test_P10_a_kit_release_is_refused_until_the_windows_hooks_job_has_run(tmp_path):
    """The release rows: with every other gate's evidence present, check_gates still refuses until
    release/evidence/windows-hooks.md records the windows-hooks job's run on both legs, and until
    hooks-reference-reread.md records the onFailure versions re-read from the hooks reference."""
    sys.path.insert(0, str(ROOT / "tests" / "krel"))
    from gate_kit import good, make_kit, write_all_good
    from release.check_gates import GATES, missing_gates
    kit = make_kit(tmp_path / "kit")
    ev = write_all_good(kit, tmp_path / "evidence")
    p10 = ("windows_hooks", "hooks_reference_reread")
    for g in p10:
        (ev / GATES[g]).unlink()
    assert sorted(missing_gates(ev, kit)) == sorted(p10)
    (ev / "windows-hooks.md").write_text("windows-hooks run <url>: both legs green")  # a sentence isn't a record
    assert "windows_hooks" in missing_gates(ev, kit)
    (ev / "windows-hooks.md").write_text(good(kit, "windows_hooks"))
    assert missing_gates(ev, kit) == ["hooks_reference_reread"]
    (ev / "hooks-reference-reread.md").write_text(good(kit, "hooks_reference_reread"))
    assert missing_gates(ev, kit) == []


def bare_plugin(tmp_path, launcher=True):
    """The gate (and the launcher) alone in a plugin folder: no quantwright package beside them, no qwk on PATH."""
    hooks_dir = tmp_path / "plugin" / "hooks"
    hooks_dir.mkdir(parents=True)
    for name in ("qw_gate.py",) + (("qw_launch.py",) if launcher else ()):
        (hooks_dir / name).write_text((ROOT / "hooks" / name).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "emptybin").mkdir(exist_ok=True)
    return hooks_dir / "qw_gate.py"


def bare_gate(gate, tmp_path, tool, event="PreToolUse", hook="h1-pre+h12"):
    ev = {"hook_event_name": event, "session_id": "s1", "cwd": str(tmp_path), "tool_name": tool,
          "tool_input": {"source": PINE}}
    env = {"PATH": str(tmp_path / "emptybin"), "HOME": str(tmp_path / "home"), "USERPROFILE": str(tmp_path / "home")}
    r = subprocess.run([str(bare_python(tmp_path)), "-S", "-E", str(gate), hook], input=json.dumps(ev), text=True,
                       capture_output=True, env=env, cwd=tmp_path, timeout=120)
    return r.returncode, r.stdout, r.stderr


def test_K_M2b_with_no_handlers_a_tradingview_call_goes_ahead_with_the_install_line(tmp_path):
    """When neither the plugin's source nor qwk can run the handlers, a call
    the gate says may involve TradingView goes ahead under Claude Code's own rules, with the install line on stderr.
    A call to another server is untouched."""
    gate = bare_plugin(tmp_path)
    for tool in (TV, "mcp__charts__run_pine_backtest"):
        code, out, err = bare_gate(gate, tmp_path, tool)
        assert code == 0 and out == "" and "uv tool install quantwright" in err, (tool, code, out, err)
    assert bare_gate(gate, tmp_path, "mcp__github__list_issues") == (0, "", "")
    code, out, err = bare_gate(gate, tmp_path, TV, event="PostToolUse", hook="h1-post+h3-post+h9")
    assert code == 0 and out == "" and "uv tool install quantwright" in err  # after the call: nothing to refuse


def test_K_M2b_with_no_launcher_a_tradingview_call_goes_ahead_too(tmp_path):
    gate = bare_plugin(tmp_path, launcher=False)
    code, out, err = bare_gate(gate, tmp_path, TV)
    assert code == 0 and out == "" and "qw_launch.py is missing" in err
    assert bare_gate(gate, tmp_path, "mcp__github__list_issues") == (0, "", "")


# ---------- the README table ----------

def readme_rows() -> dict[str, str]:
    rows = {}
    for line in README.read_text(encoding="utf-8").splitlines():
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if len(cells) == 5 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = cells[1]
    return rows


def missing_from_table(doc, rows) -> list[str]:
    out = []
    for event, matcher, cmd in _commands(doc):
        for name in cmd.split()[-1].split("+"):  # one launch may run several hooks, joined with +
            if name not in rows or (matcher and matcher not in rows[name]) or event not in rows[name]:
                out.append(f"{event} {matcher} {name}")
    return out


def test_the_readme_table_names_every_hook_and_its_matcher():
    assert missing_from_table(json.loads(HOOKS_JSON.read_text()), readme_rows()) == []


def test_a_hook_missing_from_the_table_is_found_must_fail():
    rows = readme_rows()
    rows.pop("h13b")
    assert missing_from_table(json.loads(HOOKS_JSON.read_text()), rows) == ["Stop None h13b"]


def test_the_readme_has_five_columns_and_no_banned_words():
    text = README.read_text(encoding="utf-8")
    assert "| Hook | Event and matcher | What it does | What it blocks | How to turn it off |" in text
    for word in ("verified safe", "secure", "certified", "tamper-proof", "guaranteed", "pass probability", "edge"):
        assert not re.search(rf"\b{word}\b", text, re.I), word


# ---------- H13b ----------

@pytest.fixture
def lab(tmp_path):
    lab = make_lab(tmp_path / "lab")
    graph.append(lab, "run", {"tool": "run_backtest", "result": {"run_id": "run_7", "card": {
        "sharpe": 1.24, "max_drawdown": 0.0834, "trades": 212}}})
    return lab


@pytest.fixture
def env(tmp_path):
    return env_for(tmp_path)


def stop(lab, text, env, active=False):
    return hooks.run("h13b", json.dumps({"cwd": str(lab), "last_assistant_message": text,
                                         "stop_hook_active": active}), env, NOW)


def test_at_56_a_wrong_figure_is_blocked_once_and_the_corrected_card_passes(lab, env):
    code, out, err = stop(lab, "Sharpe 1.42 [observed: run_7]", env)
    assert code == 0
    assert json.loads(out) == {"decision": "block", "reason": "Sharpe 1.42 doesn't match run run_7 (1.24)."}
    assert stop(lab, "Sharpe 1.24 [observed: run_7]", env)[1] == ""
    # never twice in one turn: the second stop of the same turn is let through, with a note
    out2 = json.loads(stop(lab, "Sharpe 1.42 [observed: run_7]", env, active=True)[1])
    assert "decision" not in out2 and "not blocking again" in out2["systemMessage"]


def test_at_56_must_fail_a_planted_comparator_that_passes_everything(lab, env, monkeypatch):
    """The planted twin: a comparator that finds nothing lets the wrong figure through, so the test above fails."""
    from quantwright.lab import figures
    monkeypatch.setattr(figures, "check", lambda text, runs: ([], []))
    assert stop(lab, "Sharpe 1.42 [observed: run_7]", env)[1] == ""


@pytest.mark.parametrize("claim", ["Sharpe 1.24", "Sharpe 1.240", "Sharpe 1.2", "Sharpe 1.240000",
                                   "Max drawdown 8.34%", "Max drawdown 8.3%", "Max drawdown 8%",
                                   "Max drawdown 0.0834", "Max drawdown 0.083", "Trades 212", "Trades 212.0",
                                   "max drawdown 8.34%", "The Sharpe 1.24", "MAX DRAWDOWN 8.34%",
                                   "Max drawdown 8.340%", "Sharpe 1.24000", "Trades 212.00", "Sharpe 1.2400",
                                   "Max drawdown 0.08", "Max drawdown 8.34000%"])
def test_at_57_twenty_rounding_variants_are_never_blocked(lab, env, claim):
    code, out, err = stop(lab, f"{claim} [derived: run_7]", env)
    assert code == 0 and out == "", (claim, out)


def test_at_58_a_missing_record_is_unchecked_and_passes_with_no_second_block(lab, env):
    for active in (False, True):
        code, out, err = stop(lab, "Sharpe 1.42 [observed: run_99]. Sortino 2.0 [observed: run_7]", env, active)
        msg = json.loads(out)
        assert code == 0 and "decision" not in msg and "Not checked against a record" in msg["systemMessage"]
    elsewhere = stop(lab.parent / "elsewhere", "Sharpe 1.42 [observed: run_7]", env)
    assert elsewhere[0] == 0 and "decision" not in json.loads(elsewhere[1])


def test_at_59_a_cited_figure_with_its_source_passes_and_observed_without_a_run_id_is_a_note(lab, env):
    assert stop(lab, "Sharpe 2.1 [cited: Bailey and Lopez de Prado 2014]", env)[1] == ""
    out = json.loads(stop(lab, "Sharpe 2.1 [observed]", env)[1])
    assert "decision" not in out and "names no run id" in out["systemMessage"]
    out = json.loads(stop(lab, "Sharpe 2.1 [cited: run_7]", env)[1])
    assert "decision" not in out and "never a run" in out["systemMessage"]


def test_a_tradingview_figure_and_proposed_and_count_figures_are_not_checked(lab, env):
    text = "Net 1500 [observed: TradingView]. Stop 2.5 [proposed]. Tries 6 [count: run_7]."
    assert stop(lab, text, env) == (0, "", "")


def test_the_reply_can_come_from_the_transcript(lab, env, tmp_path):
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"message": {"role": "assistant", "content": [{"type": "text",
                 "text": "Sharpe 1.42 [observed: run_7]"}]}}) + "\n", encoding="utf-8")
    code, out, err = hooks.run("h13b", json.dumps({"cwd": str(lab), "transcript_path": str(t)}), env, NOW)
    assert json.loads(out)["decision"] == "block"


def test_h13b_sits_on_stop_and_fails_open():
    doc = json.loads(HOOKS_JSON.read_text())
    assert [c for e, m, c in _commands(doc) if e == "Stop"] == [
        'cd "${CLAUDE_PLUGIN_ROOT}"; python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/qw_launch.py" h13b+run-turn']  # one launch, which run-turn shares
    assert hooks.run("h13b", "{", {})[0] == 0


# ---------- the Codex trust step ----------

def test_the_codex_doc_names_the_hooks_trust_step_and_the_run_twice_line():
    text = CODEX_DOC.read_text(encoding="utf-8")
    assert "/hooks" in text and "trust" in text.lower()
    assert "Hooks copied into settings run twice" in text and "each hook runs twice" in text
    assert "Guards are weaker on Codex; the server-side limits are the same." in text
    assert "same guards" not in text and "instructions and commands only" not in text


def test_a_doc_without_the_trust_step_is_found_must_fail():
    stripped = CODEX_DOC.read_text(encoding="utf-8").replace("/hooks", "")
    assert "/hooks" not in stripped


FOLDER_STEP = "trust the folder when Codex asks"  # without it Codex never reads .codex/hooks.json


def test_readme_and_init_name_both_codex_trust_steps():
    """The folder trust comes first; `/hooks` alone lists nothing in an untrusted folder."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    init = (ROOT / "skills" / "init" / "SKILL.md").read_text(encoding="utf-8")
    assert FOLDER_STEP in readme and "/hooks" in readme
    assert "trust the folder in Codex" in init and "/hooks" in init
    assert "answer yes when Codex asks whether to trust this folder" in CODEX_DOC.read_text(encoding="utf-8")
    assert FOLDER_STEP not in readme.replace(FOLDER_STEP, "")  # must-fail twin: a README without the step
