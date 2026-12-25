# SPDX-License-Identifier: MIT
"""`qwk doctor`: an ordered checklist with the next step.

It never prints a key ("key present"), and it asks for Databento's monthly limit in Databento's own portal:
Databento's docs say it can't be changed through the API, so it is the one cap an agent can't move.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import __version__, errata, hookgate, records
from .data import licences
from .lab import guard
from .lab.common import find_lab
from .lab.hookrun import find
from .secrets_helper import key_present
from .util import Refused, qwk_home, qwk_homes

PORTAL_STEP = ("Set a monthly limit in Databento's own portal (its API can't change it, so an agent can't either). "
               "Then run `qwk settings databento-cap --set-on <date>`.")


def settings_path(home: Path | None = None) -> Path:
    return (home or qwk_home()) / "settings.json"


def load_settings(home: Path | None = None) -> dict:
    out: dict = {}
    for h in reversed(qwk_homes(home)):  # the folder qwk writes to has the last word
        if (p := h / "settings.json").exists():
            out.update(json.loads(p.read_text(encoding="utf-8")))
    return out


def save_setting(key: str, value, home: Path | None = None) -> None:
    p = settings_path(home)
    s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}  # this folder's own: nothing is copied from the other
    s[key] = value
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(s, indent=1, sort_keys=True), encoding="utf-8")


DEBRIEF_ASK = "templates/lab/debrief-count-question.md"
DEBRIEF_NOT_HERE = ("Turning on the debrief count is your own choice, so it is asked only in a terminal you are typing in. "
                    "Run `qwk settings debrief-count on` there yourself. Nothing was changed.")


def debrief_count_on(home: Path | None = None) -> bool:
    return load_settings(home).get("debrief_count") is True


def debrief_count_setting(value: str, home: Path | None = None, stdin=None, out=print) -> int:
    """`qwk settings debrief-count on|off|status`. Local; default off. `on` asks the question in
    templates/lab/debrief-count-question.md (default No) and takes a typed y from a terminal only. Nothing here sends anything."""
    from . import kitroot
    if value == "off":
        save_setting("debrief_count", False, home)
        out("Weekly debrief count: off. Nothing is sent.")
    elif value == "on":
        stdin = stdin or sys.stdin
        if not stdin.isatty():
            raise Refused(DEBRIEF_NOT_HERE)
        out((kitroot.KIT_ROOT / DEBRIEF_ASK).read_text(encoding="utf-8").strip())
        if stdin.readline().strip().lower() not in ("y", "yes"):
            save_setting("debrief_count", False, home)
            out("Weekly debrief count: off.")
        else:
            save_setting("debrief_count", True, home)
            out("Weekly debrief count: on. Turn it off any time with `qwk settings debrief-count off`.")
    else:
        out("Weekly debrief count: on. Turn it off with `qwk settings debrief-count off`." if debrief_count_on(home) else
            "Weekly debrief count: off. Turn it on only with `qwk settings debrief-count on`.")
    return 0


# SEC EDGAR asks each request for the user's own name and email (never ours). `qwk doctor` asks once,
# in a terminal the user types in, and keeps it in settings.json; `qwk data edgar-ua` hands it to a fetch.
EDGAR_KEY = "edgar_user_agent"
EDGAR_NONE = "SEC asks for a name and email in each request. Run `qwk doctor` to set yours. Nothing was fetched."
EDGAR_ASK = ("SEC EDGAR asks each request for your own name and email (for example: Jane Doe jane@example.com). "
             "It is kept on this machine and sent only to SEC. Type yours, or press Enter to skip:")


def edgar_user_agent(home: Path | None = None) -> str | None:
    return load_settings(home).get(EDGAR_KEY) or None


def ask_edgar_user_agent(home: Path | None = None, stdin=None, out=print) -> None:
    """Ask once, only in a terminal, only while none is kept. A line without an email is not kept."""
    stdin = stdin or sys.stdin
    if edgar_user_agent(home) or not stdin.isatty():
        return
    out(EDGAR_ASK)
    ua = " ".join(stdin.readline().split())
    if "@" in ua and " " in ua:
        save_setting(EDGAR_KEY, ua, home)
        out("Kept. qwk doctor won't ask again.")
    else:
        out("Not kept (it needs a name and an email). qwk doctor asks again next time.")


def _claude_version() -> str | None:
    exe = find("claude", os.environ.get("PATH"))
    if not exe:
        return None
    try:
        return subprocess.run([exe, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


CLAUDE_MIN = (2, 1, 328)  # the README's minimum


def _claude_too_old(cv: str) -> bool:
    """Whether a `claude --version` line names a version older than CLAUDE_MIN. A line it can't read is not."""
    m = re.match(r"\s*v?(\d+)\.(\d+)\.(\d+)\b", cv)
    return bool(m) and tuple(int(g) for g in m.groups()) < CLAUDE_MIN


