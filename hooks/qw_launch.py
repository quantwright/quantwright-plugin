# SPDX-License-Identifier: MIT
"""Launcher for every bundled hook: `cd "${CLAUDE_PLUGIN_ROOT}"; python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/qw_launch.py" <hook> [--codex]`.

It is a Python file, not a shell script, so a hook starts the same on Windows, macOS and Linux.
It finds `qwk` in this order, runs `qwk hook <hook>` with the hook's JSON on stdin, and passes the answer and exit code on:

1. `qwk` on PATH;
2. the plugin's venv (`$CLAUDE_PLUGIN_DATA/venv`, or `~/.claude/plugins/data/quantwright*/venv`), `Scripts/` or `bin/`,
   running this plugin's own source;
3. this Python, `-m quantwright`, if the package imports from this plugin's source.

Programs come from the absolute folders on PATH, and each starts in this plugin's folder, without the user's own settings for Python. The project is CLAUDE_PROJECT_DIR, else the event's `cwd`.

If none works and the hook is `venv`, the launcher builds the venv itself (`quantwright/lab/plugin_venv.py`, loaded
without the package's dependencies), so a plugin-only install gets qwk from its first session on. Otherwise every hook
fails open (exit 0) and prints the same line.

The hooks before a call to an MCP tool (`h2`, `h1-pre`, `h12`), and what they need to know (`h1-post`, `h3-post`, `h3-fork`), don't
look for qwk: they run in this process from this plugin's own source, standard library only. They fail open: if they can't load or they raise, the call goes
ahead with one line on stderr, never a block, and Claude Code's own rules apply.
No hook blocks for its own failure: qwk's exit 2 is passed on only when it is a decision (a deny answer, or the
artifact check's finding); any other exit 2 becomes one line on stderr and exit 0. It waits for qwk at most 80% of
the hook's hooks.json timeout, so a hung qwk ends here with that line, not in a silent time-out. After one hang the
session's other hooks don't ask qwk again for ten minutes (`venv` always does). A result the lab's log didn't get for want of
qwk is remembered beside it, and the next hook that works writes it as missed.
Standard library only.
"""
import glob
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Before an MCP call, and what sets the marks it reads: run here from the plugin's source, with no qwk, no venv and no third-party
# import. A mark that needed qwk would leave h2 off wherever qwk is missing or hangs.
IN_PROCESS = {"h2", "h1-pre", "h12", "h1-post", "h3-post", "h3-fork"}
LOGS = {"h6", "h9", "h13"}  # what writes a result to the lab's log, through qwk

# The one session-start hook that says so on screen, once per session start, when `qwk` cannot be run at all.
SESSION_NOTICE = {"venv"}

HUNG_FOR = 600  # seconds the session's hooks leave a qwk alone that hung
HUNG = "qwk didn't answer earlier in this session"
FAILED = "QuantWright hook {name}: couldn't run ({why}); it decided nothing, so Claude Code's own rules apply."


def hang_mark(env, data):
    """The file that says qwk hung in this session, or None when the input names no session."""
    try:
        session = re.sub(r"[^A-Za-z0-9_-]", "_", json.loads(data)["session_id"])[:80]
    except (ValueError, KeyError, TypeError):
        return None
    home = env.get("QWK_HOME") or os.path.join(env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~"), ".qwk")
    return pathlib.Path(env.get("CLAUDE_PLUGIN_DATA") or os.path.join(home, "cache", "plugin"), "cache", "hung", session)


def hung_lately(mark):
    try:
        return 0 <= time.time() - float(mark.read_text(encoding="utf-8")) < HUNG_FOR
    except (OSError, ValueError, AttributeError):
        return False


def note_hang(mark, hung):
    """Write the mark after a hang, or take it away once qwk answers. A mark that can't be written costs another wait."""
    try:
        if hung and mark:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(str(time.time()), encoding="utf-8")
        elif mark and mark.exists():
            mark.unlink()
    except OSError:
        pass


def decided(r):
    """Whether qwk's exit 2 is a decision (a deny answer, or the artifact check's finding), not its own failure."""
    return b'"deny"' in r.stdout or b"qwk artifact check:" in r.stderr


def absolute(path):
    """The absolute folders of a PATH-like value."""
    return [p for p in (path or "").split(os.pathsep) if os.path.isabs(p)]


def find(name, path):
    """The program `name` in the absolute folders of `path`, else None."""
    ends = [""] if os.name == "posix" else os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep)
    files = (os.path.join(d, name + end) for d in absolute(path) for end in ends)
    return next((f for f in files if os.path.isfile(f) and os.access(f, os.X_OK)), None)


