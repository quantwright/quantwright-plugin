"""The reference assembly of the Lens: a pasted Pine strategy in, the same text plus the Lens block out.

`qwk pine render` and the browser Lens must produce exactly what `render()` produces.
The user's text is kept byte for byte; the Lens block is appended below it.
Deterministic: no clock, no network, no randomness. `options["today"]` dates the presets.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re
from pathlib import Path

LENS_VERSION = "1"
TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "template" / "lens-block.pine"

# The user-facing texts, word for word.
MSG_NOT_STRATEGY = "This is an indicator, not a strategy (no strategy() call). The Lens needs a strategy; nothing was changed."
MSG_NO_VERSION = "This doesn't look like Pine v5 or v6 (no //@version line). Nothing was changed."
MSG_WRAPPED = "This script already has a Lens block (version {v}). Paste the strategy without it, or keep the one you have."
MSG_OTHER_AUTHOR = ("This script names another author. The Lens is added for your own private use; if you publish the "
                    "result, that author's licence and TradingView's House Rules apply.")
MSG_PRESET_MISSING = "No dated rules for {firm}. Type your firm's rules; verify them with your firm."
MSG_PRESET_OLD = "These rules are older than 30 days and are not used. Type them, or wait for the next check."
UNVERIFIED = "unverified on TradingView"
VERIFIED = "compiled on TradingView (lens_verified record)"

PREMIUM_PLANS = {"premium", "ultimate"}
PLANS = {"free", "basic", "essential", "plus", "premium", "ultimate", "unknown"}

_VERSION_RE = re.compile(r"^[ \t]*//[ \t]*@version[ \t]*=[ \t]*(\d+)", re.M)
_WRAPPED_RE = re.compile(r"lens-block v(\d+)")
_AUTHOR_RE = re.compile(r"©|\(c\)|copyright|@author|licen[cs]e|spdx-license-identifier|mozilla public", re.I)
_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_FILL_KEYS = ["process_orders_on_close", "calc_on_every_tick", "calc_on_order_fills", "use_bar_magnifier",
              "calc_on_every_history_tick", "fill_orders_on_standard_ohlc"]
_FILL_NAMES = {"use_bar_magnifier": "Bar detalization (use_bar_magnifier)"}
_ENTRY_CALLS = ("strategy.entry(", "strategy.order(")
_EXIT_CALLS = ("strategy.close(", "strategy.exit(", "strategy.close_all(")
_RESERVED = {"seal_date", "tries_declared", "prop_dd", "prop_trailing", "prop_lock", "prop_day_boundary",
             "prop_day_tz", "prop_eligibility", "prop_use_preset", "lens_lite"}


class RenderError(ValueError):
    """Bad options from the caller (a programming error, never a user-facing state)."""


def code_hash(pasted: str) -> str:
    """SHA-256 of the strategy as pasted, before the Lens (UTF-8, LF line endings)."""
    return hashlib.sha256(pasted.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def template_text() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def strip_comments(src: str) -> list[str]:
    """Each line with its `//` comment removed (strings are respected)."""
    out = []
    for line in src.replace("\r\n", "\n").split("\n"):
        res, quote, i = [], None, 0
        while i < len(line):
            ch = line[i]
            if quote:
                res.append(ch)
                if ch == "\\" and i + 1 < len(line):
                    res.append(line[i + 1])
                    i += 1
                elif ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
                res.append(ch)
            elif line.startswith("//", i):
                break
            else:
                res.append(ch)
            i += 1
        out.append("".join(res).rstrip())
    return out


def _call_args(code: str, start: int) -> str:
    """The text between the parentheses of the call whose `(` is at `start`."""
    depth, i, quote = 0, start, None
    while i < len(code):
        ch = code[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return code[start + 1:i]
        i += 1
    return code[start + 1:]


def _split_args(args: str) -> dict[str, str]:
    parts, depth, cur, quote = [], 0, [], None
    for ch in args:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    named = {}
    for p in parts:
        m = re.match(r"\s*(" + _IDENT + r")\s*=(?!=)\s*(.*?)\s*$", p, re.S)
        if m:
            named[m.group(1)] = " ".join(m.group(2).split())
    return named


def _pine_str(s: str) -> str:
    """Text made safe inside a Pine double-quoted string."""
    return " ".join(str(s).split()).replace("\\", "\\\\").replace('"', "'")


def _ts(day: str | None) -> str:
    if not day:
        return "0"
    d = _dt.date.fromisoformat(day)
    return str((d - _dt.date(1970, 1, 1)).days * 86400000)


def _top_level_assigned(lines: list[str]) -> set[str]:
    names = set()
    pat = re.compile(r"^(?:var\s+|varip\s+)?(?:(?:float|int|bool|string|color)\s+)?(" + _IDENT + r")\s*:?=(?!=)")
    for ln in lines:
        m = pat.match(ln)
        if m:
            names.add(m.group(1))
    return names


def scan(pasted: str) -> dict:
    """Static facts the Lens can't read at run time: declared fills, slippage, margin, risk halts,
    named conditions, and the stop/target levels of `strategy.exit` calls."""
    lines = strip_comments(pasted)
    code = "\n".join(lines)
    facts: dict = {"fills": {}, "slippage": None, "margin": {}, "risk": [], "conditions": [], "amb_pairs": [],
                   "amb_unreadable": False}
    m = re.search(r"^strategy\s*\(", code, re.M)
    if m:
        args = _split_args(_call_args(code, m.end() - 1))
        facts["fills"] = {k: args[k] for k in _FILL_KEYS if k in args}
        facts["slippage"] = args.get("slippage")
        facts["margin"] = {k: args[k] for k in ("margin_long", "margin_short") if k in args}
    facts["risk"] = sorted(set(re.findall(r"strategy\.risk\.(" + _IDENT + r")\s*\(", code)))
    assigned = _top_level_assigned(lines) - _RESERVED
    # named conditions: a column-0 `if <name>` whose block places or closes an order
    seen = set()
    for i, ln in enumerate(lines):
        cm = re.match(r"^if\s+(" + _IDENT + r")\s*$", ln)
        if not cm or cm.group(1) not in assigned:
            continue
        block = []
        for nxt in lines[i + 1:]:
            if nxt.strip() == "":
                continue
            if not nxt.startswith((" ", "\t")):
                break
            block.append(nxt)
        body = "\n".join(block)
        kind = "entry" if any(c in body for c in _ENTRY_CALLS) else "exit" if any(c in body for c in _EXIT_CALLS) else None
        if kind and (cm.group(1), kind) not in seen:
            seen.add((cm.group(1), kind))
            facts["conditions"].append({"name": cm.group(1), "kind": kind})
    # strategy.exit calls with both a stop and a limit
    for em in re.finditer(r"strategy\.exit\s*\(", code):
        args = _split_args(_call_args(code, em.end() - 1))
        if "stop" in args and "limit" in args:
            sl, tp = args["stop"], args["limit"]
            if re.fullmatch(_IDENT, sl) and re.fullmatch(_IDENT, tp) and sl in assigned and tp in assigned:
                if (sl, tp) not in facts["amb_pairs"]:
                    facts["amb_pairs"].append((sl, tp))
            else:
                facts["amb_unreadable"] = True
    return facts


def _fills_text(f: dict) -> str:
    if not f["fills"]:
        return "all fill settings default, as declared (the Properties tab can change them)"
    parts = [f"{_FILL_NAMES.get(k, k)} = {v}" for k, v in f["fills"].items()]
    return "declared: " + "; ".join(parts) + "; others default (the Properties tab can change them)"


def _preset_fields(opts: dict) -> dict:
    today = _dt.date.fromisoformat(opts.get("today") or "1970-01-01")
    p = opts.get("preset")
    fields = {"PRESET_USABLE": "false", "PRESET_LABEL": "none", "PRESET_TEXT": "", "PRESET_AMBER": "false",
              "PRESET_NOTE": "", "PRESET_DD": "0.0", "PRESET_TRAILING": "eod", "PRESET_LOCK": "0.0",
              "PRESET_BOUNDARY": "", "PRESET_TZ": "UTC", "PRESET_MIN_DAYS": "0"}
    if p is None:
        if opts.get("prop_firm"):
            fields["PRESET_NOTE"] = MSG_PRESET_MISSING.format(firm=_pine_str(opts["prop_firm"]))
        return fields
    need = ["firm", "account", "rule_version", "checked_on", "trailing", "drawdown"]
    missing = [k for k in need if p.get(k) in (None, "")]
    if missing:
        raise RenderError(f"preset is missing {missing}")
    if p["trailing"] not in ("eod", "intraday"):
        raise RenderError("preset trailing must be eod or intraday")
    boundary = p.get("day_boundary") or ""
    if boundary and not re.fullmatch(r"\d\d:\d\d", boundary):
        raise RenderError("preset day_boundary must be HH:MM")
    checked = _dt.date.fromisoformat(p["checked_on"])
    age = (today - checked).days
    if age > 30:
        fields["PRESET_NOTE"] = MSG_PRESET_OLD
        return fields
    firm, acct = _pine_str(p["firm"]), _pine_str(p["account"])
    fields.update({
        "PRESET_USABLE": "true",
        "PRESET_LABEL": f"{firm} {acct}, rules as of {checked.isoformat()}",
        "PRESET_TEXT": f"{firm} {acct}, rule_version {_pine_str(p['rule_version'])}, checked_on {checked.isoformat()}: "
                       f"rules as of {checked.isoformat()}; verify with your firm",
        "PRESET_AMBER": "true" if age > 14 else "false",
        "PRESET_DD": repr(float(p["drawdown"])),
        "PRESET_TRAILING": p["trailing"],
        "PRESET_LOCK": repr(float(p.get("lock") or 0.0)),
        "PRESET_BOUNDARY": boundary,
        "PRESET_TZ": _pine_str(p.get("day_boundary_tz") or "UTC"),
        "PRESET_MIN_DAYS": str(int(p.get("min_trading_days") or 0)),
    })
    return fields


def block_for(pasted: str, opts: dict) -> str:
    """The Lens block for this strategy and these options (the template with its slots filled)."""
    f = scan(pasted)
    plan = opts.get("tv_plan", "unknown")
    if plan not in PLANS:
        raise RenderError(f"unknown tv_plan {plan}")
    tries = opts.get("tries_declared")
    if tries is not None and (not isinstance(tries, int) or isinstance(tries, bool) or tries < 1):
        raise RenderError("tries_declared must be a whole number of 1 or more")
    pin = {"session": "RTH", "adjustment": "none", "backadjustment": True, "settlement_as_close": True}
    pin.update(opts.get("pinning") or {})
    if pin["session"] not in ("RTH", "ETH") or pin["adjustment"] not in ("none", "splits", "dividends"):
        raise RenderError("pinning session must be RTH or ETH; adjustment none, splits or dividends")
    onoff = lambda b: "on" if b else "off"  # noqa: E731
    slots = {
        "LENS_VERSION": LENS_VERSION,
        "VERIFIED_LINE": VERIFIED if opts.get("lens_verified") else UNVERIFIED,
        "SEAL_FROM_TS": _ts(opts.get("seal_from")),
        "SEAL_TO_TS": _ts(opts.get("seal_to")),
        "SEAL_CONFIRM": "false" if opts.get("seal_from") else "true",
        "TRIES_DECLARED": str(tries or 0),
        "PLAN_PREMIUM": "true" if plan in PREMIUM_PLANS else "false",
        "FILLS_TEXT": _pine_str(_fills_text(f)),
        "RISK_TEXT": _pine_str(", ".join("strategy.risk." + r for r in f["risk"]) + " (found in the script)"
                               if f["risk"] else "none found in the script"),
        "MARGIN_TEXT": _pine_str(", ".join(f"{k} = {v}" for k, v in f["margin"].items()) + " (declared)"
                                 if f["margin"] else "default (the Properties tab can change it)"),
        "SLIPPAGE_TEXT": _pine_str(f"{f['slippage']} ticks (declared; the Properties tab can change it)"
                                   if f["slippage"] is not None else "0 ticks (default; the Properties tab can change it)"),
        "AMB_TEXT": "assumed fills: not checked (exit levels not readable)" if f["amb_unreadable"] else "",
        "PIN_TEXT": f"data: back-adjusted {onoff(pin['backadjustment'])}, settlement close "
                    f"{onoff(pin['settlement_as_close'])}, {pin['session']}",
        "PIN_SESSION": "session.regular" if pin["session"] == "RTH" else "session.extended",
        "PIN_ADJUSTMENT": "adjustment." + pin["adjustment"],
        "PIN_BACKADJUSTMENT": "backadjustment." + onoff(pin["backadjustment"]),
        "PIN_SETTLEMENT": "settlement_as_close." + onoff(pin["settlement_as_close"]),
    }
    slots.update(_preset_fields(opts))
    fire_c, fire_r = [], []
    for i, c in enumerate(f["conditions"]):
        fire_c += [f"var int lens_fire_{i} = 0", f"if lens_in_window and {c['name']}", f"    lens_fire_{i} += 1"]
        fire_r += [f"    if lens_nbars > 0 and lens_fire_{i} == 0",
                   f'        row := lens_cell(row, "never fired", "{c["kind"]} condition {c["name"]} never true over '
                   f'the test window", ca)']
    slots["FIRE_COUNTERS"] = "\n".join(fire_c) if fire_c else "// (no named conditions found)"
    slots["FIRE_ROWS"] = "\n".join(fire_r) if fire_r else "    // (no named conditions found)"
    amb = [f"lens_amb_hit := lens_amb_hit or (not na({s}[1]) and not na({t}[1]) and low <= math.min({s}[1], {t}[1]) "
           f"and high >= math.max({s}[1], {t}[1]))" for s, t in f["amb_pairs"]]
    slots["AMB_CHECKS"] = "\n".join(amb) if amb else "// (no strategy.exit with a readable stop and limit)"
    text = template_text()
    for k, v in slots.items():
        text = text.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z0-9_]+\}\}", text)
    if left:
        raise RenderError(f"template slots left unfilled: {sorted(set(left))}")
    return text


def render(pasted: str, opts: dict | None = None) -> dict:
    """{status: ok|refused, text, message, notice, code_hash}. A refusal leaves the user's script unchanged."""
    opts = opts or {}
    lines = strip_comments(pasted)
    code = "\n".join(lines)
    vm = _VERSION_RE.search(pasted)
    result = {"status": "refused", "text": pasted, "message": None, "notice": None, "code_hash": code_hash(pasted)}
    if not vm or int(vm.group(1)) not in (5, 6):
        result["message"] = MSG_NO_VERSION
        return result
    wm = _WRAPPED_RE.search(pasted)
    if wm:
        result["message"] = MSG_WRAPPED.format(v=wm.group(1))
        return result
    if not re.search(r"^strategy\s*\(", code, re.M):
        result["message"] = MSG_NOT_STRATEGY
        return result
    comments = [ln for ln in pasted.replace("\r\n", "\n").split("\n") if ln.lstrip().startswith("//")]
    if any(_AUTHOR_RE.search(c) for c in comments):
        result["notice"] = MSG_OTHER_AUTHOR
    sep = "" if pasted.endswith("\n") else "\n"
    result.update(status="ok", text=pasted + sep + "\n" + block_for(pasted, opts))
    return result
