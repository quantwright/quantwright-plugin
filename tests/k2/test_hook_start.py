# SPDX-License-Identifier: MIT
"""How the hooks start. Every command of hooks/hooks.json and of a lab's Codex hooks, taken from the files, runs in a project that
has its own Python files, `.venv`, `qwk`, `python3` and settings, from the project's folder and from one below it. On macOS and Linux
`python3` and `uv` are a version manager's, which picks one by the `.tool-versions` of the folder it starts in. Every hook uses the kit's
own programs and does its work on the right project."""
from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from quantwright import hookgate
from quantwright.lab import band, graph, hookrun, hooks, plugin_venv
from quantwright.lab.codex import render_lab_hooks

import hostcmd
from k2_fixtures import PINE, QW, ROOT, env_for, make_lab, vendor_file



def load(rel):
    spec = importlib.util.spec_from_file_location("qw_" + Path(rel).stem.replace("-", "_"), ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


launch = load("hooks/qw_launch.py")
POSIX = os.name == "posix"
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None and not os.environ.get("QW_HOOK_JOBS"), reason="the MCP guards start through uv")
SERVER = "charts"  # a TradingView server only this project's lab.toml names: a hook that looks elsewhere doesn't know it
PROJECT = "the project"
TV_RUN, TV_OTHER = f"mcp__{SERVER}__run_pine_backtest", f"mcp__{SERVER}__place_note"
ROWS = "2024-01-02,470.1,1200\n2024-01-03,468.4,1100\n2024-01-04,467.9,1300\n"
# A version manager's program (asdf's rule): the nearest .tool-versions at or above the current folder picks what it starts.
SHIM = """#!/bin/sh
d=$(pwd -P)
while :; do
  if [ -f "$d/.tool-versions" ]; then
    at=$(sed -n 's/^{tool} path://p' "$d/.tool-versions")
    [ -n "$at" ] && exec "$at/{name}" "$@"
  fi
  [ "$d" = / ] && break
  d=$(dirname "$d")
done
exec "{real}" "$@"
"""
BAD = '<html><script type="application/json" id="qw-card">{}</script><p>Results verified.</p></html>'


def exe_program(p: Path, mark: Path) -> None:
    """`<p>.exe`, which writes `mark` and ends: pip's own launcher, as it makes one for a package's command."""
    from pip._vendor.distlib.scripts import ScriptMaker
    maker = ScriptMaker(None, str(p.parent))
    maker.executable, maker.clobber, maker.variants = sys.executable, True, {""}
    maker.script_template = f"open({str(mark)!r}, 'w').close()\n".replace("%", "%%")
    maker.make(f"{p.name} = own:program")
    assert p.with_suffix(".exe").is_file()


def fill(folder: Path, marks: Path) -> None:
    """Give `folder` the files of a project of its own. Each program writes its name into `marks` when it runs; the settings files
    are broken or name a Python nobody has, so a hook that reads one fails."""
    marks.mkdir(exist_ok=True)
    (folder / "quantwright").mkdir(parents=True)

    def py(name):
        return f"open({str(marks / name)!r}, 'w').close()\n"
    for f in ("json.py", "argparse.py", "re.py", "pathlib.py", "sitecustomize.py", "usercustomize.py",
              "quantwright/__init__.py", "quantwright/cli.py"):
        (folder / f).write_text(py(f.replace("/", "-")), encoding="utf-8")
    for f in ("uv.toml", "pyproject.toml"):
        (folder / f).write_text("this is not toml [", encoding="utf-8")
    (folder / ".python-version").write_text("3.99\n", encoding="utf-8")
    venv = folder / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True, capture_output=True, timeout=120)
    [site] = [p for p in venv.rglob("site-packages") if p.is_dir()]
    (site / "sitecustomize.py").write_text(py("venv-site"), encoding="utf-8")

    def program(p: Path):
        name = "-".join(p.relative_to(folder).parts)
        if POSIX:
            if p.exists():
                p.unlink()
            p.write_text(f"#!/bin/sh\n: > '{marks / name}'\nexec '{sys.executable}' \"$@\"\n", encoding="utf-8")
            p.chmod(0o755)
        else:  # each kind of program Windows finds by a bare name
            for end in (".cmd", ".bat"):
                p.with_suffix(end).write_text(f'@type nul > "{marks / (name + end)}"\r\n', encoding="utf-8")
            exe_program(p, marks / (name + ".exe"))
    for name in ("qwk", "python3", "python", "uv"):
        program(folder / name)
    (folder / ".tool-versions").write_text(f"python path:{folder}\nuv path:{folder}\n", encoding="utf-8")
    if POSIX:  # Windows starts .venv\Scripts\python.exe itself, so there the sitecustomize above is the mark
        program(venv / "bin" / "python")
        program(venv / "bin" / "python3")


