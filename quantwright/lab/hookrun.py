# SPDX-License-Identifier: MIT
"""One kit hook from this package's own files, standard library only: `cd <the kit's folder>; python3 -I <this file> <hook> [--codex]`.

Every Codex hook runs through it: the lab's `.codex/hooks.json` (`qwk lab codex-hook install`) and the
lockbox's managed TradingView guard. The guards before an MCP call, and the hooks that set what they need to know (IN_PROCESS), run here: the package and
`quantwright.lab` are stood in for by empty modules, so none of qwk's dependencies is imported and no `qwk` on PATH is
needed. The other hooks, and these when the handlers can't load here (a Python older than 3.11), run `qwk hook`,
given QWK_TIMEOUT seconds, less than every entry's 30 s timeout. qwk comes from the absolute folders on PATH and starts in this
package's folder. It fails open: when nothing runs, or it fails or
hangs, it prints one line on stderr and exits 0, so the call goes ahead. A decision (a deny answer, tv-codex's exit 2,
the artifact check's finding) passes through unchanged, except with --codex: there a deny exits 0 and the artifact
check's finding exits 0 as the JSON `decision: "block"` with its reason. Codex reads those JSON forms on exit 0 in any
shell, and on Windows it normally starts hooks with PowerShell -Command, which turns exit 2 into 1.
"""
import json
import os
import re
import subprocess
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FAILED = "QuantWright hook {name}: couldn't run ({why}); it decided nothing, so the call goes ahead."
IN_PROCESS = {"h2", "tv-codex", "h1-pre", "h12", "h1-post", "h3-post", "h3-fork"}  # standard library only; the rest use qwk
LOGS = {"h6", "h9"}  # what writes a result to the lab's log, through qwk
HUNG_FOR = 600  # seconds the session's hooks leave a qwk alone that hung (as hooks/qw_launch.py does on Claude Code)
HUNG = "qwk didn't answer earlier in this session"
QWK_TIMEOUT = 25  # seconds; the entries in templates/codex/lab-hooks.json and the lockbox's guard time out at 30


def hang_mark(data):
    """The file that says qwk hung in this session, or None when the input names no session."""
    try:
        session = re.sub(r"[^A-Za-z0-9_-]", "_", json.loads(data)["session_id"])[:80]
    except (ValueError, KeyError, TypeError):
        return None
    home = os.environ.get("QWK_HOME") or os.path.join(os.path.expanduser("~"), ".qwk")
    return os.path.join(os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(home, "cache", "plugin"), "cache", "hung", session)


def hung_lately(mark):
    try:
        with open(mark, encoding="utf-8") as f:
            return 0 <= time.time() - float(f.read()) < HUNG_FOR
    except (OSError, ValueError, TypeError):
        return False


def note_hang(mark, hung):
    """Write the mark after a hang, or take it away once qwk answers. A mark that can't be written costs another wait."""
    try:
        if hung and mark:
            os.makedirs(os.path.dirname(mark), exist_ok=True)
            with open(mark, "w", encoding="utf-8") as f:
                f.write(str(time.time()))
        elif mark and os.path.exists(mark):
            os.unlink(mark)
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


def handlers():
    for name, rel in (("quantwright", ""), ("quantwright.lab", "lab")):
        mod = types.ModuleType(name)
        mod.__path__ = [os.path.join(ROOT, "quantwright", rel)]
        sys.modules[name] = mod
    from quantwright.lab import hooks
    return hooks


def missed(name, data):
    """qwk didn't run: the results it would have logged are remembered beside the lab's log, and the next hook that works writes
    them as missed."""
    if LOGS & set(name.split("+")):
        try:
            handlers().missed(name, data.decode("utf-8", "replace"), dict(os.environ))
        except Exception:  # Python < 3.11, or a folder that can't be written
            pass


def main(argv, stdin=None):
    if not argv:
        print("usage: hookrun.py <hook> [--codex]", file=sys.stderr)
        return 0
    data = sys.stdin.buffer.read() if stdin is None else stdin
    names = argv[0].split("+")
    if any(n in IN_PROCESS for n in names) and not all(n in IN_PROCESS for n in names):
        # one entry after a TradingView call: what runs here first, so its mark is set whether or not qwk answers
        codes = [main(["+".join(n for n in names if (n in IN_PROCESS) is here), *argv[1:]], data) for here in (True, False)]
        return max(codes)
    try:
        if names[0] not in IN_PROCESS:
            raise LookupError("runs in qwk")
        code, out, err = handlers().run(argv[0], data.decode("utf-8", "replace"), dict(os.environ),
                                        codex="--codex" in argv[1:])
        out, err = (out + "\n" if out else "").encode("utf-8"), (err + "\n" if err else "").encode("utf-8")
    except Exception as e:
        why = type(e).__name__
        mark = hang_mark(data)
        if hung_lately(mark):
            print(FAILED.format(name=argv[0], why=HUNG), file=sys.stderr)
            missed(argv[0], data)
            return 0
        env = own_env(os.environ)
        env["CLAUDE_PROJECT_DIR"] = project(env, data)
        qwk = find("qwk", env.get("PATH"))
        try:
            r = subprocess.run([qwk, "hook"] + list(argv), input=data, capture_output=True, env=env, cwd=ROOT,
                               timeout=QWK_TIMEOUT) if qwk else None
            note_hang(mark, False)
        except subprocess.TimeoutExpired:
            r, why = None, f"qwk took over {QWK_TIMEOUT} s"
            note_hang(mark, True)
        except (OSError, subprocess.SubprocessError) as e2:
            r, why = None, type(e2).__name__
        if r is None or r.returncode != 0 and not (r.returncode == 2 and decided(r)):
            print(FAILED.format(name=argv[0], why="no qwk" if r is None and not qwk else why if r is None
                                else f"qwk exit {r.returncode}"), file=sys.stderr)
            missed(argv[0], data)
            return 0
        code, out, err = r.returncode, r.stdout, r.stderr
    if code == 2 and "--codex" in argv[1:]:  # Codex on Windows starts hooks with PowerShell -Command, which turns
        if b"qwk artifact check:" in err:   # exit 2 into 1 (a failed hook); its JSON forms hold in every shell
            out = (json.dumps({"decision": "block", "reason": err.decode("utf-8", "replace").strip()}) + "\n").encode()
            code = 0
        elif b'"deny"' in out:
            code = 0
    sys.stdout.buffer.write(out)
    sys.stderr.buffer.write(err)
    return code


if __name__ == "__main__":
    if sys.path and os.path.realpath(sys.path[0] or ".") == os.path.dirname(os.path.realpath(__file__)):
        del sys.path[0]  # run as a script: this folder's modules must not load as top-level modules
    sys.exit(main(sys.argv[1:]))
