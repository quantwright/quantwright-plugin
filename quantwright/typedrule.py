# SPDX-License-Identifier: MIT
"""The typed rule definition, schema `qw.rule/1`: its validator, canonical bytes and hashes.

The Python twin of the app's `lib/builder/typedRule.ts` and `typedRuleHash.ts`. For the same definition both give the
same canonical bytes, the same two hashes and the same field errors (path and words); the shared vectors are in
`vectors/qw-rule-1/vectors.json`, and the app checks its TypeScript against a copy of that file.

  canonical      = sorted keys, ',' and ':' separators, no whitespace, printable-ASCII strings only at the leaves
  structure_hash = SHA-256(canonical({kind: "structure", schema, param_types: {name: t}, indicators, rules}))
  params_hash    = SHA-256(canonical({kind: "params", schema, params}))

Numbers are typed strings, {"t": "int" | "float", "v": "<plain decimal>"}, never JSON numbers. `meta` and `costs` are in
neither hash. The typed hashes are never a draw key: a run counts by the code it runs. Nothing here reads a file, the
network or the clock.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from decimal import Decimal
from typing import Any

from .util import plain_name

SCHEMA = "qw.rule/1"
SCHEMA_V0 = "qw.rule/0"

CMP_OPS = ("gt", "ge", "lt", "le", "eq")
ARITH_OPS = ("add", "sub", "mul", "div")

# Every indicator function, as the app's INDICATOR_FNS names it: args, opts, outs (in the order the function returns
# them), whether it may run on higher-timeframe bars, and its library.
INDICATOR_FNS: dict[str, dict] = {
    "sma": {"args": ["src", "len"], "htf": True},
    "roc": {"args": ["src", "len"], "htf": True},
    "rolling_max": {"args": ["src", "len", "shift"], "htf": True},
    "rolling_min": {"args": ["src", "len", "shift"], "htf": True},
    "ta.ema": {"args": ["src", "len"], "htf": True, "lib": "ta"},
    "ta.rsi": {"args": ["src", "len"], "htf": True, "lib": "ta"},
    "ta.atr": {"args": ["high", "low", "close", "len"], "htf": True, "lib": "ta"},
    "wilder_atr_ewm": {"args": ["high", "low", "close", "len"], "htf": True},
    "pine.ema": {"args": ["src", "len"], "htf": True, "lib": "pine"},
    "pine.rsi": {"args": ["src", "len"], "htf": True, "lib": "pine"},
    "pine.atr": {"args": ["high", "low", "close", "len"], "htf": True, "lib": "pine"},
    "pine.crossover": {"args": ["a", "b"], "htf": False, "lib": "pine"},
    "pine.supertrend": {"args": ["high", "low", "close", "factor", "atr_period"], "outs": ["line", "direction"],
                        "htf": True, "lib": "pine"},
    "pine.bb": {"args": ["src", "len", "mult"], "outs": ["basis", "upper", "lower"], "htf": True, "lib": "pine"},
    "pine.macd": {"args": ["src", "fast", "slow", "signal"], "outs": ["macd", "signal", "hist"], "htf": True, "lib": "pine"},
    "pine.stoch": {"args": ["src", "high", "low", "len"], "htf": True, "lib": "pine"},
    "qw.session_vwap": {"args": [], "opts": ["tz"], "htf": False},
    "qw.prior_day": {"args": [], "opts": ["tz"], "outs": ["high", "low", "close"], "htf": False},
    "qw.orb": {"args": ["minutes"], "opts": ["tz", "start"], "outs": ["high", "low"], "htf": False},
}

HTF_RULES = ("15m", "30m", "1h", "2h", "4h", "1d")
SRCS = ("open", "high", "low", "close", "volume")
_INT_ARGS = {"len", "shift", "fast", "slow", "signal", "atr_period", "minutes"}
_RESERVED = {"data", "position", "equity", "trades", "orders", "closed_trades", "buy", "sell", "init", "next", "I", "TypedRule"}
_NAME_RX = re.compile(r"[a-zA-Z][a-zA-Z0-9]*(?:_[a-zA-Z0-9]+)*")
_HHMM_RX = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_TZ_RX = re.compile(r"(?:UTC|[A-Za-z]+(?:/[A-Za-z0-9_+-]+)+)")
_TS_RX = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_CODE_NAMES = re.compile(r"(?:rule_|within\d|qw_|v_|t_|h_)")
_PRINTABLE = re.compile(r"[\x20-\x7e]*")
_INT_V = re.compile(r"(?:0|-?[1-9][0-9]*)")
_PLAIN = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")

_U = object()  # a missing field (JavaScript's undefined)


def _full(rx: re.Pattern, s: Any) -> bool:
    return isinstance(s, str) and rx.fullmatch(s) is not None


def _js_str(v: Any) -> str:
    """JavaScript's String(v) for the values a parsed definition can hold."""
    if v is _U:
        return "undefined"
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return ",".join("" if x is None else _js_str(x) for x in v)
    if isinstance(v, dict):
        return "[object Object]"
    if isinstance(v, float):
        return _js_number(v)
    return str(v)


