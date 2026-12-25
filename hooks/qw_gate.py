# SPDX-License-Identifier: MIT
"""The hook gate: `uv run ... --directory <plugin folder> python -S -E qw_gate.py <hook>[+<hook>...]`. The TradingView hooks match every MCP tool, so this small
gate decides first. It imports nothing (`-S -E`: no site packages, no PYTHON* settings; not even `os`) and reads the hook's JSON with
string operations only. It runs the launcher, in this same process, only when the call may involve TradingView:
  - the server name has "tradingview" (any case, "-" or "_" between the words), or
  - the server is the one the lab names as `tv_server` in .quant/lab.toml (never the only trigger: the first rule is not
    read from config), or
  - the tool name has "pine" in it (run_pine_backtest, validate_pine_script, ...).
Anything else exits 0 with no output at once: no decision, as if the hook were not there. The decision itself is always
the Python handler's, so the gate can only skip a call the handler would have ignored. No POSIX shell is needed.
It fails open: if the launcher is missing or raises, the call goes ahead with one line on stderr, never a block.
hooks.json starts it with `uv run`, not `python3`: one word that bash and PowerShell both run, and uv finds a real Python
(its own first, then PATH, skipping the Microsoft Store's `python3` stub), so it starts on Windows without Git Bash too.
"""
import sys

NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")
ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def field(text, key):
    """The string value of the first `"key": "..."` in the JSON text, escapes decoded (a Windows cwd has `\\\\`), or None."""
    tag = '"' + key + '"'
    i = text.find(tag)
    while i > 0 and text[i - 1] == "\\":  # the key's name inside another string, not a key
        i = text.find(tag, i + 1)
    if i < 0:
        return None
    i += len(tag)
    n = len(text)
    while i < n and text[i] in " \t\r\n":
        i += 1
    if i >= n or text[i] != ":":
        return None
    i += 1
    while i < n and text[i] in " \t\r\n":
        i += 1
    if i >= n or text[i] != '"':
        return None
    out = []
    i += 1
    while i < n:
        c = text[i]
        if c == '"':
            return "".join(out)
        if c == "\\" and i + 1 < n:
            e = text[i + 1]
            if e == "u" and i + 6 <= n:
                try:
                    out.append(chr(int(text[i + 2:i + 6], 16)))
                except ValueError:
                    return None
                i += 6
                continue
            out.append(ESCAPES.get(e, e))
            i += 2
            continue
        out.append(c)
        i += 1
    return None


def maybe_tradingview(text, env=None):
    """True when the call may involve TradingView, so the handlers must see it."""
    t = field(text, "tool_name") or ""
    if not t.startswith("mcp__"):
        return False
    server, sep, tool = t[len("mcp__"):].partition("__")
    if not sep:
        tool = server
    s, tl = server.lower(), tool.lower()
    if "tradingview" in s or "trading-view" in s or "trading_view" in s:
        return True
    if "pine" in tl or "tradingview" in tl:
        return True
    # the lab's own TradingView server name: nearest .quant/lab.toml at or above the event's cwd
    d = field(text, "cwd")
    if not d:
        import os  # only when the event has no cwd: the common path imports nothing
        env = os.environ if env is None else env
        d = env.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    while True:
        here = d.rstrip("/\\")
        found = named_in(here + "/.quant/lab.toml", server)
        if found is not None:
            return found
        i = max(here.rfind("/"), here.rfind("\\"))
        if i < 0:
            return False
        d = here[:i] or "/"


def named_in(toml, server):
    """None when there is no lab.toml here; else whether its `tv_server` names this server (or a plugin's
    `..._<name>`). A name with other characters than letters, digits, `_` and `-` is passed to Python's own comparison."""
    try:
        f = open(toml, encoding="utf-8", errors="replace")
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError:
        return False
    with f:
        for line in f:
            if line.startswith("tv_server") and "=" in line:
                v = line.split("=", 1)[1].lstrip()
                if v.startswith('"'):
                    v = v[1:]
                v = v.split('"', 1)[0]
                if not v:
                    return False
                if not set(v) <= NAME_CHARS:
                    return True
                return server == v or server.endswith("_" + v)
    return False


NO_LAUNCHER = ("QuantWright's TradingView guard can't run: the plugin's hooks/qw_launch.py is missing, so this call was not "
               "checked. Reinstall the plugin.")
FAILED = "QuantWright's TradingView guard couldn't run ({why}), so this call was not checked; Claude Code's own rules apply."


def main(argv, env=None, stdin=None):
    data = sys.stdin.buffer.read() if stdin is None else stdin
    text = data.decode("utf-8", "replace")
    if not maybe_tradingview(text, env):
        return 0
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qw_launch.py")
    ns = {"__name__": "qw_launch", "__file__": path}
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
    except OSError:
        print(NO_LAUNCHER, file=sys.stderr)
        return 0
    try:
        exec(compile(src, path, "exec"), ns)
        return ns["main"](argv, env, data)
    except Exception as e:  # never a block because the guard itself failed
        print(FAILED.format(why=type(e).__name__), file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
