# SPDX-License-Identifier: MIT
"""Paths, the lab file, file locks and the clock, shared by the lab modules."""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11: the hooks fail open
    tomllib = None

KIT_VERSION = "0.1.4"
LAB_TOML = Path(".quant") / "lab.toml"
EVENTS = Path("research") / "graph" / "events.jsonl"
SERVER_STATE = Path(".quant") / "state" / "server.json"

# The daily caps by TradingView plan, keyed by what the user typed, lower-cased. TradingView's MCP docs
# (tradingview.com/mcp/docs, read 11 Dec 2026) give Essential "or any legacy plan" 10 a day.
TV_CAPS = {"essential": 10, "legacy": 10, "plus": 20, "premium": 50, "ultimate": 500, "ai add-on": 500, "ai-add-on": 500,
           "ai addon": 500}


def sha256_hex(b: bytes | str) -> str:
    return hashlib.sha256(b.encode("utf-8") if isinstance(b, str) else b).hexdigest()


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def find_lab(start: str | Path | None) -> Path | None:
    """The nearest folder at or above `start` holding `.quant/lab.toml`, else None."""
    p = Path(start or os.getcwd()).resolve()
    for d in (p, *p.parents):
        if (d / LAB_TOML).is_file():
            return d
    return None


def read_lab(lab: Path) -> dict:
    if tomllib is None:
        raise RuntimeError("Python 3.11 or later is needed to read lab.toml")
    try:
        return tomllib.loads((lab / LAB_TOML).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def set_lab_keys(lab: Path, values: dict) -> bool:
    """Set top-level keys in lab.toml, keeping every other line (and the user's comments) as it is.

    Returns True if the file changed. A key is replaced where it stands, or added before the first table.
    """
    path = lab / LAB_TOML
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = old.splitlines()
    first_table = next((i for i, l in enumerate(lines) if re.match(r"\s*\[", l)), len(lines))
    for key, val in values.items():
        new_line = f"{key} = {toml_value(val)}"
        for i in range(first_table):
            m = re.match(rf"(\s*){re.escape(key)}\s*=\s*(.*)$", lines[i])
            if m:
                # keep a trailing comment if the old value was a simple one
                rest = m.group(2)
                cm = re.search(r"\s+#.*$", rest) if not rest.startswith(("[", "{")) else None
                lines[i] = new_line + (cm.group(0) if cm and '"' not in cm.group(0) else "")
                break
        else:
            lines.insert(first_table, new_line)
            first_table += 1
    new = "\n".join(lines) + "\n"
    if new == old:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(new, encoding="utf-8")
    os.replace(tmp, path)
    return True


def qwk_home() -> Path:
    from ..util import qwk_home as home  # one rule for both: QWK_HOME, ~/.qwk, else the project's .qwk
    return home()


def plugin_data(env: dict | None = None) -> Path:
    """Where the TradingView budget counter and the hooks' caches live.

    `${CLAUDE_PLUGIN_DATA}` when the hook runs under Claude Code. Without it (a test, or another client),
    `~/.qwk/cache/plugin`. Never a seal, a count of tries or study state.
    """
    env = os.environ if env is None else env
    d = env.get("CLAUDE_PLUGIN_DATA")
    if d:
        return Path(d)
    found = sorted((Path.home() / ".claude" / "plugins" / "data").glob("quantwright*"))
    if found:
        return found[0]
    from .. import util
    own = Path(os.environ.get("QWK_HOME") or Path.home() / ".qwk")
    if util._writable_or_creatable(own):  # Codex's hooks write it outside the sandbox; the agent's qwk reads it inside
        return own / "cache" / "plugin"
    kept = util.in_homes("cache", "plugin")
    try:
        return kept if kept.exists() or util._writable_or_creatable(kept) else util.qwk_home() / "cache" / "plugin"
    except util.Refused:  # nowhere to write
        return kept


@contextlib.contextmanager
def locked(path: Path):
    """An exclusive lock on `path`.lock for the length of the block (POSIX flock; Windows msvcrt)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = open(str(path) + ".lock", "a+", encoding="utf-8")
    try:
        try:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        except ImportError:  # Windows
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        yield
    finally:
        lock.close()


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def mcp_name(server: str) -> str:
    """A server name as it appears in tool names (`mcp__<name>__<tool>`)."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", server)


# QuantWright's own tool names. The server segment of the tool name is not ours to rely on: a claude.ai connector is
# `mcp__<uuid>__...` in the desktop app and `mcp__claude_ai_<name>__...` in the CLI. It must equal the server's tool names: h2 and h6 skip a tool that isn't here.
QW_TOOLS = frozenset((
    "describe_data", "create_study", "run_backtest", "get_result", "run_held_out_test", "compare_trades", "delete_study",
    "freeze_strategy", "list_freezes", "withdraw_freeze", "analyze_run", "get_job", "share_result", "get_series"))


def is_qw_tool(tool_name: str) -> bool:
    st = split_tool(tool_name)
    return bool(st and st[1] in QW_TOOLS)


def tv_tool_name(tool: str) -> str:
    """A TradingView tool's name in its documented form (tradingview.com/mcp/docs: `run_pine_backtest`). TradingView's
    hosted server (https://mcp.tradingview.com/mcp) names the same tool `mcp-tv-run-pine-backtest`.
    Every kit matcher compares names through this one function."""
    t = (tool or "").lower().replace("-", "_")
    return t[len("mcp_tv_"):] if t.startswith("mcp_tv_") else t


def split_tool(tool_name: str) -> tuple[str, str] | None:
    """`mcp__<server>__<tool>` into (server, tool), else None."""
    m = re.fullmatch(r"mcp__(.+?)__(.+)", tool_name or "")
    return (m.group(1), m.group(2)) if m else None