def _js_number(x: float) -> str:
    if x != x:
        return "NaN"
    if x == int(x) and abs(x) < 1e21:
        return str(int(x))
    r = repr(x)
    if "e" in r:
        m, e = r.split("e")
        return f"{m}e{'+' if not e.startswith('-') else '-'}{int(e.lstrip('+-'))}"
    return r


def _num(s: str) -> float:
    """JavaScript's Number() of a string the number checks already took."""
    return float(s)


# ---- numbers ----

def canon_float(x: float) -> str:
    """A float's shortest round-trip decimal, in plain notation (no exponent), '-' sign only; '0' for both zeros."""
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError("non-finite number")
    if x == 0:
        return "0"
    return format(Decimal(repr(float(x))).normalize(), "f")


def num(x: Any, as_float: bool = False) -> dict:
    """A Python number as the typed form: an int is `int` unless `as_float`."""
    if isinstance(x, bool):
        raise TypeError("booleans are not numbers here")
    if isinstance(x, int) and not as_float:
        return {"t": "int", "v": str(x)}
    if isinstance(x, (int, float)):
        return {"t": "float", "v": canon_float(float(x))}
    raise TypeError(f"not a number: {x!r}")


def num_problem(n: Any) -> str | None:
    """None when `n` is a number in canonical form, else what is wrong with it (the TypeScript's words)."""
    if not (isinstance(n, dict) and sorted(n) == ["t", "v"] and isinstance(n["v"], str) and n["t"] in ("int", "float")):
        return 'a number is {t: "int" | "float", v: "<decimal>"}'
    if n["t"] == "int":
        return None if _full(_INT_V, n["v"]) else f'"{n["v"]}" is not an integer in canonical form'
    if not _full(_PLAIN, n["v"]):
        return f'"{n["v"]}" is not a plain decimal'
    c = canon_float(float(n["v"]))
    return None if c == n["v"] else f'"{n["v"]}" is not in canonical form (it is written "{c}")'


# ---- canonical bytes ----

class CanonError(ValueError):
    def __init__(self, path: str, message: str):
        super().__init__(f"{path}: {message}")
        self.path = path


def _enc(o: Any, path: str) -> str:
    if isinstance(o, str):
        if not _full(_PRINTABLE, o):
            raise CanonError(path, "strings are printable ASCII")
        return json.dumps(o)
    if isinstance(o, list):
        return "[" + ",".join(_enc(v, f"{path}[{i}]") for i, v in enumerate(o)) + "]"
    if isinstance(o, dict):
        return "{" + ",".join(f"{_enc(k, path)}:{_enc(o[k], f'{path}.{k}')}" for k in sorted(o)) + "}"
    leaf = json.dumps(o) if not isinstance(o, float) else _js_number(o)
    raise CanonError(path, f"leaf {leaf} is not a string (numbers are typed strings)")


def canonical(o: Any) -> str:
    """The canonical text (ASCII, so its UTF-8 bytes are its characters)."""
    return _enc(o, "$")


def structure_doc(d: dict) -> dict:
    return {"kind": "structure", "schema": d["schema"],
            "param_types": {k: v["t"] for k, v in d["params"].items()},
            "indicators": d["indicators"], "rules": d["rules"]}