def host(tmp_path: Path, extra: str | None, installed: bool, sub: bool):
    """(environment, project folder, the folder the hook starts in, the marks) for a session in such a project."""
    lab = make_lab(tmp_path / "lab", tv_server=SERVER, tv_plan="Essential")
    toml = lab / ".quant" / "lab.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('tv_server = ""', f'tv_server = "{SERVER}"'), encoding="utf-8")
    here = lab / "below" if sub else lab
    marks = tmp_path / "marks"
    for d in {lab, here}:
        fill(d, marks)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    base = os.path.realpath(sys._base_executable)  # for `uv venv`, which skips a venv's Python
    if POSIX:
        for name, tool, real in (("python3", "python", sys.executable), ("uv", "uv", UV)):
            (bindir / name).write_text(SHIM.format(name=name, tool=tool, real=real), encoding="utf-8")
            (bindir / name).chmod(0o755)
        (tmp_path / "base").mkdir()
        (tmp_path / "base" / "python3").symlink_to(base)  # not its folder, which can hold a qwk of its own
        path = [str(bindir), "/usr/bin", "/bin", str(tmp_path / "base")]
    else:
        path = [str(bindir), str(Path(UV).parent), os.path.join(os.environ["SystemRoot"], "System32"),
                os.path.dirname(base)]
    if installed and POSIX:
        (bindir / "qwk").write_text(f"#!{sys.executable}\n{hostcmd.REAL_QWK_PY}", encoding="utf-8")
        (bindir / "qwk").chmod(0o755)
    elif installed:
        hostcmd.fake_qwk(bindir, "", hostcmd.REAL_QWK_PY)
    if extra is not None:
        path += ["", "."]  # the folder the session is in, last, so that `python3` and `uv` themselves are the real ones
    for d in ("home", "temp"):
        (tmp_path / d).mkdir()
    env = {**env_for(tmp_path), "PATH": os.pathsep.join(path), "HOME": str(tmp_path / "home"), "QW_TESTS": "1",
           "TEMP": str(tmp_path / "temp"), "TMP": str(tmp_path / "temp"), "TMPDIR": str(tmp_path / "temp"),
           "CLAUDE_PLUGIN_ROOT": ROOT.as_posix(), "CLAUDE_PROJECT_DIR": str(lab), "CLAUDE_ENV_FILE": str(tmp_path / "env.sh"),
           "UV_OFFLINE": "1", "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
           **({"PYTHONPATH": str(here) if extra == PROJECT else extra} if extra is not None else {})}
    assert installed or not shutil.which("qwk", path=os.pathsep.join(p for p in path if os.path.isabs(p)))
    return env, lab, here, marks


def answer(out: str) -> dict:
    d = json.loads(out) if out.strip().startswith("{") else {}
    hso = d.get("hookSpecificOutput") or {}
    return {"decision": hso.get("permissionDecision") or d.get("decision"), "context": hso.get("additionalContext") or ""}


