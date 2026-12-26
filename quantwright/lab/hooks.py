# SPDX-License-Identifier: MIT
"""The kit's hook handlers. `qwk hook <id>` calls `run()`.

Every handler is a pure function of the hook's JSON input, the environment and the clock, returning
(exit code, stdout, stderr), so a test can feed it a planted call.

Rules every handler keeps:
- No PreToolUse handler ever answers "allow": only "ask", "deny" or nothing.
- No handler reads `tool_response`, except H13 (`tool_response.plan` of `ExitPlanMode` only) and H6 (the
  result of QuantWright's own tools only, through `ingest`). Nothing from a TradingView tool's output is
  read, stored or sent.
- No handler makes a network call, except `venv`: its uv install fetches qwk's packages from PyPI once.
- On a failure every handler fails open (exit 0, nothing decided, so Claude Code's own permission rules apply) and
  prints one line on stderr. That holds for H2 too: a guard that can't run must never block a call that plain
  Claude Code would make.

Hooks are guards, not guarantees. For runs on QuantWright, the server keeps the count and the hold-out. A local count is your own log.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import glob
import json
import os
import re
import secrets
import shlex
import time
from pathlib import Path

from . import figures, graph, guard, ingest, learn, lockbox, plugin_venv, tvnames, tvshape
from .common import (EVENTS, KIT_VERSION, SERVER_STATE, TV_CAPS, find_lab, is_qw_tool, locked, mcp_name, parse_iso,
                     plugin_data, read_json, read_lab, sha256_hex, split_tool, tv_tool_name, utcnow,
                     write_json)

from ..kitroot import KIT_ROOT  # noqa: E402
from ..util import file_sha256, forget_folders, qwk_homes, unknown_folders  # noqa: E402

# ---- texts ----
# After plain bars, or after anything else TradingView returned: legal's words of 22 Dec 2026, 13:19.
H2_SERIES = ("Not sent: `{line}` in '{field}' looks like a price series, and TradingView returned data in this session{fork}. Its terms "
             "(§27.3) bar passing that on. Nothing was sent or counted. If this is TradingView's, leave it out. If it is the user's own "
             "results or notes, say what the figures are in a header, or put the run id or date range in each row, and send again. Send "
             "the user's own prices from a new session. Never rename TradingView's data to get it through.")
H2_RESULT = ("Not sent: `{line}` in '{field}' looks like a backtest result, and TradingView returned results in this session{fork}, or a "
             "tool the kit doesn't know did. Its terms (§27.3) bar passing that on. Nothing was sent or counted. If this is "
             "TradingView's, leave it out. If it comes from the user's own run, add that run's id to each row, or send it from a new "
             "session.")
H2_EVENTS = ("Blocked: this call carries something that looks like TradingView output, in '{field}': `{line}`. Nothing was sent "
            "or counted. TradingView returned data in this session{fork}, and its terms (§27.3) bar "
            "passing that on. If this is TradingView's, leave it out. If it is your own, send it from a new session.")
H2_FORK = ", or in an earlier one this session may be a copy of"
H3_SERIES = ("Not saved: `{line}` looks like a price series, and TradingView returned data in this session{fork}. Its terms (§27.3) bar "
             "building a dataset or archive from what its connector returns. If this is TradingView's, leave it out; you can still write "
             "what you concluded from it. If it is the user's own results, log or notes, add a header that says what the figures are "
             "(sharpe, fee, deposit) or put the run id or date range in each row, and save again. The user's own prices, fills or equity "
             "curve go in data/. Never rename TradingView's data to get it through.")
H3_TRADES = ("Not saved: `{line}` looks like a backtest result, and TradingView returned results in this session{fork}, or a tool the kit "
             "doesn't know did. Its terms (§27.3) bar building a dataset or archive from that. If this is TradingView's, leave it out. If "
             "it comes from the user's own run, add that run's id to each row, or save it in data/.")
H12_ASK = ("This run would include your hidden years (from {date} on). Turn on the template's seal guard first.")
H3_RELEASES = ("Note: these look like economic releases. If they came from TradingView, leave them out: its terms (§27.3) bar "
               "building a dataset or archive from what its connector returns. If they came from another source, such as BLS "
               "or FRED, carry on.")
H3_UNNAMED = ("Note: these dated figures have no name. If they came from TradingView, leave them out: its terms (§27.3) bar building a "
              "dataset or archive from what its connector returns. If they are the user's own, carry on; a column header saying what "
              "they are helps.")
H3_SUMMARY = ("Note: if these figures came from TradingView, leave them out: its terms (§27.3) bar building a dataset or archive from what "
              "its connector returns. If they are the user's own, carry on.")
INBOX_BLOCK = ("Blocked: this file comes from {vendor}, and we haven't read that vendor's licence as letting raw rows into an AI "
               "conversation. That holds for the user's own copy too. Tell the user so, and offer totals instead: `qwk data peek <file>` "
               "shows its columns and dates, and a script can work with the rows without printing them.")
REPEAT = ("Same script as {m} minutes ago. If it hit compile_timeout, don't retry: repeats can block your Pine "
          "for an hour.")
LOOK_FIRST = "If a request doesn't name its file, market or rule, look in this folder before you ask."
OFFER = ("This folder isn't a QuantWright lab. To set one up, run /quantwright:init ($quantwright:init in Codex): it "
         "shows a plan and writes nothing until you say yes. (Shown once per folder.)")
REMINDER = ("Reminder: TradingView's terms (§27.3) require you to switch off model training in this assistant, where "
            "it has that setting, while its connector is connected. Your answer on this computer: {answer}. To answer: "
            "qwk lab guard install --training-off yes | not-yet | no-tradingview")
FR_REMINDER = ("Reminder: this lab uses FirstRate Data. Its licence lets your AI assistant use the data only as a "
               "service provider acting for you; a provider that trains on it would be using it for itself. Switch off "
               "model training in this assistant. Your answer on this computer: {answer}. To answer: "
               "qwk lab guard install --training-off yes")
LAB_MISSING = ("This folder has a `.quant/` folder but its lab file `.quant/lab.toml` is missing, so the kit's lab "
               "hooks are doing nothing. Run /quantwright:init ($quantwright:init in Codex), or `qwk lab init-file`, to "
               "recreate it.")
PLAN_SAVED = ("The approved plan's fingerprint is saved on this computer (register event {seq}). When you create "
              "the study, you may offer the approved plan as decision_text; send it only if the user agrees.")
SEARCH_CAP_MANY = "This one command runs {k} settings and would go past your cap. "
SEARCH_CAP_UNKNOWN = "This one command runs several settings, how many can't be read from it, and may go past your cap. "
SEARCH_CAP_ASK = ("Search cap{reached}: study '{study}' has {n} version{s} logged and the cap you set is {cap}. Each "
                  "extra version makes the best result more likely to be luck. Yes runs it past the cap, counted; no "
                  "stops here, and the agent reports what you have.")
SEARCH_CAP_NOTE = ("Search cap{reached}: study '{study}' has {n} version{s} logged; the user set the cap at {cap}. Ask the "
                   "user before running more versions: each extra one makes the best result more likely to be luck.")
RUN_NOTE = ("Not logged: this runs the lab's backtest runner (`{runner}`) directly, so it is not counted as a version. "
            "Run it as `qwk run -- <the same command>`: it logs the version and prints the count. A run with the same "
            "command and the same figures as a logged one is not a new try.")

OPENS_ASK = ("This may open the hidden years of study '{study}' (from {date}). They can be opened once: what comes after is no longer a test on "
             "unseen days. Yes runs it, and qwk logs the look if the result states its dates (start and end); no keeps them closed.")
OPENS_DENY = ("Not run: nothing shows that this stops before the hidden years of study '{study}' (from {date}), and outside `qwk run` nobody would "
              "log that they were read. They open once, on the user's yes. To stay before them: name an end before {date}, or use a copy of the file "
              "that stops there. To open them: the second reader of the `check` skill first, then the user's yes, then "
              "`qwk run --study {study} --trades <trades.csv> -- <the same command>`.")

# Tool names are compared in their documented form, through common.tv_tool_name: the hosted server's
# `mcp-tv-run-pine-backtest` is `run_pine_backtest` here.
TV_RUN_TOOLS = frozenset(("run_pine_backtest", "run_pine_indicator"))  # running the user's script; a compile check isn't
TV_BACKTEST_TOOLS = frozenset(("run_pine_backtest",))
# What each TradingView call that changes something is about to do, for the ask ("This would ... in your TradingView account.").
CHANGES = {
    "get_active_watchlist": "open your active watchlist, or make one if there is none", "create_watchlist": "create a watchlist",
    "delete_watchlist": "delete a watchlist", "update_watchlist": "change a watchlist",
    "add_to_watchlist": "add to a watchlist", "remove_from_watchlist": "remove from a watchlist",
    "create_alert": "create an alert", "update_alert": "change an alert", "delete_alert": "delete an alert",
    "stop_alerts": "stop alerts", "restart_alerts": "restart alerts", "create_pine_script": "save a new script",
    "update_pine_script": "change a saved script", "initiate_paper_account": "set up paper trading",
    "create_paper_account": "create a paper-trading account", "place_paper_order": "place a paper-trading order",
    "modify_paper_order": "change a paper-trading order", "cancel_paper_orders": "cancel paper-trading orders",
    "close_paper_positions": "close paper-trading positions",
    "update_paper_position_brackets": "change the stop or target of a paper-trading position",
}
# What returns a series or a report (bars, economic data, indicator values, a backtest, paper trades): after one of these,
# or a tool the kit doesn't know, h2 and h3 also look for copied rows. A quote, a list or a compile check doesn't count.
TV_SERIES_TOOLS = frozenset(("get_ohlcv", "get_economic_data", "run_pine_indicator", "run_pine_backtest",
                             "list_paper_trades"))
TV_BARS_TOOLS = frozenset(("get_ohlcv",))  # plain bars and nothing else: after them only a price series is looked for
# What returns economic releases: one of these, or a call whose input asks for them. After it h2 stops rows of dated events, and
# h3 gives a note.
TV_ECONOMIC_TOOLS = frozenset(("get_economic_data", "get_economic_calendar"))
TV_ECONOMIC_INPUT = re.compile(r"\b(?:ECONOMICS|FRED):|\brequest\s*\.\s*(?:economic|earnings)\b", re.I)
MARK_DAYS = 30  # Claude Code keeps a transcript 30 days by default: a fork takes over no mark older than that
PROBE_SESSION = "qwk-doctor"  # the session `qwk doctor` and the release checks probe h2 with: it counts as marked
# TradingView's own Pine tool names (tradingview.com/mcp/docs, read 11 Dec 2026). They identify TradingView behind a
# claude.ai connector, whose server segment is not the user's to name: `mcp__<uuid>__...` in the desktop app and
# `mcp__claude_ai_<name>__...` in the CLI (as for QuantWright's own tools, common.QW_TOOLS).
TV_PINE_TOOLS = frozenset(("run_pine_backtest", "validate_pine_script", "run_pine_indicator", "create_pine_script",
                           "update_pine_script", "get_pine_script_source", "get_pine_script_info", "search_pine_scripts"))
CONNECTOR_SEGMENT = re.compile(r"claude_ai_.+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
SOURCE_KEYS = ("source", "script", "pine_source", "pine_script", "pine_code", "code")

class Result(tuple):
    def __new__(cls, code: int = 0, out: str = "", err: str = ""):
        return super().__new__(cls, (code, out, err))


def _pre(decision: str, reason: str, context: str | None = None) -> str:
    assert decision in ("ask", "deny"), "a kit hook never answers allow"
    hso = {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}
    if context:
        hso["additionalContext"] = context
    return json.dumps({"hookSpecificOutput": hso})


def _context(event: str, text: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}})


def _lab(ev: dict, env: dict) -> Path | None:
    return find_lab(ev.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd())


def _cfg(lab: Path | None) -> dict:
    try:
        return read_lab(lab) if lab else {}
    except Exception:
        return {}


def is_tv_tool(tool_name: str, cfg: dict) -> bool:
    st = split_tool(tool_name)
    if not st:
        return False
    server, tool = st
    named = cfg.get("tv_server")
    if named:
        n = mcp_name(named)
        if server == n or server.endswith("_" + n):
            return True
    elif re.search(r"trading[_-]?view", server, re.I):
        return True
    return tv_tool_name(tool) in TV_PINE_TOOLS and bool(CONNECTOR_SEGMENT.fullmatch(server))


def _source(tool_input: dict) -> str | None:
    for k in SOURCE_KEYS:
        v = tool_input.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return None


PATCH_FILE = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+?)\s*$", re.M)


def edit_paths(ev: dict) -> list[Path]:
    """The files a write names, made absolute against the event's cwd: Claude Code's `file_path` (or
    `notebook_path`), else every `*** Add/Update/Delete File:` and `*** Move to:` line of a Codex `apply_patch`
    (its `tool_input.command`, also when the patch goes through the shell as `apply_patch <<EOF`)."""
    ti = ev.get("tool_input") or {}
    if not isinstance(ti, dict):
        return []
    fp = ti.get("file_path") or ti.get("notebook_path")
    names = [fp] if isinstance(fp, str) and fp else []
    cmd = ti.get("command")
    if not names and isinstance(cmd, str) and "*** Begin Patch" in cmd:
        names = PATCH_FILE.findall(cmd)
    cwd = Path(ev.get("cwd") or os.getcwd())
    return [(Path(n) if Path(n).is_absolute() else cwd / n).resolve() for n in names]


def _session_key(ev: dict) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(ev.get("session_id") or "no-session"))[:80]


ECONOMIC, BARS = "-economic", "-bars"
KINDS = ("", BARS, ECONOMIC)


def _flag_path(env: dict, ev: dict, kind: str = "") -> Path:
    """The session's mark: a TradingView call returned a series or a report (BARS: plain bars; ECONOMIC: economic releases). A mark is never
    taken away: a resumed or compacted session keeps its id and so its mark, and one left with /clear can be resumed."""
    return plugin_data(env) / "cache" / "h3" / f"{_session_key(ev)}{kind}.json"


def _marks(env: dict, ev: dict) -> tuple[bool, bool, bool]:
    """What came back in this session: (a report or another series, plain bars, economic releases)."""
    report, *rest = (_flag_path(env, ev, k).exists() for k in KINDS)
    return report or ev.get("session_id") == PROBE_SESSION, *rest


def _fork_words(env: dict, ev: dict) -> str:
    return H2_FORK if any((read_json(_flag_path(env, ev, k), {}) or {}).get("fork") for k in KINDS) else ""


def _asked(env: dict, ev: dict) -> frozenset:
    """The words of the symbols this session asked TradingView for."""
    return frozenset(w for k in KINDS for w in (read_json(_flag_path(env, ev, k), {}) or {}).get("asked") or [])


def _symbols(obj, named: bool = False):
    """The symbols in a call's input: what stands under a key such as symbol, symbols or ticker."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _symbols(v, bool(re.search("symbol|ticker", str(k), re.I)))
    elif isinstance(obj, list):
        for v in obj:
            yield from _symbols(v, named)
    elif named and isinstance(obj, str) and len(obj) <= 60:
        yield obj