def params_doc(d: dict) -> dict:
    return {"kind": "params", "schema": d["schema"], "params": d["params"]}


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def typed_hashes(d: dict) -> dict:
    return {"structure_hash": _sha256(canonical(structure_doc(d))), "params_hash": _sha256(canonical(params_doc(d)))}


def definition_canonical(d: dict) -> str:
    """The definition as it runs: everything but `meta` (free words, which run nothing). Costs are in it."""
    return canonical({k: v for k, v in d.items() if k != "meta"})


def definition_sha256(d: dict) -> str:
    return _sha256(definition_canonical(d))


def from_v0(d: dict) -> dict:
    """A qw.rule/0 definition as qw.rule/1: the schema name is the only change."""
    if d.get("schema") != SCHEMA_V0:
        raise ValueError("not a qw.rule/0 definition")
    return {**d, "schema": SCHEMA}


# ---- the handoff text: the same encoding as the app's `#def=` fragment (lib/builder/handoff.ts fragmentFor) ----

def fragment_for(d: dict) -> str:
    return "def=" + base64.urlsafe_b64encode(canonical(d).encode("ascii")).decode("ascii").rstrip("=")


_FRAGMENT = re.compile(r"(?:^|[#&\s])def=([A-Za-z0-9_-]+)")


def definition_text_from_fragment(text: str) -> str | None:
    """The decoded text of the first `def=<base64url>` in `text`, or None."""
    m = _FRAGMENT.search(text)
    if not m:
        return None
    s = m.group(1)
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode("ascii")
    except (ValueError, UnicodeDecodeError):
        return None


# ---- validation ----

class _Ctx:
    def __init__(self, d: dict, market: str | None):
        self.d, self.errors, self.market = d, [], market


def first_error(errs: list[dict]) -> str:
    """The first field error for one line of text. A name or a message no plain definition gives is left out: `qwk typed-rule check` shows it."""
    path, said = errs[0]["path"], errs[0]["message"]
    names = re.findall(r"'([^']*)'", said) + (said.split(", got ", 1)[1].split(", ") if ", got " in said else [])
    ok = said.isprintable() and len(said) <= 200 and all(plain_name(n) == n for n in names)
    return f"{plain_name(path, also='[]')}: {said if ok else 'not a value it can have'}"


def _err(c: _Ctx, path: str, message: str) -> None:
    c.errors.append({"path": path, "message": message})


def _get(o: dict, k: str) -> Any:
    return o.get(k, _U)


def _has_param(c: _Ctx, name: Any) -> bool:
    return isinstance(name, str) and isinstance(c.d.get("params"), dict) and name in c.d["params"]


def _param_type(c: _Ctx, name: str) -> Any:
    p = c.d["params"].get(name)
    return p.get("t", _U) if isinstance(p, dict) else _U


def _has_ind(c: _Ctx, id_: Any) -> bool:
    return isinstance(id_, str) and isinstance(c.d.get("indicators"), dict) and id_ in c.d["indicators"]


def _check_count(c: _Ctx, e: Any, path: str, what: str) -> None:
    if isinstance(e, dict) and len(e) == 1 and "lit" in e:
        p = num_problem(e["lit"])
        if p:
            _err(c, f"{path}.lit", p)
        elif e["lit"]["t"] != "int" or _num(e["lit"]["v"]) < 1:
            _err(c, path, f"{what} is a whole number of 1 or more")
        return
    if isinstance(e, dict) and len(e) == 1 and "param" in e:
        if not _has_param(c, e["param"]):
            _err(c, f"{path}.param", f"unknown param '{_js_str(e['param'])}'")
        elif _param_type(c, e["param"]) != "int":
            _err(c, path, f"{what} is a whole number: param '{e['param']}' must be an int")
        return
    _err(c, path, f"{what} is an int literal or an int param")


def _whole_series_or_value(a: Any) -> bool:
    if not isinstance(a, dict):
        return False
    if "src" in a or "ind" in a:
        return "ago" not in a or a["ago"] == "0"
    return "param" in a or "lit" in a