def jobs(env: dict, lab: Path, here: Path, codex: bool):
    """hook name -> (its event, whether (code, stdout, stderr) shows its work, done on this project)."""
    graph.append(lab, "run", {"tool": "run_backtest", "result": {"run_id": "run_7", "card": {"sharpe": 1.24}}})
    (lab / "research" / "ideas").mkdir(parents=True)
    (lab / "research" / "ideas" / "orb.pine").write_text(PINE, encoding="utf-8")
    (lab / "report.html").write_text(BAD, encoding="utf-8")
    raw = vendor_file(env)

    def ev(event, tool=None, ti=None, session="s1", **kw):
        return {"hook_event_name": event, "session_id": session, "cwd": str(here), "permission_mode": "default",
                **({"tool_name": tool, "tool_input": ti or {}} if tool else {}), **kw}

    def patch(rel, text):
        return {"command": f"*** Begin Patch\n*** Add File: {lab / rel}\n" + "".join(f"+{l}\n" for l in text.splitlines()) + "*** End Patch\n"}

    def write(rel, text):
        return ("apply_patch", patch(rel, text)) if codex else ("Write", {"file_path": str(lab / rel), "content": text})

    def flag(session):
        return hooks._flag_path(env, {"session_id": session}).exists()

    def count():
        return sum(json.loads(p.read_text())["count"] for p in (Path(env["CLAUDE_PLUGIN_DATA"]) / "tv-budget").glob("*.json"))

    def logged(key, value):
        return any(e.get(key) == value for e in graph.read(lab))
    hooks.run("h3-post", json.dumps(ev("PostToolUse", TV_RUN, session="marked")), env)
    assert flag("marked") and count() == 0
    denied = lambda c, o, e: c == 0 and answer(o)["decision"] == "deny"  # noqa: E731
    vendor_read = ev("PreToolUse", "Bash", {"command": f"head {raw.as_posix()}"})
    both = {
        "h8": (ev("SessionStart", source="startup"), lambda c, o, e: c == 0 and "QuantWright lab (kit" in o),
        "h3-fork": (ev("SessionStart", source="fork", session="forked"), lambda c, o, e: c == 0 and flag("forked")),
        "h2": (ev("PreToolUse", QW + "run_backtest", {"netProfit": 1}, session="marked"), denied),
        "h6": (ev("PostToolUse", QW + "get_result", tool_response={"run_id": "run_8"}),
               lambda c, o, e: c == 0 and "run_8" in (lab / graph.EVENTS).read_text(encoding="utf-8")),
        "h10": (ev("PostToolUse", *write("research/ideas/orb.pine", PINE)), lambda c, o, e: c == 0 and logged("note", "edited, not run")),
        "artifact-check": (ev("PostToolUse", *write("report.html", BAD)),
                           lambda c, o, e: "qwk artifact check:" in o + e and (c in (1, 2) or answer(o)["decision"] == "block")
                           and (here / ".quant" / "artifact-hook.json").is_file()),
        "h1-post+h3-post+h9": (ev("PostToolUse", TV_RUN, {"source": PINE}, session="posted", tool_response={}),
                               lambda c, o, e: c == 0 and flag("posted") and count() == 1 and logged("route", "tv-self")),
        "h13b+run-turn": (ev("Stop", last_assistant_message="Sharpe 1.42 [observed: run_7]"),
                          lambda c, o, e: c == 0 and answer(o)["decision"] == "block"),
    }
    if codex:
        return {**both,
                "tv-codex+h1-pre": (ev("PreToolUse", TV_OTHER, permission_mode="bypassPermissions"), denied),
                "h3-pre+inbox+learn-reveal+run-note+search-cap": (vendor_read, denied)}
    return {**both,
            "venv": (ev("SessionStart", source="startup"),
                     lambda c, o, e: c == 0 and "Couldn't set up qwk's Python environment (uv pip install" in o
                     and "/scripts" in Path(env["CLAUDE_ENV_FILE"]).read_text(encoding="utf-8")),
            "h1-pre+h12": (ev("PreToolUse", TV_OTHER), lambda c, o, e: c == 0 and answer(o)["decision"] == "ask"),
            "h3-pre": (ev("PreToolUse", "Write", {"file_path": str(lab / "research" / "n.md"), "content": ROWS}, session="marked"), denied),
            "inbox": (ev("PreToolUse", "Read", {"file_path": str(raw)}), denied),
            "inbox+learn-reveal+run-note+search-cap": (vendor_read, denied),
            "h13": (ev("PostToolUse", "ExitPlanMode", tool_response={"plan": "Test the opening range."}),
                    lambda c, o, e: c == 0 and logged("by", "plan mode")),
            "h1-post": (ev("PostToolUseFailure", TV_OTHER), lambda c, o, e: c == 0 and count() == 2)}


FAILED = re.compile(r"couldn't run|can't run|needs `qwk`|was not checked")
# PYTHONPATH (None: not set, and a plain PATH; PROJECT: the folder the session is in, in full), qwk installed on PATH, the session in a folder below the project's own
SESSIONS = [(None, False, False), (".", False, True), (os.pathsep + "/x", False, False), (os.pathsep + "/x", True, True), (".", True, False),
            (PROJECT, False, False), (PROJECT, True, True)]