def own_env(env):
    """`env` for a program a hook starts: absolute folders only in PATH, and of Python's own variables only those set here."""
    path = os.pathsep.join(absolute(env.get("PATH")))
    kept = {k: v for k, v in env.items() if k != "PATH" and not k.upper().startswith("PYTHON")}
    return {**kept, **({"PATH": path} if path else {}), "PYTHONSAFEPATH": "1", "PYTHONUTF8": "1"}


def project(env, data):
    """The session's project folder: CLAUDE_PROJECT_DIR, else the `cwd` of the hook's JSON. A hook starts in the kit's folder."""
    try:
        cwd = json.loads(data)["cwd"]
    except (ValueError, KeyError, TypeError):
        cwd = None
    return env.get("CLAUDE_PROJECT_DIR") or (cwd if isinstance(cwd, str) and cwd else os.getcwd())


MISSING = ("QuantWright's guard needs `qwk`. Start a new session so the plugin builds its own environment (this needs uv and Python 3.11 or later). Or install it yourself: `uv tool install quantwright`.")


def venv_pythons(env):
    homes = []
    if env.get("CLAUDE_PLUGIN_DATA"):
        homes.append(os.path.join(env["CLAUDE_PLUGIN_DATA"], "venv"))
    home = env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")
    homes += sorted(glob.glob(os.path.join(home, ".claude", "plugins", "data", "quantwright*", "venv")))
    for venv in homes:
        for rel in (("Scripts", "python.exe"), ("bin", "python")):
            py = os.path.join(venv, *rel)
            if os.path.isfile(py) and os.access(py, os.X_OK):
                yield py


def tool_bin_dirs(env):
    """Where `uv tool install` puts `qwk`: UV_TOOL_BIN_DIR, XDG_BIN_HOME, then ~/.local/bin (uv's own order). That folder is
    often not on the PATH of a session that was already running when the install finished."""
    home = env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")
    return [env[k] for k in ("UV_TOOL_BIN_DIR", "XDG_BIN_HOME") if env.get(k)] + [os.path.join(home, ".local", "bin")]


def candidates(env):
    """Each way to start qwk, as (argv prefix, env additions), best first. The `-m quantwright` ones are probed."""
    exe = find("qwk", env.get("PATH")) or find("qwk", os.pathsep.join(tool_bin_dirs(env)))
    if exe:
        yield [exe], {}
    src = {"PYTHONPATH": ROOT}
    for py in venv_pythons(env):
        yield [py, "-P", "-m", "quantwright"], src
    yield [sys.executable, "-P", "-m", "quantwright"], src