def _check_expr(c: _Ctx, e: Any, path: str, where: str) -> set:
    out: set = set()
    if not isinstance(e, dict) or len(e) == 0:
        _err(c, path, "an expression is a one-key object")
        return out
    keys = list(e)
    if "src" in e or "ind" in e:
        if any(k not in ("src", "ind", "ago") for k in keys) or ("src" in e and "ind" in e):
            _err(c, path, "a series is {src} or {ind}, with an optional ago")
            return out
        if "ago" in e and (where == "indicator" or not _full(re.compile(r"[0-9]+"), e["ago"])):
            _err(c, f"{path}.ago", "an indicator's argument is a whole series (no ago)" if where == "indicator"
                 else "ago is a digit string")
        if "src" in e:
            if not (isinstance(e["src"], str) and e["src"] in SRCS):
                _err(c, f"{path}.src", f"unknown source '{_js_str(e['src'])}' (open, high, low, close or volume)")
        elif not _has_ind(c, e["ind"]):
            _err(c, f"{path}.ind", f"unknown indicator '{_js_str(e['ind'])}'")
        else:
            out.add(e["ind"])
        return out
    if "clock" in e:
        if len(keys) != 2 or "tz" not in e:
            _err(c, path, "a clock is {clock, tz}")
        elif e["clock"] not in ("minute_of_day", "day_of_week"):
            _err(c, f"{path}.clock", "a clock is minute_of_day or day_of_week")
        elif not _full(_TZ_RX, e["tz"]):
            _err(c, f"{path}.tz", "tz is a clock zone such as America/New_York or UTC")
        if where == "indicator":
            _err(c, path, "a clock is read in rules only")
        return out
    if len(keys) != 1:
        _err(c, path, f"one key per node, got {', '.join(sorted(keys))}")
        return out
    op = keys[0]
    arg = e[op]
    if op == "lit":
        p = num_problem(arg)
        if p:
            _err(c, f"{path}.lit", p)
        return out
    if op == "param":
        if not _has_param(c, arg):
            _err(c, f"{path}.param", f"unknown param '{_js_str(arg)}'")
        return out
    if op in ("bar_time", "bar_index", "ts"):
        if where == "indicator":
            _err(c, path, f"{op} is read in rules only")
        if op == "bar_time" and arg != "utc":
            _err(c, f"{path}.bar_time", 'bar_time is "utc"')
        if op == "bar_index" and arg != "0":
            _err(c, f"{path}.bar_index", 'bar_index is "0"')
        if op == "ts" and not _full(_TS_RX, arg):
            _err(c, f"{path}.ts", "ts is an instant like 2024-09-30T00:00:00Z")
        return out
    if op in ("and", "or"):
        if where == "indicator":
            _err(c, path, f"{op} is used in rules only")
        if not isinstance(arg, list) or len(arg) < 2:
            _err(c, f"{path}.{op}", f"{op} takes two or more conditions")
            return out
        for i, a in enumerate(arg):
            out |= _check_expr(c, a, f"{path}.{op}[{i}]", where)
        return out
    if op in ("not", "isnan"):
        if where == "indicator":
            _err(c, path, f"{op} is used in rules only")
        out |= _check_expr(c, arg, f"{path}.{op}", where)
        return out
    if op == "within":
        if where != "rule":
            _err(c, path, "within cannot hold another within" if where == "within" else "within is used in rules only")
            return out
        if not isinstance(arg, dict) or sorted(arg) != ["bars", "cond"]:
            _err(c, f"{path}.within", "within is {bars, cond}")
            return out
        _check_count(c, arg["bars"], f"{path}.within.bars", "the number of bars")
        out |= _check_expr(c, arg["cond"], f"{path}.within.cond", "within")
        return out
    if op in CMP_OPS or op in ARITH_OPS or op == "crossover":
        if where == "indicator":
            _err(c, path, f"{op} is used in rules only")
        if not isinstance(arg, list) or len(arg) != 2:
            _err(c, f"{path}.{op}", f"{op} takes two arguments")
            return out
        for i, a in enumerate(arg):
            p = f"{path}.{op}[{i}]"
            if op == "crossover" and not _whole_series_or_value(a):
                _err(c, p, "crossover takes a whole series (no ago), a param or a literal")
            out |= _check_expr(c, a, p, where)
        return out
    _err(c, path, f"unknown operator '{op}'")
    return out