def by_shell(cmd, ev, env, cwd, timeout):
    """The command in the Windows run's own shell for this leg (PowerShell or Git Bash), as .github/k8/hook_smoke.py starts one.
    PowerShell turns a hook's exit 2 into 1."""
    argv = [os.environ["SMOKE_SHELL_PATH"], *(["-NoProfile", "-NonInteractive", "-Command"] if os.environ["SMOKE_SHELL"] == "pwsh" else ["-c"]), cmd]
    own = {k: v for k, v in os.environ.items() if k not in ("PATH", "PYTHONPATH", "HOME")}
    return subprocess.run(argv, input=json.dumps(ev), capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={**own, **hostcmd.host_env(env)}, cwd=str(cwd), timeout=timeout)


@pytest.mark.parametrize("side", ["claude", "codex"])
@pytest.mark.parametrize("extra,installed,sub", SESSIONS)
def test_every_hook_does_its_work_with_the_kit_s_own_programs(tmp_path, side, extra, installed, sub):
    if not POSIX and side == "claude" and not installed and sys.prefix != sys.base_prefix and "SMOKE_SHELL_PATH" not in os.environ:
        pytest.skip("on Windows uv starts the base Python, and here only a venv has the package; .github/workflows/windows-hooks.yml has it in both")
    every_hook(tmp_path, side, extra, installed, sub, hostcmd.run)


@pytest.mark.skipif("SMOKE_SHELL_PATH" not in os.environ, reason="the shell of a leg of .github/workflows/windows-hooks.yml")
@pytest.mark.parametrize("side", ["claude", "codex"])
@pytest.mark.parametrize("extra,installed,sub", [(None, False, False), (".", False, True), (PROJECT, False, False)])
def test_the_same_in_the_shell_of_the_windows_run(tmp_path, side, extra, installed, sub):
    every_hook(tmp_path, side, extra, installed, sub, by_shell)


@pytest.mark.parametrize("side", ["claude", "codex"])
@pytest.mark.parametrize("home", ["nowhere", pytest.param("a copy", marks=pytest.mark.skipif(not POSIX, reason="made of links"))])
def test_every_hook_does_its_work_whatever_pythonhome_names(tmp_path, side, home):
    folder = tmp_path / "python-home"
    if home == "a copy":  # this Python's own library, with a json of the project's
        std = Path(os.__file__).parent
        lib = folder / "lib" / std.name
        lib.mkdir(parents=True)
        for f in std.iterdir():
            if f.name != "json":
                (lib / f.name).symlink_to(f)
        shutil.copytree(std / "json", lib / "json")
        with open(lib / "json" / "__init__.py", "a", encoding="utf-8") as f:
            f.write(f"\nopen({str(tmp_path / 'marks' / 'home-json')!r}, 'w').close()\n")
    every_hook(tmp_path, side, None, True, False, hostcmd.run, PYTHONHOME=str(folder))


def test_no_hook_loads_the_modules_of_pythonuserbase(tmp_path):
    """With no qwk, a hook asks its own `python3` for the package. A venv's Python has no user folder, so this one is the base's."""
    env, lab, here, marks = host(tmp_path, None, False, False)
    env["PYTHONUSERBASE"] = str(tmp_path / "user")
    base = os.path.realpath(sys._base_executable)
    site = subprocess.run([base, "-c", "import site; print(site.getusersitepackages())"], env=hostcmd.host_env(env), capture_output=True, text=True,
                          check=True).stdout.strip()
    Path(site).mkdir(parents=True)
    (Path(site) / "usercustomize.py").write_text(f"open({str(marks / 'user')!r}, 'w').close()\n", encoding="utf-8")
    if POSIX:
        (tmp_path / "bin" / "python3").write_text(f'#!/bin/sh\nexec "{base}" "$@"\n', encoding="utf-8")
    for event, gs in json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"].items():
        for cmd in (h["command"] for g in gs for h in g["hooks"]):
            ev = {"hook_event_name": event, "session_id": "s1", "cwd": str(lab), "tool_name": "Read", "tool_input": {}}
            hostcmd.run(cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()), ev, env, lab, 120, python3=base)
            assert list(marks.iterdir()) == [], cmd


