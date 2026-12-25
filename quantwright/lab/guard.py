# SPDX-License-Identifier: MIT
"""`qwk lab guard install / remove`.

Install writes `permissions.ask` rules for the TradingView server into the lab's `.claude/settings.json`: one for each kind
of tool that creates, changes, stops or deletes something there, and one for backtests. Quotes, lists and other tools that
only read get no rule. It keeps every entry the user has, and records in `lab.toml` what it added so removal takes away
exactly that. It prints TradingView's §27.3 training-off text word for word from the shipped template and writes the user's
answer to `lab.toml` (on this computer only; nothing is sent).

The TradingView server's name comes from the user's MCP config, never a guess.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .common import LAB_TOML, mcp_name, read_lab, set_lab_keys, tv_tool_name, utcnow

from ..kitroot import KIT_ROOT  # noqa: E402
from ..util import shown  # noqa: E402
TRAINING_TEXT = KIT_ROOT / "templates" / "lab" / "tv-training-off.md"
ANSWERS = {"yes": "yes", "not-yet": "not-yet", "no-tradingview": "no-tradingview"}
# TradingView's tools by what its docs say of each (tradingview.com/mcp/docs, read 21 Dec 2026), compared through
# common.tv_tool_name, so the hosted server's `mcp-tv-get-ohlcv` is one of them. A name in neither list is unknown:
# hook h1 asks before it.
READ_ONLY_TOOLS = frozenset("""list_watchlists get_watchlist get_ohlcv get_economic_data get_economic_symbols search_symbols
get_symbol_data get_symbol_data_batch run_screener get_screener_columns get_technicals_rating get_news get_news_story
get_documents get_document_view get_economic_calendar list_alerts get_alerts get_alerts_log search_pine_scripts
get_pine_script_info get_pine_script_source validate_pine_script run_pine_indicator run_pine_backtest list_paper_accounts
list_paper_positions list_paper_orders list_paper_trades get_paper_account_summary""".split())
WRITE_TOOLS = frozenset("""get_active_watchlist create_watchlist delete_watchlist update_watchlist add_to_watchlist
remove_from_watchlist create_alert update_alert delete_alert stop_alerts restart_alerts create_pine_script update_pine_script
initiate_paper_account create_paper_account place_paper_order modify_paper_order cancel_paper_orders close_paper_positions
update_paper_position_brackets""".split())
# The rules, as patterns on the tool's name (Claude Code's ask rules take them): both forms of every name above match, and
# a new tool of the same kind does too.
ASK_PATTERNS = ("*create*", "*update*", "*delete*", "*add*to*", "*remove*from*", "*place*", "*modify*", "*cancel*", "*close*",
                "*stop*", "*restart*", "*initiate*", "*active*watchlist*")
BACKTEST_PATTERN = "*backtest*"
ASKS = "before a TradingView call that changes something there, and before a backtest. Quotes, lists and charts go ahead"

NO_LAB = ("No lab here: type /quantwright:init in Claude Code ($quantwright:init in Codex) first. Nothing was "
          "written.")
# A claude.ai connector is in no config file the kit can read; in the CLI its tools are `mcp__claude_ai_<name>__...`
# (TradingView's Connectors-directory entry is "TradingView"), so the user names it and the rule covers those tools.
CONNECTOR = "claude_ai_TradingView"
NO_TV = ("No TradingView MCP server found. The TradingView rule wasn't written; run init again after you add one. "
         f"Connected TradingView through Claude's Connectors? Run `qwk lab guard install --server {CONNECTOR}`.")


class GuardError(Exception):
    def __init__(self, text: str, code: int = 1):
        super().__init__(text)
        self.text, self.code = text, code


def mcp_servers(lab: Path, home: Path | None = None) -> dict[str, dict]:
    """Every MCP server the user's Claude Code config names for this folder: project `.mcp.json`, and the
    user and local scopes in `~/.claude.json`."""
    home = Path(home or Path.home())
    found: dict[str, dict] = {}
    for path, pick in ((lab / ".mcp.json", lambda d: d.get("mcpServers")),
                       (home / ".claude.json", lambda d: d.get("mcpServers")),
                       (home / ".claude.json",
                        lambda d: ((d.get("projects") or {}).get(str(lab.resolve())) or {}).get("mcpServers"))):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # missing, or unreadable here (a sandbox): read as no server (SKP-F5)
            continue
        servers = pick(doc) if isinstance(doc, dict) else None
        if isinstance(servers, dict):
            for name, cfg in servers.items():
                found.setdefault(name, cfg if isinstance(cfg, dict) else {})
    return found


def looks_like_tradingview(name: str, cfg: dict) -> bool:
    return bool(re.search(r"trading[\s_-]*view", name + " " + json.dumps(cfg), re.I))


def pick_server(servers: dict[str, dict], named: str | None) -> str | None:
    """The TradingView server's name, or None when the config has none. Raises GuardError when the name the
    user gave matches no server, or when more than one looks like TradingView."""
    names = sorted(servers)
    if named:
        for n in names:
            if n == named or mcp_name(n) == mcp_name(named):
                return n
        if mcp_name(named).lower().startswith("claude_ai_") and looks_like_tradingview(named, {}):
            return mcp_name(named)  # a claude.ai connector: in no config file, named by the user
        raise GuardError("The TradingView rule matches no tool. Servers found: "
                         f"{', '.join(names) or 'none'}. Which is TradingView?")
    tv = [n for n in names if looks_like_tradingview(n, servers[n])]
    if len(tv) > 1:
        raise GuardError(f"More than one server looks like TradingView: {', '.join(tv)}. Which is TradingView? "
                         "Run again with --server <name>. Nothing was written.")
    return tv[0] if tv else None


def rule_for(server: str) -> str:
    """The one rule older kits wrote: it asks before every TradingView call, quotes too."""
    return f"mcp__{mcp_name(server)}__*"


def rules_for(server: str, tools: list[str] = (), optout: bool = False) -> list[str]:
    """The ask rules: every kind of tool that changes something, backtests unless opted out, and any tool named in `tools`
    that the kit doesn't know."""
    at = f"mcp__{mcp_name(server)}__"
    new = [t for t in sorted(set(tools)) if tv_tool_name(t) not in READ_ONLY_TOOLS | WRITE_TOOLS]
    return [at + p for p in (*ASK_PATTERNS, *([] if optout else [BACKTEST_PATTERN]), *new)]