def _check_indicator(c: _Ctx, id_: str, ind: Any) -> set:
    path = f"indicators.{id_}"
    deps: set = set()
    if not _full(_NAME_RX, id_) or id_ in _RESERVED or _CODE_NAMES.match(id_) or _has_param(c, id_):
        _err(c, path, f"'{id_}' cannot name an indicator (letters, digits and single underscores; not a param's name or one "
                      "the code uses)")
    if not isinstance(ind, dict):
        _err(c, path, "an indicator is {fn, args}")
        return deps
    fn = _get(ind, "fn")
    spec = INDICATOR_FNS.get(fn) if isinstance(fn, str) else None
    if not spec:
        _err(c, f"{path}.fn", f"unknown function '{_js_str(fn)}'")
        return deps
    for k in ind:
        if k not in ("fn", "args", "out", "opts", "htf"):
            _err(c, f"{path}.{k}", "unknown field")
    args = _get(ind, "args")
    if not isinstance(args, dict):
        _err(c, f"{path}.args", "args is an object")
        return deps
    want = sorted(spec["args"])
    if sorted(args) != want:
        _err(c, f"{path}.args", f"{fn} takes {', '.join(want)}" if want else f"{fn} takes no args")
    for a, e in args.items():
        p = f"{path}.args.{a}"
        if not isinstance(e, dict) or not any(k in e for k in ("src", "ind", "param", "lit")):
            _err(c, p, "an argument is a source, an indicator, a param or a literal")
            continue
        if a in _INT_ARGS and ("lit" in e or "param" in e):
            _check_count(c, e, p, a)
        else:
            deps |= _check_expr(c, e, p, "indicator")
        if "htf" in ind and "ind" in e:
            _err(c, p, "a higher-timeframe indicator reads sources, params and literals only")
    outs = spec.get("outs")
    if outs:
        if _get(ind, "out") not in outs:
            _err(c, f"{path}.out", f"{fn} has outputs {', '.join(outs)}: name one")
    elif "out" in ind:
        _err(c, f"{path}.out", f"{fn} has one output")
    opt_names = spec.get("opts", [])
    if opt_names or "opts" in ind:
        opts = _get(ind, "opts")
        if not isinstance(opts, dict) or sorted(opts) != sorted(opt_names):
            _err(c, f"{path}.opts", f"{fn} takes opts {', '.join(opt_names)}" if opt_names else f"{fn} takes no opts")
        else:
            if "tz" in opts and not _full(_TZ_RX, _js_str(opts["tz"])):
                _err(c, f"{path}.opts.tz", "tz is a clock zone such as America/New_York or UTC")
            if "start" in opts and not _full(_HHMM_RX, _js_str(opts["start"])):
                _err(c, f"{path}.opts.start", 'start is a time "HH:MM"')
    if "htf" in ind:
        if ind["htf"] not in HTF_RULES:
            _err(c, f"{path}.htf", f"htf is one of {', '.join(HTF_RULES)}")
        elif not spec["htf"]:
            _err(c, f"{path}.htf", f"{fn} cannot run on a higher timeframe")
    return deps