def _set_flag(env: dict, ev: dict, set_at: str, kind: str = "", **more) -> None:
    if asked := sorted(_asked(env, ev) | set(more.pop("asked", ()))):
        more["asked"] = asked
    write_json(_flag_path(env, ev, kind), {"set_at": set_at, **more})


# ---- H1: the TradingView budget ----
def _budget_path(env: dict, now: dt.datetime) -> Path:
    return plugin_data(env) / "tv-budget" / f"{now.date().isoformat()}.json"


def h1_pre(ev: dict, env: dict, now: dt.datetime, codex: bool = False) -> Result:
    """Asks before a TradingView call that changes something there, before one the kit doesn't know, and before a backtest.
    A tool TradingView's docs mark read-only goes ahead without our ask, except where nobody is there to see it, or the same script went there within the hour: a repeat after a timeout can cost the user their Pine."""
    lab = _lab(ev, env)
    cfg = _cfg(lab)
    if not is_tv_tool(ev.get("tool_name", ""), cfg):
        return Result()
    tool = tv_tool_name(split_tool(ev["tool_name"])[1])
    backtest = tool in TV_BACKTEST_TOOLS
    optout = not codex and backtest and cfg.get("tv_ask_optout") == "readonly"
    free = not codex and tool in guard.READ_ONLY_TOOLS and not backtest
    mode = ev.get("permission_mode")
    if (optout and mode in UNATTENDED) or ((optout or free) and (mode == "dontAsk" or env.get("CLAUDE_CODE_ENTRYPOINT") == "sdk-cli")):
        # Where our ask would have been a refusal (-p, dontAsk), it still is: nobody would see the call.
        return Result(0, _pre("deny", UNATTENDED_DENY.format(mode=mode or "-p")))
    st = read_json(_budget_path(env, now), {}) or {}
    count = int(st.get("count", 0))
    cap = TV_CAPS.get(str(cfg.get("tv_plan", "")).strip().lower())
    over = bool(cap) and count >= cap
    parts = [_what_it_does(tool)] if not free and not codex else []
    if over:
        parts.append(f"Your plan's daily limit is probably used up ({count} of {cap} by our count). TradingView's "
                     "own count is the official one.")
    elif not free:
        parts.append(f"Our count of TradingView calls from this machine today (UTC): {count}. " +
                     (f"Your plan's limit is {cap} a day." if cap else "Your plan's daily limit: not entered."))
    if lab and tool in TV_RUN_TOOLS:  # a quote, a list or a saved script is no try
        study = _study_name(lab)
        tries = graph.tries(lab) + 1  # a try is a run whose result came back
        parts.append(f"This call counts as try {tries} on study '{study}'." if study else
                     f"This call counts as try {tries} logged on this machine.")
    again = False
    src = _source(ev.get("tool_input") or {})
    if src:
        h = sha256_hex(src)
        recent = [r for r in st.get("recent", []) if r.get("h") == h]
        if recent:
            m = int((now - parse_iso(recent[-1]["ts"])).total_seconds() // 60)
            if m < 60:
                again = True
                parts.append(REPEAT.format(m=m))
    reason = " ".join(parts)
    if codex:  # Codex has no ask, and its own approval prompt is the person's: a note
        return Result(0, _context("PreToolUse", reason))
    if (optout or free) and not again:  # no decision, so the user's own rules decide
        return Result(0, _context("PreToolUse", reason)) if reason else Result()
    # Claude Code 2.1.345's dialog shows the matching ask rule, not this reason, so the agent gets the line too
    return Result(0, _pre("ask", reason, reason))


def _what_it_does(tool: str) -> str:
    if tool in CHANGES:
        return f"This would {CHANGES[tool]} in your TradingView account."
    if tool in TV_BACKTEST_TOOLS:
        return "This runs a backtest in TradingView."
    return f"The kit doesn't know this TradingView tool ({tool}), so it can't say what it changes."


def _study_name(lab: Path) -> str | None:
    rs = (read_json(lab / SERVER_STATE, {}) or {}).get("research_state") or {}
    for k in ("study", "current_study"):
        v = rs.get(k)
        if isinstance(v, dict) and v.get("name"):
            return str(v["name"])
        if isinstance(v, str) and v:
            return v
    rec = rs.get("recent_studies")
    if isinstance(rec, list) and rec and isinstance(rec[0], dict) and rec[0].get("name"):
        return str(rec[0]["name"])
    return None


def h1_post(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Adds 1 for a TradingView call that ran (PostToolUse and PostToolUseFailure). Reads `tool_name` and the
    user's own source in `tool_input` (for the repeat warning); never `tool_response`."""
    cfg = _cfg(_lab(ev, env))
    name = ev.get("tool_name", "")
    if not is_tv_tool(name, cfg):
        return Result()
    path = _budget_path(env, now)
    with locked(path):
        st = read_json(path, {}) or {}
        st["count"] = int(st.get("count", 0)) + 1
        cutoff = now - dt.timedelta(minutes=60)
        recent = [r for r in st.get("recent", []) if parse_iso(r["ts"]) >= cutoff]
        src = _source(ev.get("tool_input") or {})
        if src:
            recent.append({"h": sha256_hex(src), "ts": now.isoformat()})
        st["recent"] = recent
        write_json(path, st)
    seen_path = plugin_data(env) / "cache" / "tv-tools-seen.json"
    seen = set(read_json(seen_path, []) or [])
    tool = split_tool(name)[1]
    if tool not in seen:
        write_json(seen_path, sorted(seen | {tool}))
    return Result()


# ---- H2: nothing from TradingView to us ----
def h2(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Refuses a call to our server that carries TradingView data (tvshape), in any field, known or not, however deep, once
    a TradingView call in the session has returned some. Before that nothing in the call can have come from one. After plain bars
    only a price series is one."""
    if not is_qw_tool(ev.get("tool_name", "")):
        return Result()
    ti = ev.get("tool_input")
    if ti is None:
        ti = {}
    if not isinstance(ti, dict):
        raise ValueError("tool_input is not an object")
    marks = _marks(env, ev)
    says = {"series": H2_SERIES, "result": H2_RESULT, "events": H2_EVENTS}
    ids = {k: v for k, v in ti.items() if isinstance(v, str) and tvnames.OURS.fullmatch(v.strip())}
    # a report field of the call's own is one object with the call's run id; a text is not
    parts = [(k, {**(ids if tvshape.FIELD_NAME.fullmatch(k) else {}), k: v}) for k, v in ti.items()]
    for field, part in [*parts, (", ".join(map(str, ti))[:80], ti)]:  # last: rows spread over the fields
        if got := tvshape.in_call(part, *marks):
            return Result(0, _pre("deny", says[got[0]].format(field=field, line=got[1], fork=_fork_words(env, ev))))
    return Result()


# ---- H3: no TradingView into files ----
def h3_post(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Remembers that a TradingView call in this session returned a series or a report, and that one returned economic
    releases. A quote alone doesn't count."""
    name = ev.get("tool_name", "")
    if is_tv_tool(name, _cfg(_lab(ev, env))):
        tool = tv_tool_name(split_tool(name)[1])
        if tool in TV_SERIES_TOOLS or tool not in guard.READ_ONLY_TOOLS | guard.WRITE_TOOLS:
            asked = {w for s in _symbols(ev.get("tool_input")) for w in tvnames.symbol_words(s)}
            _set_flag(env, ev, now.isoformat(), BARS if tool in TV_BARS_TOOLS else "", asked=asked)
        if tool in TV_ECONOMIC_TOOLS or TV_ECONOMIC_INPUT.search(json.dumps(ev.get("tool_input"), ensure_ascii=False)):
            _set_flag(env, ev, now.isoformat(), ECONOMIC)
    return Result()


def _protected(path: Path, roots: list[Path], home: Path) -> bool:
    for root in roots:
        try:
            rel = path.relative_to(root).parts
        except ValueError:
            continue
        if rel and rel[0] in ("research", "notes"):
            return True
        if rel[:2] == (".claude", "agent-memory"):
            return True
    try:
        rel = path.relative_to(home / ".claude" / "projects").parts
        if len(rel) >= 2 and rel[1] == "memory":
            return True
    except ValueError:
        pass
    return False


def h3_pre(ev: dict, env: dict, now: dt.datetime, home: Path | None = None) -> Result:
    marks = _marks(env, ev)
    if not any(marks):
        return Result()
    cwd = Path(ev.get("cwd") or os.getcwd())
    roots = [Path(r).resolve() for r in {str(cwd), env.get("CLAUDE_PROJECT_DIR") or str(cwd)}]
    lab = _lab(ev, env)
    if lab:
        roots.append(lab.resolve())
    home = Path(home or Path.home()).resolve()
    if any(_protected(p, roots, home) for p in edit_paths(ev)):
        kind, line = tvshape.in_file(_written(ev), *marks, _asked(env, ev)) or (None, "")
        if stop := {"series": H3_SERIES, "trades": H3_TRADES}.get(kind):
            return Result(0, _pre("deny", stop.format(line=line, fork=_fork_words(env, ev))))
        noted = plugin_data(env) / "cache" / "h3-noted" / f"{_session_key(ev)}{'' if kind == 'releases' else f'-{kind}'}.json"
        if kind and not noted.exists():  # each note once per session
            write_json(noted, {"noted_at": now.isoformat()})
            return Result(0, _context("PreToolUse", {"releases": H3_RELEASES, "summary": H3_SUMMARY, "unnamed": H3_UNNAMED}[kind]))
    return Result()


def _written(ev: dict) -> list[str]:
    """The text a write adds: never what it replaces, nor the lines around it."""
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    edits = [e for e in ti.get("edits") or [] if isinstance(e, dict)]
    out = [str(d[k]) for d in (ti, *edits) for k in ("content", "new_string", "new_source") if d.get(k)]
    cmd = ti.get("command")
    if isinstance(cmd, str) and "*** Begin Patch" in cmd:
        out.append("\n".join(line[1:] for line in cmd.splitlines() if line.startswith("+")))
    return out


def h3_fork(ev: dict, env: dict, now: dt.datetime) -> Result:
    """SessionStart `fork`: a copy of another session's conversation under a session id of its own. The input doesn't say
    which session, so the copy starts with every mark of the last MARK_DAYS that a session on this computer holds."""
    since = (now - dt.timedelta(days=MARK_DAYS)).isoformat()
    marks = [(p.stem, read_json(p, {}) or {}) for p in _flag_path(env, ev).parent.glob("*.json")]
    held = [(stem, m.get("set_at", since)) for stem, m in marks]
    asked = {w for _, m in marks if m.get("set_at", since) >= since for w in m.get("asked") or []}
    for kind in KINDS:
        if ours := [at for stem, at in held if at >= since and kind == next((k for k in (BARS, ECONOMIC) if stem.endswith(k)), "")]:
            _set_flag(env, ev, max(ours), kind, fork=True, asked=asked)
    return Result()


# ---- H6: ingest of our own tool results ----
def h6(ev: dict, env: dict, now: dt.datetime) -> Result:
    name = ev.get("tool_name", "")
    if not ingest.is_ours(name):
        return Result()
    lab = _lab(ev, env)
    if not lab:
        return Result()
    try:
        ingest.ingest(lab, name, ev.get("tool_response"))
    except Exception as e:  # fails open; the next ingest appends ingest_failed
        graph.note_ingest_failure(lab, type(e).__name__)
        return Result(0, "", "QuantWright hook h6: the local log missed this run; the server count is unaffected.")
    return Result()


# ---- H8: lab-start digest ----
def _codex_prompt_line(server: str | None, lab: Path, env: dict, home: Path | None = None) -> str | None:
    """One line when Codex isn't set to ask before the TradingView server's tools: there the kit's own hook only notes."""
    import tomllib
    if not server:  # `qwk lab codex-hook install --server` wrote it here
        groups = ((read_json(lab / ".codex" / "hooks.json", {}) or {}).get("hooks") or {}).get("PreToolUse") or []
        server = next((m[1] for g in groups if (m := re.fullmatch(r"\^mcp__(\w[\w-]*)__", str(g.get("matcher"))))), None)
    if not server:
        return None
    codex_home = Path(env.get("CODEX_HOME") or Path(home or env.get("HOME") or Path.home()) / ".codex")
    for f in (codex_home / "config.toml", lab / ".codex" / "config.toml"):
        try:
            servers = tomllib.loads(f.read_text(encoding="utf-8")).get("mcp_servers")
        except (OSError, ValueError):
            continue
        for name, row in (servers.items() if isinstance(servers, dict) else ()):
            if mcp_name(name) == mcp_name(server) and isinstance(row, dict) and row.get("default_tools_approval_mode") == "prompt":
                return None
    return (f"Codex doesn't ask you before TradingView tools. To make it ask, add default_tools_approval_mode = \"prompt\" under "
            f"[mcp_servers.{server}] in ~/.codex/config.toml.")


def h8(ev: dict, env: dict, now: dt.datetime, home: Path | None = None, codex: bool = False) -> Result:
    lab = _lab(ev, env)
    cache = plugin_data(env) / "cache"
    if lab is None:
        start = Path(ev.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
        if any((d / ".quant").is_dir() for d in (start, *start.parents)):
            return Result(0, LAB_MISSING)
        folder = str(Path(ev.get("cwd") or os.getcwd()).resolve())
        key = sha256_hex(folder)
        shown_path = cache / "h8-offered.json"
        shown = read_json(shown_path, []) or []
        if key in shown or ev.get("source") not in (None, "startup"):
            return Result()
        write_json(shown_path, shown + [key])
        return Result(0, f"{OFFER}\n{LOOK_FIRST}")
    cfg = _cfg(lab)
    lines = [f"QuantWright lab (kit {KIT_VERSION}). Local counts are self-reported; only the server's count is one "
             "others can rely on.", LOOK_FIRST, graph.count_line(lab)]
    gdir = lab / EVENTS.parent
    writable = os.access(gdir if gdir.exists() else lab, os.W_OK)
    lines.append("local logging: " + ("on" if writable and cfg.get("local_logging", True) is not False else "off"))
    _, gline = guard.guard_on(lab, home)
    lb = lockbox.status()
    lines.append(gline + (f" · {lb}" if lb and gline.endswith(": on") else ""))
    lines += _locked_data(lab)
    made = cfg.get("kit_version")
    if made and made != KIT_VERSION:
        lines.append(f"This lab was set up by kit {made}; this kit is {KIT_VERSION}. Run /quantwright:init "
                     "($quantwright:init in Codex) to see what changed.")
    snap = cfg.get("tv_tools")
    if snap:
        seen = set(read_json(cache / "tv-tools-seen.json", []) or [])
        if seen - set(snap):
            lines.append(f"TradingView tools changed since {cfg.get('tv_tools_date', 'the snapshot')}; counts may "
                         "be off.")
    _flush(lab)
    lost = graph.missed_ingests(lab)
    if lost:
        lines.append(f"local log missed {lost} run{'s' if lost > 1 else ''}; server count unaffected.")
    kept = graph.kept_tradingview_count(lab)
    if kept:
        lines.append(f"{kept} kept TradingView note{'s' if kept > 1 else ''} (not shown).")
    lines += _errata(lab)
    tv, fr = cfg.get("tv_server"), "firstrate" in _locked_licences(lab, env)
    if codex and (line := _codex_prompt_line(tv, lab, env, home)):
        lines.append(line)
    if (tv or fr) and cfg.get("tv_training_off") != "yes":
        rpath = cache / "h8-reminder.json"
        rem = read_json(rpath, {}) or {}
        key = sha256_hex(str(lab))
        last = rem.get(key)
        if not last or now - parse_iso(last) >= dt.timedelta(days=7):
            rem[key] = now.isoformat()
            write_json(rpath, rem)
            answer = cfg.get("tv_training_off") or "none yet"
            lines += [REMINDER.format(answer=answer)] if tv else []
            lines += [FR_REMINDER.format(answer=answer)] if fr else []
    text = "\n".join(lines)
    return Result(0, text[:2000])


def _locked_licences(lab: Path, env: dict) -> set[str]:
    """The licence rows of the datasets in `.quant/data.lock`: the lock's own `licence_row`, else the catalog's."""
    lock = read_json(lab / ".quant" / "data.lock", {}) or {}
    if not isinstance(lock, dict):
        return set()
    rows = set()
    for ds, e in lock.items():
        e = e if isinstance(e, dict) else {}
        said = [e.get("licence_row")]
        if not said[0]:
            files = [h / "datasets" / str(ds) / f"v{e.get('version')}" / "manifest.json" for h in qwk_homes(env.get("QWK_HOME"), lab)]
            said = [m.get("licence_row") for f in files if isinstance(m := read_json(f, {}), dict)
                    and e.get("data_root") in (None, m.get("data_root"))]
        rows |= {str(row) for row in said if row}
    return rows


def _locked_data(lab: Path, most: int = 5) -> list[str]:
    """Up to 5 dataset lines from `.quant/data.lock` (what `qwk data lock` pinned), then "+N more"."""
    lock = read_json(lab / ".quant" / "data.lock", {}) or {}
    if not isinstance(lock, dict):
        return []
    rows = []
    for ds, e in sorted(lock.items()):
        e = e if isinstance(e, dict) else {}
        what = " ".join(str(e[k]) for k in ("symbol", "bar") if e.get(k))
        root = str(e.get("data_root") or "")[:12]
        rows.append(f"data: {ds}" + (f" · {what}" if what else "") + (f" · v{e['version']}" if e.get("version") else "")
                    + (f" · root {root}" if root else ""))
    if len(rows) > most:
        rows = rows[:most] + [f"+{len(rows) - most} more in .quant/data.lock"]
    return rows


def _errata(lab: Path) -> list[str]:
    """The kit's errata that affect this lab's cards, in the kit's own words. Offline is fine."""
    from .. import errata
    try:
        return [f"{errata.line(er, n)}. Re-run them with `qwk rerun`." for er, n in errata.affecting(lab)][:3]
    except (OSError, ValueError):
        return [errata.OFFLINE]


# ---- H9: TradingView run log ----
def h9(ev: dict, env: dict, now: dt.datetime) -> Result:
    lab = _lab(ev, env)
    src = _tv_run(ev, lab)
    if lab and src:
        _flush(lab)
        graph.append(lab, "version", {"route": "tv-self", "tool": split_tool(ev["tool_name"])[1], "code_hash": sha256_hex(src),
                                      "result": "result not recorded"})
    return Result()


def _tv_run(ev: dict, lab: Path | None) -> str | None:
    """The user's own script, when this call ran it in TradingView."""
    name = ev.get("tool_name", "")
    st = split_tool(name)
    if not st or tv_tool_name(st[1]) not in TV_RUN_TOOLS or not is_tv_tool(name, _cfg(lab)):
        return None
    return _source(ev.get("tool_input") or {})


# ---- what qwk didn't log: it was missing, or it hung ----
def missed(name: str, raw: str, env: dict) -> None:
    """The launchers call this, in their own process, when no qwk ran a hook that logs a result. The next hook that works writes
    each as `ingest_failed`, so "the local log missed N runs" stays true. It goes by the tool's name and never reads a result."""
    ev = json.loads(raw)
    lab = _lab(ev, env)
    tool = ev.get("tool_name", "")
    logs = {"h6": lambda: ingest.is_ours(tool), "h9": lambda: _tv_run(ev, lab), "h13": lambda: tool == "ExitPlanMode"}
    for n in name.split("+"):
        if lab and n in logs and logs[n]():
            graph.note_ingest_failure(lab, f"{n}: no answer from qwk")


def _flush(lab: Path) -> None:
    try:
        graph.flush_ingest_failures(lab)
    except (graph.LogError, OSError, ValueError):  # they stay remembered
        pass


# ---- H10: a code edit is logged ("edited, not run"; not a try), plus at most 3 lint findings ----
def _h10_target(path: Path, lab: Path) -> bool:
    if path.suffix.lower() in (".pine", ".ipynb"):
        return True
    try:
        rel = path.relative_to(lab).parts
    except ValueError:
        return False
    return path.suffix.lower() == ".py" and rel[:2] == ("research", "ideas")


def _lint(path: Path) -> list[str] | None:
    """Findings as 'line N: message', or None when the lint fails or takes over 2 s (then nothing is said)."""
    if path.suffix.lower() not in (".pine", ".py"):
        return []
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("qw_pine_lint", KIT_ROOT / "pine" / "lint.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        t0 = time.monotonic()
        res = mod.lint_text(path.read_text(encoding="utf-8"), "pine" if path.suffix.lower() == ".pine" else "python",
                            mod.load_rules(mod.default_rules_path()))
        if time.monotonic() - t0 > 2 or res.get("status") != "checked":
            return None
        return [f"line {f['line']}: {f['message']}" for f in res["findings"]]
    except Exception:
        return None


def h10(ev: dict, env: dict, now: dt.datetime) -> Result:
    lab = _lab(ev, env)
    if not lab:
        return Result()
    found = []
    for path in edit_paths(ev):
        if _h10_target(path, lab.resolve()) and path.is_file():
            found += _h10_one(lab, path)
    if not found:
        return Result()
    text = "\n".join(found[:3])
    if len(found) > 3:
        text += f"\nand {len(found) - 3} more: run qwk lint"
    return Result(0, _context("PostToolUse", text))


def _h10_one(lab: Path, path: Path) -> list[str]:
    h = sha256_hex(path.read_bytes())
    if not any(e.get("type") == "version" and e.get("content_hash") == h for e in graph.read(lab)):
        try:
            rel = path.relative_to(lab.resolve()).as_posix()
        except ValueError:
            rel = path.name
        graph.append(lab, "version", {"route": "edit", "path": rel, "content_hash": h, "note": "edited, not run"})
    return _lint(path) or []


# ---- H12: the seal guard ----
def _seal_date(lab: Path) -> str | None:
    cfg = _cfg(lab)
    if cfg.get("seal_date"):
        return str(cfg["seal_date"])
    st = read_json(lab / SERVER_STATE, {}) or {}
    rs = st.get("research_state") or {}
    for ho in (st.get("hold_out"), rs.get("hold_out") or rs.get("holdout")):
        if isinstance(ho, dict) and ho.get("from"):
            return str(ho["from"])
    return rs.get("seal_date")


def h12(ev: dict, env: dict, now: dt.datetime, codex: bool = False) -> Result:
    name = ev.get("tool_name", "")
    st = split_tool(name)
    lab = _lab(ev, env)
    if not lab or not st or tv_tool_name(st[1]) not in TV_BACKTEST_TOOLS or not is_tv_tool(name, _cfg(lab)):
        return Result()
    seal = _seal_date(lab)
    if not seal:
        return Result()
    ti = ev.get("tool_input") or {}
    date_to = ti.get("date_to")
    if isinstance(date_to, str) and date_to[:10] < seal[:10]:
        return Result()
    if re.search(r"\bseal_date\s*=\s*input\.time\b", _source(ti) or ""):
        return Result()
    return Result(0, _pre("deny" if codex else "ask", H12_ASK.format(date=seal[:10])))


# ---- tv-codex: the optional blocking hook for Codex (H1, H12 and the unattended check) ----
UNATTENDED = {"bypassPermissions", "dontAsk"}  # Codex `permission_mode` values that never ask a person
UNATTENDED_DENY = ("Blocked: this session runs without approvals ({mode}), so nobody would see a TradingView call "
                   "before it ran. Nothing was sent or counted.")


def tv_codex(ev: dict, env: dict, now: dt.datetime) -> Result:
    """PreToolUse for the user's TradingView server on Codex. Best-effort and deny-only: exit 2 with the reason on
    stderr when the seal guard fails (H12) or the session looks unattended. The daily count is a note (`h1-pre`).
    Never answers allow, and decides nothing for any other tool."""
    if not is_tv_tool(ev.get("tool_name", ""), _cfg(_lab(ev, env))):
        return Result()
    mode = ev.get("permission_mode")
    if mode in UNATTENDED:
        return Result(2, "", UNATTENDED_DENY.format(mode=mode))
    out = h12(ev, env, now, codex=True)[1]
    return Result(2, "", json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]) if out else Result()


# ---- H13: plan mode as pre-registration ----
def h13(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Reads only `tool_response.plan` of ExitPlanMode: the plan the user approved. Hashes it in memory with a
    fresh salt, appends a `register` event, writes the plan text nowhere and sends nothing."""
    if ev.get("tool_name") != "ExitPlanMode":
        return Result()
    resp = ev.get("tool_response")
    plan = resp.get("plan") if isinstance(resp, dict) else None
    lab = _lab(ev, env)
    if not isinstance(plan, str) or not plan.strip() or not lab:
        return Result()
    _flush(lab)
    salt = secrets.token_hex(16)
    e = graph.append(lab, "register", {"by": "plan mode", "salt": salt, "plan_hash": sha256_hex(salt + plan)})
    return Result(0, _context("PostToolUse", PLAN_SAVED.format(seq=e["seq"])))


# ---- H13b: the figures check, a Stop hook ----
def h13b(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Compares the figures the reply declares (observed, derived) with the lab's run record. Only a mismatch blocks, once;
    a figure with no run id or no record is a note; a second stop in the same turn is never blocked."""
    text = figures.reply_text(ev)
    if not text:
        return Result()
    reasons, unchecked, notes = figures.check(text, figures.record(_lab(ev, env)))
    if unchecked:
        notes.append(figures.UNCHECKED.format(items=", ".join(unchecked[:5])))
    if reasons and ev.get("stop_hook_active"):
        notes.append("Figures check (already flagged once this turn; not blocking again): " + " ".join(reasons))
    elif reasons:
        return Result(0, json.dumps({"decision": "block", "reason": " ".join(reasons),
                                     **({"systemMessage": " ".join(notes)} if notes else {})}))
    return Result(0, json.dumps({"systemMessage": " ".join(notes)}) if notes else "")


SHELL_TOOLS = ("Bash", "PowerShell")  # Claude Code's shell tools (PowerShell on Windows); Codex's shell tool is Bash


# ---- the inbox-read hook ----
def _forms(path: Path) -> list[str]:
    p = str(path).replace("\\", "/")
    short = p.replace(str(Path.home()).replace("\\", "/"), "~", 1)
    return [p, short, short.replace("~", "$HOME", 1)]


def _mentions(text: str, path: Path) -> bool:
    """Whether the text names this path: from the root, from the home folder, or from the folder the session is in."""
    t = text.replace("\\", "/")
    if any(f in t for f in _forms(path)):
        return True
    try:
        near = os.path.relpath(path).replace("\\", "/")
    except ValueError:  # another drive (Windows)
        return False
    return bool(re.search(r"(?<![\w./~-])(?:\./)?" + re.escape(near), t))


def _vendor_files(home: Path) -> dict[str, str]:
    """{sha256 of a raw file: vendor} for the datasets whose licence row doesn't let rows into an AI conversation."""
    from ..data import licences
    out: dict[str, str] = {}
    for p in (*home.glob("datasets/*/v*/manifest.json"), *home.glob("tables/*/manifest.json")):
        m = read_json(p, {}) or {}
        row = m.get("licence_row") if isinstance(m, dict) else None
        if not isinstance(row, str) or row == "unknown" or licences.context_ok(row):
            continue
        group = m.get("folder_run")
        files = group.get("files") if isinstance(group, dict) else None
        runs = [m.get("converter"), m.get("recipe_run"), *(files if isinstance(files, list) else [])]
        for r in runs:
            sha = (r.get("raw_sha256") or r.get("sha256")) if isinstance(r, dict) else None
            if sha:
                out[str(sha)] = licences.row(row)["vendor"]
    return out


def _named_vendor(text: str, env: dict, whole: bool, named: list[Path]) -> str | None:
    """The vendor whose raw file this text names, or takes in with a search of qwk's folder (`whole`), or of which one of
    the files `named` is a copy, else None."""
    groups = [qwk_homes(env.get("QWK_HOME"))]
    groups += [] if env.get("QWK_HOME") else [[f] for f in unknown_folders()]  # a copied project still holds the vendor's rows
    return next((v for homes in groups if (v := _vendor_in(homes, text, whole, named))), None)


def _vendor_in(homes: list[Path], text: str, whole: bool, copies: list[Path]) -> str | None:
    dirs = [h / d for h in homes for d in ("inbox", "raw")]
    said = text.replace("\\", "/")
    if not copies and not any(_mentions(said.replace(".qwk/*/", f".qwk/{d.parent.name}/"), d) for d in dirs):  # `*` stands for the folder in the project's .qwk
        return None
    vendors = {sha: vendor for h in homes for sha, vendor in _vendor_files(h).items()}
    if not vendors:
        return None
    sizes = {f.stat().st_size for h in homes for sha in vendors if (f := h / "raw" / sha).is_file()}
    for f in copies:
        if f.stat().st_size in sizes and (sha := file_sha256(f)) in vendors:
            return vendors[sha]
    for d in dirs:
        text = said.replace(".qwk/*/", f".qwk/{d.parent.name}/")
        files = [f for f in d.rglob("*") if f.is_file()] if d.is_dir() else []
        named = [f for f in files if _mentions(text, f)]
        if not named and whole and _mentions(text, d):
            named = files
        for f in named:
            sha = f.name if f.name in vendors else sha256_hex(f.read_bytes()) if f.stat().st_size in sizes else None
            if sha in vendors:
                return vendors[sha]
    return None


def inbox(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Keeps raw rows of a vendor whose licence we don't read as allowing it out of the conversation: in qwk's own folders, and in
    any other place when the file is byte for byte one that was added with that vendor's licence row. Any other file is read as the user likes."""
    tool, ti = ev.get("tool_name", ""), ev.get("tool_input") or {}
    if tool in SHELL_TOOLS:
        texts, cmd = [], str(ti.get("command", ""))
        # Cut outside quotes, and once more at every mark: an apostrophe in a comment opens no quote for the shell.
        for segs in (_segments(cmd), re.split(r"&&|\|\||[;|\n]", cmd)):
            at = Path()
            for seg in segs:
                words = _split(seg)
                if words[:1] == ["cd"] and len(words) == 2:
                    at = at / Path(words[1]).expanduser()
                elif _shows(seg):
                    texts.append((seg, bool(re.search(r"\*|\bgrep\b|\brg\b", seg)), _files_named(words, at)))
    else:
        texts = [(str(ti.get(k) or ""), tool == "Grep", _files_named([str(ti.get(k) or "")], Path())) for k in ("path", "file_path", "notebook_path")]
    for text, whole, named in texts:
        vendor = _named_vendor(text, env, whole, named)
        if vendor:
            return Result(0, _pre("deny", INBOX_BLOCK.format(vendor=vendor)))
    return Result()


# The commands that put a file's rows on the screen. A script that reads the file (a backtest) is not one of them.
VIEWERS = frozenset("cat head tail less more bat sed awk grep egrep rg cut nl od xxd strings sort uniq tac column paste type gc get-content".split())


def _segments(command: str) -> list[str]:
    """The parts of a command line between `;`, `|`, `&&` and line ends that stand outside quotes."""
    out = [""]
    for part in re.findall(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|&&|.""", command, re.S):
        if part in (";", "|", "\n", "&&"):
            out.append("")
        else:
            out[-1] += part
    return out


def _split(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _files_named(words: list[str], at: Path) -> list[Path]:
    """The files these words name, seen from `at`; `*`, `?` and `[…]` as a shell reads them."""
    out = []
    for w in (x for word in words for x in (word, *word.split("<")[1:])):  # `cat<file` too
        if not w or w.startswith("-"):
            continue
        p = at / Path(w).expanduser()
        try:
            out += [f for f in (map(Path, glob.glob(str(p))) if re.search(r"[*?[]", w) and not p.is_file() else (p,)) if f.is_file()]
        except (OSError, ValueError):  # a word that can't be a path, such as a long script
            continue
    return out


def _shows(segment: str) -> bool:
    words = _split(segment)
    while words and ("=" in words[0] and not words[0].startswith("-")):
        words = words[1:]  # env assignments
    return bool(words) and words[0].split("<")[0].rsplit("/", 1)[-1].lower() in VIEWERS


# ---- the reveal hook: commit before reveal ----
REVEAL_CALL = re.compile(r"""(?:\bqwk|quantwright\.cli)["']?\s+learn\s+reveal\s+["']?((?:SIM|DEC)-[A-Za-z0-9_-]+)""", re.I)


def learn_reveal(ev: dict, env: dict, now: dt.datetime) -> Result:
    """PreToolUse on Bash: a note when `qwk learn reveal SIM-…` or `DEC-…` runs before this machine holds a guess for that
    case. Our server decides what a reveal gives; this only says it."""
    if ev.get("tool_name") != "Bash":
        return Result()
    cmd = str((ev.get("tool_input") or {}).get("command", ""))
    for m in REVEAL_CALL.finditer(cmd):
        case = m.group(1)
        if not learn.has_commit(case, env) and not re.search(rf"learn\s+commit\s+[\"']?{case}\b", cmd[:m.start()], re.I):
            return Result(0, _context("PreToolUse", learn.NO_GUESS.format(id=case)))
    return Result()


# ---- a note when the lab's runner is called directly, not through `qwk run` ----
def _nobody_to_ask(ev: dict, env: dict) -> bool:
    return ev.get("permission_mode") in UNATTENDED or str(env.get("CLAUDE_CODE_ENTRYPOINT") or "").startswith("sdk")  # `claude -p` is sdk-cli


def run_note(ev: dict, env: dict, now: dt.datetime, codex: bool = False) -> Result:
    """PreToolUse on a shell call. A command that runs a script over the file of a study's unopened hidden years, where nothing shows that it stops
    before them (hiddenyears.opens): outside `qwk run` it is refused, because nothing would log it, and the reason names the way; through it
    the person is asked, and where nobody can be it goes ahead, logged. Else one note when the command runs the runner named in lab.toml
    (`runner`) other than through `qwk run`."""
    if ev.get("tool_name") not in SHELL_TOOLS:
        return Result()
    lab = _lab(ev, env)
    command, found = str((ev.get("tool_input") or {}).get("command", "")), None
    if any(next((h / "seals").glob("*.json"), None) for h in qwk_homes(lab=lab)):  # numpy loads only where something is hidden
        from .. import hiddenyears
        found = hiddenyears.opens(command, lab)
    if found:
        said = {"study": found["study"], "date": found["date"]}
        if not found["logged"]:
            return Result(0, _pre("deny", OPENS_DENY.format(**said)))
        if not (codex or _nobody_to_ask(ev, env)):
            return Result(0, _pre("ask", OPENS_ASK.format(**said)))
    runner_cmd = str(_cfg(lab).get("runner") or "") if lab else ""
    from .. import runner
    if not runner_cmd or not runner.direct_call(command, runner_cmd):
        return Result()
    return Result(0, _context("PreToolUse", RUN_NOTE.format(runner=runner_cmd)))


def search_cap(ev: dict, env: dict, now: dt.datetime, codex: bool = False) -> Result:
    """PreToolUse on a shell call: a `qwk run` into a study whose cap (`qwk study cap`) is reached asks the person
    (Claude Code). It never blocks: on Codex, which has no ask, and in a session with nobody to ask, it is a note."""
    if ev.get("tool_name") not in SHELL_TOOLS:
        return Result()
    lab = _lab(ev, env)
    if not lab:
        return Result()
    from .. import records, runner
    for study, settings in runner.runs_via_qwk(str((ev.get("tool_input") or {}).get("command", ""))):
        cap = runner.search_cap(study, lab)
        n = records.logged_tries(study, lab)
        if cap is None or settings is not None and n + settings <= cap:
            continue
        said = {"study": study, "n": n, "s": "" if n == 1 else "s", "cap": cap, "reached": "" if n < cap else " reached"}
        many = "" if n >= cap else SEARCH_CAP_UNKNOWN if settings is None else SEARCH_CAP_MANY.format(k=settings)
        if codex or _nobody_to_ask(ev, env):
            return Result(0, _context("PreToolUse", many + SEARCH_CAP_NOTE.format(**said)))
        return Result(0, _pre("ask", many + SEARCH_CAP_ASK.format(**said)))
    return Result()


def run_turn(ev: dict, env: dict, now: dt.datetime) -> Result:
    """Stop: the agent's reply is over, so `qwk run`'s "N versions logged by qwk run since <time>" count starts again."""
    lab = _lab(ev, env)
    if lab and ev.get("hook_event_name", "Stop") == "Stop":
        from .. import runner
        runner.end_turn(lab)
    return Result()


# ---- the SessionStart venv ----
def venv(ev: dict, env: dict, now: dt.datetime) -> Result:
    if ev.get("hook_event_name") != "SessionStart":
        return Result()
    return Result(*plugin_venv.ensure(env))


# ---- dispatch ----
HANDLERS = {
    "h1-pre": h1_pre, "h1-post": h1_post, "h2": h2, "h3-pre": h3_pre, "h3-post": h3_post, "h3-fork": h3_fork,
    "h6": h6, "h8": h8, "h9": h9, "h10": h10, "h12": h12, "h13": h13, "h13b": h13b, "inbox": inbox,
    "learn-reveal": learn_reveal, "venv": venv,
    "run-note": run_note, "run-turn": run_turn, "search-cap": search_cap,
}
CODEX_ONLY = {"tv-codex": tv_codex}  # run by the user's `.codex/hooks.json`, never by the plugin's hooks.json
CODEX_AWARE = {"h1-pre", "h8", "h12", "run-note", "search-cap"}


@contextlib.contextmanager
def in_project(ev: dict, env: dict):
    """Work in the folder the session is in, for as long as a handler runs: the launchers start in the plugin's folder."""
    back = None
    try:
        back = os.getcwd()
        os.chdir(ev.get("cwd") or env.get("CLAUDE_PROJECT_DIR") or back)
    except (OSError, TypeError):  # a folder that is gone: the handler works from where it is
        pass
    try:
        yield
    finally:
        if back:
            os.chdir(back)


def _merge_out(outs: list[str]) -> str:
    """One answer from several handlers' stdout: the strictest permission decision wins (deny over ask), a block
    or a stop wins, reasons and messages are joined, nothing is ever "allow"."""
    docs = []
    for o in outs:
        try:
            d = json.loads(o)
        except ValueError:
            d = None
        if isinstance(d, dict):
            docs.append(d)
    if not docs:
        return "\n".join(o for o in outs if o)
    if len(docs) == 1:
        return json.dumps(docs[0])
    merged: dict = {}
    for d in docs:
        for k, v in d.items():
            if k == "hookSpecificOutput" and isinstance(v, dict):
                cur = merged.setdefault(k, {})
                for hk, hv in v.items():
                    if hk == "permissionDecision":
                        if hv == "deny" or hk not in cur:
                            cur[hk] = hv
                    elif hk in ("permissionDecisionReason", "additionalContext") and hk in cur:
                        cur[hk] = f"{cur[hk]} {hv}"
                    else:
                        cur.setdefault(hk, hv)
            elif k in ("systemMessage", "reason", "stopReason") and k in merged:
                merged[k] = f"{merged[k]} {v}"
            elif k == "continue":
                merged[k] = merged.get(k, True) and v
            else:
                merged.setdefault(k, v)
    return json.dumps(merged)


def _codex_out(out: str) -> str:
    """Codex parses `ask` but does not support it: the hook run fails and the call goes ahead (step 0). So an `ask` is sent
    as a note with the same words, and Codex's own tool approval asks the person; deny and everything else pass unchanged."""
    try:
        doc = json.loads(out)
    except ValueError:
        return out
    hso = doc.get("hookSpecificOutput") if isinstance(doc, dict) else None
    if not isinstance(hso, dict) or hso.get("permissionDecision") != "ask":
        return out
    return _context("PreToolUse", hso.get("additionalContext") or hso.get("permissionDecisionReason", ""))


def run(name: str, raw: str, env: dict | None = None, now: dt.datetime | None = None,
        codex: bool = False) -> Result:
    """One handler, or several joined with `+` (hooks.json starts Python once per event and tool, not once per
    handler). Each part runs as it would alone; a part that crashes fails as its own table row says."""
    if "+" in name:
        parts = [run(n, raw, env, now, codex) for n in name.split("+")]
        code = 2 if any(p[0] == 2 for p in parts) else max(p[0] for p in parts)
        out, err = _merge_out([p[1] for p in parts if p[1]]), "\n".join(p[2] for p in parts if p[2])
        if codex and code == 2 and '"deny"' not in out:  # a part blocked by exit 2: stdout says deny too, not context
            out = _pre("deny", err)
        return Result(code, out, err)
    forget_folders()
    env = dict(os.environ) if env is None else env
    now = now or utcnow()
    try:
        ev = json.loads(raw)
        if not isinstance(ev, dict):
            raise ValueError("hook input is not an object")
        fn = HANDLERS.get(name) or CODEX_ONLY[name]
        with in_project(ev, env):
            res = fn(ev, env, now, codex=codex) if name in CODEX_AWARE else fn(ev, env, now)
        return Result(res[0], _codex_out(res[1]) if codex and res[1] else res[1], res[2]) if codex else res
    except Exception as e:
        return Result(0, "", f"QuantWright hook {name}: couldn't run ({type(e).__name__}); it decided nothing, so "
                             "Claude Code's own rules apply.")