def checklist(home: Path | None = None, lab=None, env=None, kr=None, claude_version=_claude_version,
              errata_source=None, errata_fetch=None) -> list[tuple[str, bool, str]]:
    """(item, ok, next step) in order."""
    out = []
    out.append(("Python 3.11 or later", sys.version_info >= (3, 11), "Install Python 3.11 or later."))
    out.append((f"qwk {__version__}", True, ""))
    out.append(("uv: found" if find("uv", os.environ.get("PATH")) else "uv: not found (optional; it pins converter environments)",
                True, ""))
    cv = claude_version()
    old = bool(cv) and _claude_too_old(cv)
    out.append((f"Claude Code: {cv}" if cv else "Claude Code: not found (optional; the kit's guards run in it)",
                not old, "Update Claude Code to 2.1.328 or later." if old else ""))
    out.append(hookgate.check(env, lab=find_lab(lab)))  # Codex's own path in a Codex lab, else uv; a
    # sandboxed probe says it can't check rather than "MCP calls go ahead unchecked"
    out.append(hookgate.python3_check(env))  # the other hooks start with python3
    try:
        out.append((f"licences.toml reads ({len(licences.load())} rows)", True, ""))
    except Refused as e:
        out.append(("licences.toml reads", False, e.text))
    bad = records.verify_chain(lab)
    out.append(("records chain intact" if not bad else f"records chain: {bad[0]}", not bad,
                "Your local log was edited; logged tries are self-reported."))
    has_key = key_present("databento", env, kr)
    out.append(("Databento key present" if has_key else "Databento key: none (optional)", True,
                "" if has_key else "Only if you use Databento: `qwk data connect databento`."))
    if has_key:
        cap = load_settings(home).get("databento_portal_cap_set_on")
        out.append((f"Databento monthly limit set in its portal (you said, {cap})" if cap else
                    "Databento monthly limit in its portal: not set", bool(cap), PORTAL_STEP))
    out.append((("Weekly debrief count: on; turn it off any time with `qwk settings debrief-count off`" if
                 debrief_count_on(home) else "Weekly debrief count: off (the default; `qwk settings debrief-count off` keeps it so)"),
                True, ""))
    out.append(("EDGAR User-Agent: set (your name and email, asked once)" if edgar_user_agent(home) else
                 "EDGAR User-Agent: not set (only for SEC EDGAR; run `qwk doctor` in your own terminal to set it)", True, ""))
    tv_names = guard.tool_names_line(lab, env)  # a renamed TradingView tool must not silence the guards unseen
    if tv_names:
        out.append((tv_names, True, ""))
    try:
        if errata_source is None:
            as_of, listed, online = errata.latest(errata_fetch)
            out.append(("Network: quantwright.com reached (errata list read)" if online else
                        "Network: quantwright.com not reached (cards and your data work without it; errata use the "
                        "packaged copy)", True, ""))  # the errata read is the network check; no second call
            if not online:
                out.append((f"Errata as of {as_of or 'an unknown date'}, offline", True, ""))
            errata_source = lambda: listed  # noqa: E731
        hits = errata.affecting(lab, errata_source)
    except (OSError, ValueError):
        out.append((errata.OFFLINE, True, ""))
    else:
        if not hits:
            out.append(("No errata affect your cards", True, ""))
        for er, n in hits:
            out.append((errata.line(er, n), False, "Re-run them with `qwk rerun`."))
    return out


def render(items) -> tuple[int, str]:
    lines, first_next = [], None
    for i, (label, ok, nxt) in enumerate(items, 1):
        lines.append(f"{i}. [{'ok' if ok else 'to do'}] {label}")
        if not ok and first_next is None:
            first_next = nxt
    lines.append(f"Next step: {first_next}" if first_next else "Nothing to do.")
    return (0 if first_next is None else 1), "\n".join(lines)