def _check_entry(c: _Ctx, en: Any, path: str) -> None:
    if not isinstance(en, dict):
        _err(c, path, "an entry is {when, size?, stop?, target?, brackets?}")
        return
    for k in en:
        if k not in ("when", "size", "stop", "target", "brackets"):
            _err(c, f"{path}.{k}", "unknown field")
    if "when" not in en:
        _err(c, f"{path}.when", "an entry needs a when")
    else:
        _check_expr(c, en["when"], f"{path}.when", "rule")
    size = _get(en, "size")
    if isinstance(size, dict) and "risk_units" in size:
        ru = size["risk_units"]
        if (len(size) != 1 or not isinstance(ru, dict) or "risk" not in ru or "distance" not in ru
                or any(k not in ("risk", "distance", "reanchor") for k in ru)):
            _err(c, f"{path}.size.risk_units", "risk_units is {risk, distance, reanchor?}")
        else:
            _check_expr(c, ru["risk"], f"{path}.size.risk_units.risk", "rule")
            _check_expr(c, ru["distance"], f"{path}.size.risk_units.distance", "rule")
            if "reanchor" in ru and ru["reanchor"] not in ("none", "fill_next_bar"):
                _err(c, f"{path}.size.risk_units.reanchor", "reanchor is none or fill_next_bar")
        if "stop" in en or "target" in en:
            _err(c, path, "with risk_units the stop comes from the distance: no stop or target")
    elif size is not _U:
        _check_expr(c, size, f"{path}.size", "rule")
    for k in ("stop", "target"):
        if k in en:
            _check_expr(c, en[k], f"{path}.{k}", "rule")
    has_level = "stop" in en or "target" in en
    if has_level != ("brackets" in en):
        _err(c, f"{path}.brackets", "brackets is given exactly when a stop or target is")
    if "brackets" in en and en["brackets"] not in ("on_order", "after_fill"):
        _err(c, f"{path}.brackets", "brackets is on_order or after_fill")
    if _get(en, "brackets") == "after_fill" and not ("stop" in en and "target" in en):
        _err(c, f"{path}.brackets", "after_fill brackets need both a stop and a target")


def _check_rules(c: _Ctx, r: Any) -> None:
    if not isinstance(r, dict):
        _err(c, "rules", "rules is an object")
        return
    allowed = ("side", "gate", "entry", "exit", "short_entry", "short_exit", "manage", "time_exit", "flat_by", "limits")
    for k in r:
        if k not in allowed:
            _err(c, f"rules.{k}", "unknown field")
    side = _get(r, "side")
    if side not in ("long", "short", "both"):
        _err(c, "rules.side", "side is long, short or both")
    long_ = side in ("long", "both")
    short = side in ("short", "both")
    if long_ and "entry" not in r:
        _err(c, "rules.entry", f"side {side} needs a long entry")
    if short and "short_entry" not in r:
        _err(c, "rules.short_entry", f"side {side} needs a short_entry")
    if not long_ and ("entry" in r or "exit" in r):
        _err(c, "rules.entry" if "entry" in r else "rules.exit", f"side {_js_str(side)} has no long entry or exit")
    if not short and ("short_entry" in r or "short_exit" in r):
        _err(c, "rules.short_entry" if "short_entry" in r else "rules.short_exit",
             f"side {_js_str(side)} has no short entry or exit")
    if "gate" in r:
        _check_expr(c, r["gate"], "rules.gate", "rule")
    if "entry" in r:
        _check_entry(c, r["entry"], "rules.entry")
    if "short_entry" in r:
        _check_entry(c, r["short_entry"], "rules.short_entry")
    for k in ("exit", "short_exit"):
        if k not in r:
            continue
        if not isinstance(r[k], dict) or ",".join(r[k]) != "when":
            _err(c, f"rules.{k}", f"{k} is {{when}}")
        else:
            _check_expr(c, r[k]["when"], f"rules.{k}.when", "rule")
    if "manage" in r:
        m = r["manage"]
        if not isinstance(m, dict) or len(m) == 0 or any(k not in ("trail", "breakeven") for k in m):
            _err(c, "rules.manage", "manage is {trail?, breakeven?}")
        else:
            if "trail" in m:
                if not isinstance(m["trail"], dict) or ",".join(m["trail"]) != "distance":
                    _err(c, "rules.manage.trail", "trail is {distance}")
                else:
                    _check_expr(c, m["trail"]["distance"], "rules.manage.trail.distance", "rule")
            if "breakeven" in m:
                if not isinstance(m["breakeven"], dict) or ",".join(m["breakeven"]) != "trigger":
                    _err(c, "rules.manage.breakeven", "breakeven is {trigger}")
                else:
                    _check_expr(c, m["breakeven"]["trigger"], "rules.manage.breakeven.trigger", "rule")
        for k in ("entry", "short_entry"):
            if isinstance(r.get(k), dict) and r[k].get("brackets") == "after_fill":
                _err(c, f"rules.{k}.brackets",
                     "after_fill brackets reset the stop every bar: they cannot be combined with manage")
    if "time_exit" in r:
        if not isinstance(r["time_exit"], dict) or ",".join(r["time_exit"]) != "bars":
            _err(c, "rules.time_exit", "time_exit is {bars}")
        else:
            _check_count(c, r["time_exit"]["bars"], "rules.time_exit.bars", "the number of bars")
    if "flat_by" in r:
        f = r["flat_by"]
        if not isinstance(f, dict) or sorted(f) != ["at", "tz"]:
            _err(c, "rules.flat_by", 'flat_by is {at: "HH:MM", tz}')
        else:
            if not _full(_HHMM_RX, _js_str(f["at"])):
                _err(c, "rules.flat_by.at", 'at is a time "HH:MM"')
            if not _full(_TZ_RX, _js_str(f["tz"])):
                _err(c, "rules.flat_by.tz", "tz is a clock zone such as America/New_York or UTC")
    if "limits" in r:
        lim = r["limits"]
        known = ("tz", "max_trades_per_day", "daily_loss_usd", "daily_loss_pct")
        if not isinstance(lim, dict) or any(k not in known for k in lim) or len(lim) < 2:
            _err(c, "rules.limits", "limits is {tz, max_trades_per_day?, daily_loss_usd? or daily_loss_pct?}")
            return
        if not _full(_TZ_RX, _js_str(_get(lim, "tz"))):
            _err(c, "rules.limits.tz", "tz is a clock zone such as America/New_York or UTC")
        if "daily_loss_usd" in lim and "daily_loss_pct" in lim:
            _err(c, "rules.limits", "a daily loss limit is in dollars or in percent, not both")
        for k in ("max_trades_per_day", "daily_loss_usd", "daily_loss_pct"):
            if k not in lim:
                continue
            p = num_problem(lim[k])
            if p:
                _err(c, f"rules.limits.{k}", p)
            elif k == "max_trades_per_day" and (lim[k]["t"] != "int" or _num(lim[k]["v"]) < 1):
                _err(c, f"rules.limits.{k}", "the most trades a day is a whole number of 1 or more")
            elif _num(lim[k]["v"]) <= 0:
                _err(c, f"rules.limits.{k}", "a daily loss limit is above 0")
            elif k == "daily_loss_pct" and _num(lim[k]["v"]) >= 100:
                _err(c, f"rules.limits.{k}", "a daily loss limit in percent is below 100")