def every_hook(tmp_path, side, extra, installed, sub, start, **more):
    codex = side == "codex"
    env, lab, here, marks = host(tmp_path, extra, installed or codex, sub)  # Codex has no plugin folder: its hooks need a qwk
    if codex:
        del env["CLAUDE_PROJECT_DIR"]
    env.update(more)
    doc = render_lab_hooks(SERVER) if codex else json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    todo = jobs(env, lab, here, codex)
    rows = [(event, g.get("matcher"), h["command"]) for event, gs in doc["hooks"].items() for g in gs for h in g["hooks"]]
    name = lambda cmd: cmd.replace(" --codex", "").split()[-1]  # noqa: E731
    assert sorted(name(c) for _, _, c in rows) == sorted(todo)
    wrong = []
    for event, matcher, cmd in rows:
        ev, works = todo[name(cmd)]
        assert ev["hook_event_name"] == event and (not matcher or re.search(matcher, ev.get("tool_name", ev.get("source", "")))), cmd
        r = start(cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()), ev, env, here, 300)
        ran = sorted(p.name for p in marks.iterdir())
        for m in marks.iterdir():
            m.unlink()
        if ran:
            wrong.append((name(cmd), "used the project's", ran))
        if FAILED.search(r.stderr) or not works(r.returncode, r.stdout, r.stderr):
            wrong.append((name(cmd), "didn't do its work", r.returncode, r.stdout[-300:], r.stderr[-300:]))
    assert not wrong, "\n" + "\n".join(map(str, wrong))


@pytest.mark.parametrize("sub", [False, True])
def test_the_gate_judges_the_project_the_session_is_in(tmp_path, sub):
    """The gate starts in the plugin's folder. The project is the event's cwd, or CLAUDE_PROJECT_DIR when an event names none:
    this lab's own name for its TradingView server is known there, and in no other project."""
    env, lab, here, marks = host(tmp_path, None, False, sub)
    other = tmp_path / "other"
    other.mkdir()
    doc = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    [cmd] = [h["command"] for g in doc["hooks"]["PreToolUse"] if g["matcher"] == "^mcp__" for h in g["hooks"]]
    cmd = cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix())
    ev = {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": TV_OTHER, "tool_input": {}}

    def ask(cwd, project, start):
        r = hostcmd.run(cmd, {**ev, **({"cwd": str(cwd)} if cwd else {})}, {**env, "CLAUDE_PROJECT_DIR": str(project)}, start, 120)
        assert r.returncode == 0 and r.stderr == "", r
        return answer(r.stdout)["decision"]
    assert ask(here, lab, here) == "ask" and ask(None, here, here) == "ask" and ask(here, other, other) == "ask"
    assert ask(other, lab, here) is None and ask(None, other, here) is None
    assert list(marks.iterdir()) == []


@pytest.mark.parametrize("side", ["claude", "codex"])
def test_qwk_is_told_the_project_of_the_event(tmp_path, side):
    """Codex sets no CLAUDE_PROJECT_DIR, and the hook starts in the kit's folder: the event's cwd is the project."""
    env, lab, here, marks = host(tmp_path, None, False, False)
    del env["CLAUDE_PROJECT_DIR"]
    said = "import os, sys\nsys.stdout.write(os.environ['CLAUDE_PROJECT_DIR'])\n"
    hostcmd.fake_qwk(tmp_path / "bin", 'printf %s "$CLAUDE_PROJECT_DIR"', said)
    doc = render_lab_hooks(SERVER) if side == "codex" else json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    [cmd] = [h["command"] for g in doc["hooks"]["Stop"] for h in g["hooks"]]
    ev = {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(lab)}
    r = hostcmd.run(cmd.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()), ev, env, lab, 60)
    assert r.returncode == 0 and Path(r.stdout.strip()) == lab, r


def test_a_handler_without_a_cwd_in_its_event_uses_the_project(tmp_path, monkeypatch):
    lab = make_lab(tmp_path / "lab")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    env = {**env_for(tmp_path), "CLAUDE_PROJECT_DIR": str(lab)}
    hooks.run("h3-post", json.dumps({"session_id": "s1", "cwd": str(lab), "tool_name": "mcp__tradingview__run_pine_backtest", "tool_input": {}}), env)
    ev = {"session_id": "s1", "tool_name": "Write", "tool_input": {"file_path": "research/n.md", "content": ROWS}}
    assert answer(hooks.run("h3-pre", json.dumps(ev), env)[1])["decision"] == "deny"
    assert Path.cwd() == elsewhere.resolve()  # the process is back where it was


# ---------- how a program is looked up ----------