def budget(name):
    """Seconds this hook may wait for qwk: 80% of its timeout in hooks.json (48 s when it isn't found there)."""
    try:
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            doc = json.load(f)
        ts = [h.get("timeout", 60) for gs in doc["hooks"].values() for g in gs for h in g["hooks"]
              if h.get("command", "").split()[-1:] == [name]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        ts = []
    return 0.8 * min(ts or [60])


def imports(prefix, env, timeout=60):
    """The probe loads the CLI and the module every hook's startup reaches (moneygate: pynacl). A Python older than 3.11 has no -P: it fails."""
    try:
        r = subprocess.run(prefix[:-2] + ["-c", "import quantwright.cli, quantwright.moneygate"], env=env, cwd=ROOT, capture_output=True,
                           timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def source_package():
    """This plugin's own `quantwright` and `quantwright.lab`, stood in for by empty modules, so their imports (pandas...)
    don't run and the lab modules load with the standard library only."""
    for name, rel in (("quantwright", ""), ("quantwright.lab", "lab")):
        mod = types.ModuleType(name)
        mod.__path__ = [os.path.join(ROOT, "quantwright", rel)]
        sys.modules[name] = mod


def build_venv(env):
    """The venv hook's own work when no qwk can run: `plugin_venv.ensure`, which needs only the standard library."""
    source_package()
    from quantwright.lab import plugin_venv
    return plugin_venv.ensure(env, root=pathlib.Path(ROOT))


def run_in_process(argv, env, data):
    """(exit code, stdout, stderr) of `qwk hook <argv>` computed here, from the plugin's source. Raises when the handlers
    can't load (no package beside the launcher, or a Python older than 3.11)."""
    source_package()
    from quantwright.lab import hooks
    return hooks.run(argv[0], data.decode("utf-8", "replace"), env, codex="--codex" in argv[1:])


def missed(name, env, data):
    """qwk didn't run: the results it would have logged are remembered beside the lab's log."""
    if LOGS & set(name.split("+")):
        try:
            source_package()
            from quantwright.lab import hooks
            hooks.missed(name, data.decode("utf-8", "replace"), env)
        except Exception:  # no package beside this file, Python < 3.11, a folder that can't be written
            pass


def qwk_on_path(env):
    """Add scripts/ to the END of the session's PATH (Claude Code sources CLAUDE_ENV_FILE before each shell command), so the
    agent finds `qwk` after the plugin install alone; a qwk the user installed comes first."""
    target = env.get("CLAUDE_ENV_FILE")
    if not target:
        return
    folder = os.path.join(ROOT, "scripts").replace("\\", "/")
    if folder[1:3] == ":/":  # Git Bash on Windows
        folder = "/" + folder[0].lower() + folder[2:]
    lines = ['export PATH="$PATH:"' + shlex.quote(folder) + "\n"]
    data = env.get("CLAUDE_PLUGIN_DATA")
    if data and env.get("CLAUDE_CONFIG_DIR"):  # moved away from ~/.claude, where scripts/qwk looks by itself
        lines.append("export CLAUDE_PLUGIN_DATA=" + shlex.quote(data) + "\n")
    try:
        with open(target, "a+", encoding="utf-8") as f:
            f.seek(0)
            have = f.read()
            f.write("".join(line for line in lines if line not in have))
    except OSError:
        pass


def main(argv, env=None, stdin=None):
    env = own_env(os.environ if env is None else env)
    if not argv:
        print("usage: qw_launch.py <hook> [--codex]", file=sys.stderr)
        return 0
    if argv[0] == "venv":
        qwk_on_path(env)
    data = sys.stdin.buffer.read() if stdin is None else stdin
    wait = budget(argv[0])  # by the entry's own name, before the part that runs here is taken off it
    here = [n for n in argv[0].split("+") if n in IN_PROCESS]
    if here:
        try:
            code, out, err = run_in_process(["+".join(here), *argv[1:]], env, data)
        except Exception:  # the handlers can't load here (no package beside this file, Python < 3.11): try qwk below
            pass
        else:
            for text, stream in ((out, sys.stdout), (err, sys.stderr)):
                if text:
                    stream.buffer.write((text + "\n").encode("utf-8"))
            rest = [n for n in argv[0].split("+") if n not in IN_PROCESS]
            if not rest:
                return code
            argv = ["+".join(rest), *argv[1:]]  # only after a call (h9): the ones that ran here say nothing on stdout there
    mark = hang_mark(env, data)
    if argv[0] != "venv" and hung_lately(mark):
        print(FAILED.format(name=argv[0], why=HUNG), file=sys.stderr)
        missed(argv[0], env, data)
        return 0
    deadline = time.monotonic() + wait
    for prefix, add in candidates(env):
        run_env = {**env, **add, "CLAUDE_PROJECT_DIR": project(env, data)}
        if prefix[-2:] == ["-m", "quantwright"] and not imports(prefix, run_env, max(deadline - time.monotonic(), 0.1)):
            if time.monotonic() >= deadline:
                note_hang(mark, True)
            continue
        try:
            r = subprocess.run(prefix + ["hook"] + argv, input=data, env=run_env, cwd=ROOT, capture_output=True,
                               timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:  # a hung qwk decides nothing; say so before Claude Code's own time-out
            note_hang(mark, True)
            print(FAILED.format(name=argv[0], why=f"qwk took over {wait:.0f} s"), file=sys.stderr)
            missed(argv[0], env, data)
            return 0
        except OSError:
            continue
        note_hang(mark, False)
        if r.returncode not in (0, 2) and b"ModuleNotFoundError" in r.stderr:
            continue  # qwk starts but a dependency is missing (imports are lazy): same as no qwk, so the install line
        if r.returncode == 2 and not decided(r):  # never a block for qwk's own failure (an old qwk, a crash)
            print(FAILED.format(name=argv[0], why="qwk exit 2"), file=sys.stderr)
            missed(argv[0], env, data)
            return 0
        sys.stdout.buffer.write(r.stdout)
        sys.stderr.buffer.write(r.stderr)
        return r.returncode
    if argv[0] == "venv":
        try:
            said = build_venv(env)[1]
        except Exception:  # no package beside the launcher, or it fails: the line below still tells them how to get qwk
            said = ""
        if said:
            print(json.dumps({"systemMessage": said}))
            return 0
    missed(argv[0], env, data)
    print(MISSING, file=sys.stderr)
    if argv[0] in SESSION_NOTICE:  # an exit-0 hook's stderr is not shown to the user; this message is
        print(json.dumps({"systemMessage": MISSING}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