def _ours(cfg: dict) -> list[str]:
    """The rules this lab's guard wrote, as lab.toml records them."""
    return [r for r in (cfg.get("guard_rule"), *str(cfg.get("guard_optout_rules", "")).split(",")) if r]


def _settings_path(lab: Path) -> Path:
    return lab / ".claude" / "settings.json"


def _load_settings(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        raise GuardError(f"Can't write to {shown(path)}: it isn't valid JSON. Nothing was written.")
    if not isinstance(doc, dict):
        raise GuardError(f"Can't write to {shown(path)}: it isn't a JSON object. Nothing was written.")
    return doc


def _dump(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def training_text() -> str:
    return TRAINING_TEXT.read_text(encoding="utf-8").strip()


def write_lab_file(lab: Path) -> tuple[int, str]:
    """Write `.quant/lab.toml` from the template with the kit version, if it is not there yet."""
    from .. import __version__
    lab = Path(lab).resolve()
    path = lab / LAB_TOML
    if path.is_file():
        return 0, f"{LAB_TOML} is already here. Nothing was changed."
    text = (KIT_ROOT / "templates" / "lab" / "lab.toml.template").read_text(encoding="utf-8")
    text = text.replace('kit_version = ""', f'kit_version = "{__version__}"', 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return 0, f"Wrote {LAB_TOML}."


def install(lab: Path, server: str | None = None, training_off: str | None = None,
            tools: list[str] | None = None, home: Path | None = None,
            ask_optout: bool | None = None) -> tuple[int, str]:
    """Returns (exit code, text). Exit 0 done or nothing to do, 1 a question for the user."""
    lab = Path(lab).resolve()
    if not (lab / LAB_TOML).is_file():
        return 1, NO_LAB
    if training_off is not None and training_off not in ANSWERS:
        return 1, f"--training-off takes yes, not-yet or no-tradingview, not {training_off!r}. Nothing was written."
    cfg = read_lab(lab)
    servers, saved = mcp_servers(lab, home), cfg.get("tv_server") or None
    try:  # the lab's own server when none is named: a claude.ai connector is in no config file, so its name is only there
        name = pick_server(servers, server or (saved if saved in servers else None)) or saved
    except GuardError as e:
        return e.code, e.text
    answer = {}
    if training_off is not None and cfg.get("tv_training_off") != training_off:
        answer = {"tv_training_off": training_off, "tv_training_off_date": utcnow().date().isoformat()}
    saved_answer = f"Your answer ({training_off}) is saved in .quant/lab.toml on this computer only."
    if name is None:  # the reminder for another vendor's data asks the same question
        if training_off is None:
            return 0, NO_TV
        try:
            set_lab_keys(lab, answer)
        except OSError as e:
            return 1, f"Can't write to {shown(lab / LAB_TOML)}: {e.strerror or e}."
        return 0, f"{saved_answer}\n{NO_TV}"
    out = []
    spath = _settings_path(lab)
    try:
        doc = _load_settings(spath)
    except GuardError as e:
        return e.code, e.text
    created = []
    if doc is None:
        doc, created = {}, ["file"]
    perms = doc.get("permissions")
    if perms is None:
        perms = doc["permissions"] = {}
        created.append("permissions")
    if not isinstance(perms, dict):
        return 1, f"Can't write to {spath}: `permissions` isn't an object. Nothing was written."
    ask = perms.get("ask")
    if ask is None:
        ask = perms["ask"] = []
        created.append("ask")
    if not isinstance(ask, list):
        return 1, f"Can't write to {spath}: `permissions.ask` isn't a list. Nothing was written."
    # The opt-out: a permission "ask" rule beats the user's own allow rule, so backtests lose theirs.
    optout = (cfg.get("tv_ask_optout") == "readonly") if ask_optout is None else bool(ask_optout)
    want = rules_for(name, tools or cfg.get("tv_tools") or [], optout)
    kit_made = bool(cfg.get("guard_added"))
    keys: dict = {"tv_server": name, "guard_rule": "", "guard_rules": want}
    removed = [r for r in {*_ours(cfg), *(cfg.get("guard_rules") or [])} if kit_made and r in ask and r not in want]
    for r in removed:
        ask.remove(r)
    theirs = rule_for(name) in ask  # the user's own rule, which asks before every call: nothing to add
    added = [] if theirs else [r for r in want if r not in ask]
    says = ("before a TradingView call that changes something there. Quotes, lists, charts and backtests follow your own rules"
            if optout else ASKS)
    if not added and not removed:
        out.append(f"Guard: already on. Claude Code asks {says}.")
    else:
        ask.extend(added)
        try:
            _dump(spath, doc)
        except OSError as e:
            return 1, f"Can't write to {spath}: {e.strerror or e}. Nothing was written."
        if added:
            keys["guard_added"] = True
            keys["guard_created"] = ",".join(created) if not kit_made else cfg.get("guard_created", "")
        out.append(f"Guard: on. Claude Code asks {says}. The rules are in .claude/settings.json."
                   + (" A session that asks nobody (-p, dontAsk) still runs no TradingView call." if optout else ""))
    keys["guard_optout_rules"] = ""
    keys["tv_ask_optout"] = "readonly" if optout else ""
    if tools:
        snap = sorted(set(tools))
        if cfg.get("tv_tools") != snap:
            keys["tv_tools"] = snap
            keys["tv_tools_date"] = utcnow().date().isoformat()
    if training_off is not None:
        keys |= answer
        out.append(saved_answer)
    elif cfg.get("tv_training_off") != "yes":
        out += ["", training_text(), "",
                "Answer with: qwk lab guard install --training-off yes | not-yet | no-tradingview"]
    try:
        set_lab_keys(lab, keys)
    except OSError as e:
        return 1, f"Can't write to {shown(lab / LAB_TOML)}: {e.strerror or e}."
    return 0, "\n".join(out)


def remove(lab: Path) -> tuple[int, str]:
    """Take away exactly what install added: our rule, and the keys or file it created if now empty."""
    lab = Path(lab).resolve()
    if not (lab / LAB_TOML).is_file():
        return 1, NO_LAB
    cfg = read_lab(lab)
    rules = [*(cfg.get("guard_rules") or []), *_ours(cfg)]
    spath = _settings_path(lab)
    if not rules or not cfg.get("guard_added"):
        set_lab_keys(lab, {"guard_rule": "", "guard_rules": [], "guard_added": False, "guard_created": ""})
        return 0, "Guard: nothing to remove (the rule wasn't added by the kit)."
    try:
        doc = _load_settings(spath)
    except GuardError as e:
        return e.code, e.text
    created = set(filter(None, str(cfg.get("guard_created", "")).split(",")))
    msg = "Guard: removed its TradingView rules from .claude/settings.json."
    if doc is not None:
        ask = (doc.get("permissions") or {}).get("ask")
        if isinstance(ask, list) and any(r in ask for r in rules):
            for r in rules:
                if r in ask:
                    ask.remove(r)
            if not ask and "ask" in created:
                del doc["permissions"]["ask"]
            if not doc.get("permissions") and "permissions" in created:
                del doc["permissions"]
            if not doc and "file" in created:
                spath.unlink()
            else:
                _dump(spath, doc)
        else:
            msg = "Guard: the rules were already gone from .claude/settings.json."
    set_lab_keys(lab, {"guard_rule": "", "guard_rules": [], "guard_added": False, "guard_created": "", "guard_optout_rules": "",
                       "tv_ask_optout": ""})
    return 0, msg


OLD_RULE = ("TradingView guard: on, from an older kit: it asks before every call, quotes too. `qwk lab guard install` makes it "
            "ask only before a call that changes something, and before a backtest")


def guard_on(lab: Path, home: Path | None = None) -> tuple[bool, str]:
    """(on, the H8 and card line). On when any settings file in scope asks for the lab's TradingView rules."""
    cfg = read_lab(lab)
    server = cfg.get("tv_server") or ""
    if not server:
        return False, "TradingView guard: no TradingView server in this lab"
    rules = cfg.get("guard_rules") or [r for r in _ours(cfg) if r != rule_for(server)]
    home = Path(home or Path.home())
    for p in (lab / ".claude" / "settings.json", lab / ".claude" / "settings.local.json",
              home / ".claude" / "settings.json"):
        try:
            ask = ((json.loads(p.read_text(encoding="utf-8")).get("permissions") or {}).get("ask")) or []
        except (FileNotFoundError, ValueError, AttributeError):
            continue
        if rules and all(r in ask for r in rules):
            return True, "TradingView guard: on"
        if rule_for(server) in ask:
            return True, OLD_RULE if cfg.get("guard_added") and cfg.get("guard_rule") else "TradingView guard: on"
    return False, "TradingView guard: off (the ask rules were removed)"


# ---- `qwk doctor`: the TradingView tool names the kit keeps, and any Pine run tool no guard sees ----
NAMES_NONE = ("TradingView tool names: no list on this computer yet. The kit keeps one after the first TradingView call "
              "that runs in a lab, or from `qwk lab guard install --tools <names>`.")
PINE_RUN = re.compile(r"pine.*(run|backtest|validate|indicator)|(run|backtest|validate|indicator).*pine", re.I)


def tool_names_line(lab=None, env: dict | None = None) -> str | None:
    """One plain line for `qwk doctor`, or None when no lab here names a TradingView server and no call was seen.
    Reads lab.toml's `tv_tools` snapshot and the names of TradingView calls the hooks saw run (never a network call),
    then names any Pine run, backtest, validate or indicator tool that none of the kit's checks matches."""
    from .common import find_lab, plugin_data, read_json
    root = find_lab(lab or os.getcwd())
    cfg = read_lab(root) if root else {}
    snap = [str(t) for t in (cfg.get("tv_tools") or [])]
    seen = read_json(plugin_data(env) / "cache" / "tv-tools-seen.json", []) or []
    names = sorted(set(snap) | {str(t) for t in seen if isinstance(t, str)})
    if not names:
        return NAMES_NONE if cfg.get("tv_server") else None
    src = [f"lab.toml, {cfg.get('tv_tools_date') or 'undated'}"] if snap else []
    src += ["calls seen on this computer"] if seen else []
    pine = [n for n in names if "pine" in n.lower()]
    loose = [n for n in pine if PINE_RUN.search(n) and tv_tool_name(n) not in READ_ONLY_TOOLS]
    text = (f"TradingView tool names ({'; '.join(src)}): {len(names)} tools; the Pine ones are "
            f"{', '.join(pine) or 'none'}. ")
    if loose:
        return text + "; ".join(f"{n} matches no guard" for n in loose) + (
            ", so the hidden-years ask and the version log don't see it. A kit update can fix that.")
    return text + "The Pine run, backtest, validate and indicator tools match the kit's guards."


# ---- `qwk lab read-limit`: keep the agent's file reads inside the lab (offered by init, written only on a yes) ----
READ_LIMIT_KEY = "blockReadsOutsideWorkingDirectories"  # a `permissions` key in Claude Code's settings (2.1.345)
READ_LIMIT_OFFER = ("Optional, default no: keep the agent's file reads inside this folder (Claude Code's "
                    f"permissions.{READ_LIMIT_KEY} in .claude/settings.json; add another folder with /add-dir).")


def read_limit(lab: Path) -> tuple[int, str]:
    """Writes `permissions.blockReadsOutsideWorkingDirectories: true` into the lab's `.claude/settings.json`, keeping every
    other entry. A value the user already set is left alone. Exit 0 written or left alone, 1 nothing written."""
    lab = Path(lab).resolve()
    if not (lab / LAB_TOML).is_file():
        return 1, NO_LAB
    path = _settings_path(lab)
    try:
        doc = _load_settings(path) or {}
    except GuardError as e:
        return e.code, e.text
    perms = doc.setdefault("permissions", {})
    if not isinstance(perms, dict):
        return 1, f"Can't write to {shown(path)}: `permissions` isn't an object. Nothing was written."
    if READ_LIMIT_KEY in perms:
        return 0, (f"Left alone: .claude/settings.json already sets permissions.{READ_LIMIT_KEY} "
                   f"({json.dumps(perms[READ_LIMIT_KEY])}).")
    perms[READ_LIMIT_KEY] = True
    try:
        _dump(path, doc)
    except OSError as e:
        return 1, f"Can't write to {shown(path)}: {e.strerror or e}. Nothing was written."
    return 0, (f"Wrote permissions.{READ_LIMIT_KEY} to .claude/settings.json: in Claude Code, the agent's file reads "
               "stay inside this folder. Add another folder with /add-dir; delete the line to undo.")