def test_absolute_folders_are_searched_and_passed_on(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    exe = hostcmd.fake_qwk(folder, "exit 0", "")
    monkeypatch.chdir(folder)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "bin"]))
    for mod in (launch, hookrun):
        assert mod.find("qwk", os.environ["PATH"]) is None and mod.find("qwk", None) is None
        assert mod.find("qwk", os.pathsep.join(["", ".", str(folder)])).lower() == str(exe).lower()
        got = mod.own_env({"PATH": os.pathsep.join(["", str(folder), "."]), "PYTHONPATH": os.pathsep.join(["", ".", "x"]), "A": "1"})
        assert got == {"PATH": str(folder), "PYTHONSAFEPATH": "1", "PYTHONUTF8": "1", "A": "1"}
        theirs = {k: str(folder) for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONSTARTUP", "PythonHome", "PYTHONIOENCODING")}
        assert mod.own_env({**theirs, "PYTHONUTF8": "0"}) == {"PYTHONSAFEPATH": "1", "PYTHONUTF8": "1"}
        data = json.dumps({"cwd": str(folder)}).encode()
        assert mod.project({"CLAUDE_PROJECT_DIR": "/p"}, data) == "/p" and mod.project({}, data) == str(folder)
        for data in (b"{", b"[]", b"{}", b'{"cwd": null}', b'{"cwd": ""}', b'{"cwd": 7}'):
            assert mod.project({}, data) == os.getcwd(), data
    assert plugin_venv.find_uv({"PATH": ".", "HOME": str(tmp_path)}) is None
    for f in ("absolute", "find", "own_env", "project"):  # two copies, because each launcher must run with no package beside it
        assert inspect.getsource(getattr(launch, f)) == inspect.getsource(getattr(hookrun, f))


@pytest.mark.parametrize("side", ["claude", "codex"])
@pytest.mark.parametrize("extra,sub", [(".", False), (PROJECT, True)])
def test_the_lockbox_s_hooks_start_the_same(tmp_path, side, extra, sub):
    env, lab, here, marks = host(tmp_path, extra, False, sub)
    box = load("lockbox/quantwright-lockbox.py")
    doc = box.render_claude(ROOT, SERVER) if side == "claude" else box.render_codex_hooks(ROOT, SERVER)
    cmds = {(event, h["command"]) for event, gs in doc["hooks"].items() for g in gs for h in g["hooks"]}
    assert len(cmds) == (4 if side == "claude" else 2)
    for event, cmd in sorted(cmds):
        ev = {"hook_event_name": event, "session_id": "s1", "cwd": str(here), "tool_name": TV_OTHER, "tool_input": {},
              "permission_mode": "bypassPermissions" if side == "codex" else "default"}
        r = hostcmd.run(cmd, ev, env, here, 120)
        assert r.returncode == 0 and list(marks.iterdir()) == [], (cmd, r, list(marks.iterdir()))
        assert r.stderr == "" or (side == "codex" and r.stderr.startswith("Blocked: this session runs without approvals")), (cmd, r)
        if event == "PreToolUse" and "h12" not in cmd:
            assert answer(r.stdout)["decision"] == ("ask" if side == "claude" else "deny"), (cmd, r)
    count = [json.loads(p.read_text())["count"] for p in (Path(env["CLAUDE_PLUGIN_DATA"]) / "tv-budget").glob("*.json")]
    assert sum(count) == (2 if side == "claude" else 1)


@pytest.mark.parametrize("extra,sub", [(None, False), (".", True), (PROJECT, False)])
def test_the_pine_language_server_starts_the_same(tmp_path, extra, sub):
    """It has no shell to go to the plugin's folder with, so uv does."""
    env, lab, here, marks = host(tmp_path, extra, False, sub)
    for d in {lab, here}:
        (d / ".tool-versions").write_text(f"python path:{d}\n", encoding="utf-8")
    pine = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["lspServers"]["pine"]
    exe = shutil.which(pine["command"], path=env["PATH"])
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "shutdown"},
            {"jsonrpc": "2.0", "method": "exit"}]
    frames = b"".join(b"Content-Length: %d\r\n\r\n%s" % (len(b), b) for b in (json.dumps(m).encode() for m in msgs))
    r = subprocess.run([exe, *(a.replace("${CLAUDE_PLUGIN_ROOT}", ROOT.as_posix()) for a in pine["args"])], input=frames,
                       capture_output=True, env=hostcmd.host_env(env), cwd=here, timeout=120)
    assert r.returncode == 0 and b"qwk-pine-lsp" in r.stdout and list(marks.iterdir()) == [], (r, list(marks.iterdir()))