# The stated borrow rate: run_backtest's bounds and market check (the app's borrowProblem).
STATED_BORROW_BELOW = 1
BORROW_TEXT = {
    "shape": "`borrow_rate_per_year` is the fee a short pays its lender, a fraction of the short's value a year, above 0 "
             "(0.035 is 3.5% a year).",
    "negative": "`borrow_rate_per_year` can't be negative: it is the fee a short pays its lender, a fraction of the "
                "short's value a year (0.035 is 3.5% a year).",
    "too_high": "`borrow_rate_per_year` is below 1, which is 100% a year: 1 or more reads as a percent typed as a whole "
                "number. Write 0.035 for 3.5% a year.",
}


def _borrow_market(what: str) -> str:
    return (f"`borrow_rate_per_year` is not taken on this market: {what} pays a financing rate, not a borrow fee, and "
            "this run does not model it.")


def borrow_problem(n: dict, market: str | None = None) -> str | None:
    v = _num(n["v"])
    if v != v or v in (float("inf"), float("-inf")):
        return BORROW_TEXT["shape"]
    if v < 0:
        return BORROW_TEXT["negative"]
    if v == 0:
        return BORROW_TEXT["shape"]
    if v >= STATED_BORROW_BELOW:
        return BORROW_TEXT["too_high"]
    if market == "crypto":
        return _borrow_market("a crypto short")
    if market == "forex":
        return _borrow_market("a currency or metal short")
    return None