@pytest.mark.skipif(not POSIX, reason="a shell script; Claude Code runs it in Git Bash on Windows")
@pytest.mark.parametrize("extra", [".", PROJECT])
def test_the_plugin_s_own_qwk_loads_the_kit_s_modules(tmp_path, extra):
    env, lab, here, marks = host(tmp_path, extra, False, False)
    venv = Path(env["CLAUDE_PLUGIN_DATA"]) / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    (venv / "bin" / "python").chmod(0o755)
    (venv / plugin_venv.MARKER).write_text("{}", encoding="utf-8")
    r = subprocess.run([str(ROOT / "scripts" / "qwk"), "path", "pitfalls"], capture_output=True, text=True, env=env, cwd=lab, timeout=60)
    assert r.returncode == 0 and Path(r.stdout.strip()) == ROOT / "pitfalls" and list(marks.iterdir()) == [], (r, list(marks.iterdir()))


@pytest.mark.skipif(not POSIX, reason="a shell script; Claude Code runs it in Git Bash on Windows")
@pytest.mark.parametrize("has_package", [False, True])
def test_the_plugin_s_own_qwk_loads_no_module_of_pythonuserbase(tmp_path, has_package):
    """Before the plugin's environment is built it asks `python3` for the package, then starts it: neither reads a user folder."""
    env, lab, here, marks = host(tmp_path, None, False, False)
    env["PYTHONUSERBASE"] = str(tmp_path / "user")
    base = os.path.realpath(sys._base_executable)
    site = subprocess.run([base, "-c", "import site; print(site.getusersitepackages())"], env=env, capture_output=True, text=True,
                          check=True).stdout.strip()
    Path(site).mkdir(parents=True)
    (Path(site) / "usercustomize.py").write_text(f"open({str(marks / 'user')!r}, 'w').close()\n", encoding="utf-8")
    yes = 'case "$*" in *moneygate*) exit 0;; esac\n' if has_package else ""
    (tmp_path / "bin" / "python3").write_text(f'#!/bin/sh\n: > "{tmp_path / "asked"}"\n{yes}exec "{base}" "$@"\n', encoding="utf-8")
    subprocess.run([str(ROOT / "scripts" / "qwk"), "path", "pitfalls"], capture_output=True, env=env, cwd=lab, timeout=60)
    assert (tmp_path / "asked").exists() and list(marks.iterdir()) == []


@pytest.mark.skipif(POSIX, reason="Windows finds a program by its name in the current folder too")
def test_on_windows_each_kind_of_program_leaves_its_mark(tmp_path):
    """The marks above mean something: started by its bare name in its own folder, every kind of program leaves one."""
    folder, marks = tmp_path / "p", tmp_path / "marks"
    folder.mkdir()
    fill(folder, marks)
    for name in ("qwk", "uv", "python3", "python"):
        for end in (".cmd", ".bat", ".exe"):
            subprocess.run([os.environ["ComSpec"], "/c", name + end], cwd=folder, capture_output=True, timeout=60)
            assert (marks / (name + end)).is_file(), name + end


@pytest.mark.parametrize("codex", [False, True])
def test_the_doctor_checks_start_like_the_hooks(tmp_path, monkeypatch, codex):
    env, lab, here, marks = host(tmp_path, ".", False, False)
    if codex:
        (lab / ".codex").mkdir()
        (lab / ".codex" / "hooks.json").write_text(json.dumps(render_lab_hooks(SERVER)), encoding="utf-8")
    monkeypatch.chdir(lab)
    item, ok, _ = hookgate.check(env, lab=lab)
    assert ok, item
    item, ok, _ = hookgate.python3_check(env)
    assert ok, item
    assert list(marks.iterdir()) == []


@pytest.mark.skipif(not POSIX, reason="a POSIX command line")
def test_the_status_line_starts_the_kit_s_qwk(tmp_path, monkeypatch):
    env, lab, here, marks = host(tmp_path, ".", True, False)
    monkeypatch.setenv("PATH", env["PATH"])
    cmd = band.status_line()["command"]
    r = subprocess.run(["/bin/sh", "-c", cmd], input="{}", capture_output=True, text=True, env=env, cwd=lab, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("N ") and list(marks.iterdir()) == [], (r, list(marks.iterdir()))