def _check_costs(c: _Ctx, k: Any) -> None:
    if not isinstance(k, dict):
        _err(c, "costs", 'costs is {mode: "market_default"} or {mode: "stated", commission, slippage, ...}')
        return
    mode = _get(k, "mode")
    if mode == "market_default":
        if len(k) != 1:
            _err(c, "costs", "market_default takes no figures")
        return
    if mode != "stated":
        _err(c, "costs.mode", "mode is market_default or stated")
        return
    fields = ("commission", "slippage", "spread_per_fill", "per_fill_usd", "borrow_rate_per_year")
    for f in k:
        if f != "mode" and f not in fields:
            _err(c, f"costs.{f}", "unknown field")
    for f in ("commission", "slippage"):
        if f not in k:
            _err(c, f"costs.{f}", f"stated costs give the {f} (0 is a figure)")
    for f in fields:
        if f not in k:
            continue
        p = num_problem(k[f])
        if p:
            _err(c, f"costs.{f}", p)
        elif f == "borrow_rate_per_year":
            b = borrow_problem(k[f], c.market)
            if b:
                _err(c, f"costs.{f}", b)
        elif _num(k[f]["v"]) < 0:
            _err(c, f"costs.{f}", "a cost is 0 or more")


def indicator_order(deps: dict) -> list | dict:
    """Each indicator once, dependencies first (sorted ids, so one order for one definition); {"cycle_at": id} on a cycle."""
    order: list = []
    state: dict = {}
    cycle: list = []

    def visit(k: str) -> None:
        if cycle:
            return
        if state.get(k) == 1:
            cycle.append(k)
            return
        if state.get(k) == 2:
            return
        state[k] = 1
        for j in sorted(deps.get(k, ())):
            visit(j)
        state[k] = 2
        order.append(k)

    for k in sorted(deps):
        visit(k)
    return {"cycle_at": cycle[0]} if cycle else order


def _check_strings(c: _Ctx, o: Any, path: str) -> None:
    if isinstance(o, str):
        if not _full(_PRINTABLE, o):
            _err(c, path, "text here is printable ASCII")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            _check_strings(c, v, f"{path}[{i}]")
    elif isinstance(o, dict):
        for k, v in o.items():
            _check_strings(c, v, f"{path}.{k}")
    else:
        _err(c, path, "numbers are typed strings {t, v}; no JSON numbers, booleans or nulls")


def validate(d: Any, market: str | None = None) -> list[dict]:
    """Every problem, each at its field ({"path", "message"}), in the TypeScript's order; [] when the definition is valid.
    `market` ("equity", "futures", "crypto", "forex") when known, for the borrow rate's market check."""
    if not isinstance(d, dict):
        return [{"path": "$", "message": "a definition is a JSON object"}]
    c = _Ctx(d, market)
    for k in d:
        if k not in ("schema", "meta", "params", "indicators", "rules", "costs"):
            _err(c, k, "unknown field")
    for k in ("schema", "params", "indicators", "rules"):
        if k not in d:
            _err(c, k, "required")
    if "schema" in d and d["schema"] != SCHEMA:
        _err(c, "schema", "a qw.rule/0 definition becomes qw.rule/1 by changing schema (fromV0)" if d["schema"] == SCHEMA_V0
             else f'schema is "{SCHEMA}"')
    if "meta" in d and not isinstance(d["meta"], dict):
        _err(c, "meta", "meta is an object")
    for k in ("params", "indicators", "rules", "costs"):
        if k in d:
            _check_strings(c, d[k], k)
    if c.errors:
        return c.errors
    if not isinstance(d["params"], dict):
        _err(c, "params", "params is an object")
    else:
        for k, v in d["params"].items():
            if not _full(_NAME_RX, k) or k in _RESERVED or _CODE_NAMES.match(k):
                _err(c, f"params.{k}", f"'{k}' cannot name a param (letters, digits and single underscores; not a name the "
                                       "code uses)")
            p = num_problem(v)
            if p:
                _err(c, f"params.{k}", p)
    deps: dict = {}
    if not isinstance(d["indicators"], dict):
        _err(c, "indicators", "indicators is an object")
    else:
        for k, ind in d["indicators"].items():
            deps[k] = _check_indicator(c, k, ind)
    order = indicator_order(deps)
    if isinstance(order, dict):
        _err(c, f"indicators.{order['cycle_at']}", f"indicators read each other in a cycle at '{order['cycle_at']}'")
    _check_rules(c, d["rules"])
    if "costs" in d:
        _check_costs(c, d["costs"])
    return c.errors
