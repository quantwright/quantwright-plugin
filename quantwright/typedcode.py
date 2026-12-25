# SPDX-License-Identifier: MIT
"""A `qw.rule/1` definition as strategy code, and back.

`generate_code` is the Python twin of the app's `lib/builder/codegen.ts` `generateCode`: for the same definition it writes
the same code, byte for byte (the shared vectors in `vectors/qw-rule-1/` carry the code). The code is an ordinary
backtesting.py Strategy, a function of the two hashed parts only (params, indicators, rules); `meta` and `costs` are not
read, keys are visited sorted, and the class is always `TypedRule`.

The kit's file (`kit_code`) is that code under a two-line header that holds the definition's canonical text. `read_kit_code`
reads the definition back and refuses it when the code below the header is not exactly what the definition generates,
so a file that was edited by hand is never read as the definition it started from. Nothing here runs the code.
"""
from __future__ import annotations

import json

from .typedrule import INDICATOR_FNS, canonical, first_error, indicator_order, validate
from .util import Refused, loads_refusing_duplicates

KIT_HEADER = "# qw.rule/1 definition (canonical). The code below is generated from it; `qwk typed-rule read` checks both."
_DEF_PREFIX = "# "

_SRC_ATTR = {"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
_CMP = {"gt": ">", "ge": ">=", "lt": "<", "le": "<=", "eq": "=="}
_ARITH = {"add": "+", "sub": "-", "mul": "*", "div": "/"}


def _sorted(o: dict) -> list:
    return sorted(o.items(), key=lambda kv: kv[0])


def _py_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _minute_of(hhmm: str) -> int:
    return int(hhmm[0:2]) * 60 + int(hhmm[3:5])


def py_literal(n: dict) -> str:
    """A typed number as a Python literal: an int's digits, a float's plain decimal with a point."""
    if n["t"] == "int":
        return n["v"]
    return n["v"] if "." in n["v"] else n["v"] + ".0"


_HELPERS = {
    "wilder_atr_ewm": """def qw_wilder_atr(high, low, close, period):
    h = pd.Series(high)
    l = pd.Series(low)
    c = pd.Series(close)
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean().to_numpy()""",
    "qw.session_vwap": """def qw_session_vwap(index, high, low, close, volume, tz):
    # Anchored at each calendar day of the zone: cumulative (high + low + close) / 3 x volume over cumulative volume.
    key = index.tz_convert(tz).date
    v = np.asarray(volume, dtype=float)
    tp = (np.asarray(high, dtype=float) + np.asarray(low, dtype=float) + np.asarray(close, dtype=float)) / 3.0
    pv = pd.Series(tp * v).groupby(key).cumsum().to_numpy()
    vv = pd.Series(v).groupby(key).cumsum().to_numpy()
    return np.where(vv > 0, pv / np.where(vv > 0, vv, 1.0), np.nan)""",
    "qw.prior_day": """def qw_prior_day(index, values, tz, which):
    # The previous calendar day (of the zone) that had bars: its high, low or last close. Every bar of a day reads the
    # day before it, which closed before the day began.
    key = index.tz_convert(tz).date
    g = pd.Series(np.asarray(values, dtype=float)).groupby(key)
    if which == 'high':
        agg = g.max()
    elif which == 'low':
        agg = g.min()
    else:
        agg = g.last()
    return agg.shift(1).reindex(key).to_numpy()""",
    "qw.orb": """def qw_orb(index, high, low, tz, start, minutes, which):
    # The opening range: the high (or low) of the bars that open in [start, start + minutes) on the zone's clock, read
    # only from bars that open at start + minutes or later that day.
    loc = index.tz_convert(tz)
    mod = np.asarray(loc.hour * 60 + loc.minute)
    key = loc.date
    inside = (mod >= start) & (mod < start + minutes)
    if which == 'high':
        agg = pd.Series(np.where(inside, np.asarray(high, dtype=float), np.nan)).groupby(key).max()
    else:
        agg = pd.Series(np.where(inside, np.asarray(low, dtype=float), np.nan)).groupby(key).min()
    return np.where(mod >= start + minutes, agg.reindex(key).to_numpy(), np.nan)""",
}


def _ind_arg(e: dict, htf_frame: str | None) -> str:
    if "src" in e:
        return f"{htf_frame}['{_SRC_ATTR[e['src']]}'].to_numpy()" if htf_frame else f"self.data.{_SRC_ATTR[e['src']]}"
    if "ind" in e:
        return f"v_{e['ind']}"
    if "param" in e:
        return f"self.{e['param']}"
    if "lit" in e:
        return py_literal(e["lit"])
    raise ValueError(f"not an indicator argument: {json.dumps(e)}")


def _ind_call(ind: dict, a: dict) -> str:
    opts = ind.get("opts") or {}
    tz = _py_str(opts["tz"]) if opts.get("tz") else ""
    fn = ind["fn"]
    if fn == "sma":
        return f"pd.Series({a['src']}).rolling({a['len']}).mean().to_numpy()"
    if fn == "roc":
        return f"(pd.Series({a['src']}) / pd.Series({a['src']}).shift({a['len']}) - 1.0).to_numpy()"
    if fn in ("rolling_max", "rolling_min"):
        return f"pd.Series({a['src']}).rolling({a['len']}).{fn.split('_')[1]}().shift({a['shift']}).to_numpy()"
    if fn == "ta.ema":
        return f"ta.trend.ema_indicator(pd.Series({a['src']}), window={a['len']}).to_numpy()"
    if fn == "ta.rsi":
        return f"ta.momentum.rsi(pd.Series({a['src']}), window={a['len']}).to_numpy()"
    if fn == "ta.atr":
        return (f"ta.volatility.average_true_range(pd.Series({a['high']}), pd.Series({a['low']}), "
                f"pd.Series({a['close']}), window={a['len']}).to_numpy()")
    if fn == "wilder_atr_ewm":
        return f"qw_wilder_atr({a['high']}, {a['low']}, {a['close']}, {a['len']})"
    if fn in ("pine.ema", "pine.rsi"):
        return f"{fn}({a['src']}, {a['len']})"
    if fn == "pine.atr":
        return f"pine.atr({a['high']}, {a['low']}, {a['close']}, {a['len']})"
    if fn == "pine.crossover":
        return f"pine.crossover({a['a']}, {a['b']})"
    if fn == "pine.supertrend":
        return f"pine.supertrend({a['high']}, {a['low']}, {a['close']}, {a['factor']}, {a['atr_period']})"
    if fn == "pine.bb":
        return f"pine.bb({a['src']}, {a['len']}, {a['mult']})"
    if fn == "pine.macd":
        return f"pine.macd({a['src']}, {a['fast']}, {a['slow']}, {a['signal']})"
    if fn == "pine.stoch":
        return f"pine.stoch({a['src']}, {a['high']}, {a['low']}, {a['len']})"
    if fn == "qw.session_vwap":
        return f"qw_session_vwap(self.data.index, self.data.High, self.data.Low, self.data.Close, self.data.Volume, {tz})"
    if fn == "qw.prior_day":
        return f"qw_prior_day(self.data.index, self.data.{_SRC_ATTR[ind['out']]}, {tz}, {_py_str(ind['out'])})"
    if fn == "qw.orb":
        return (f"qw_orb(self.data.index, self.data.High, self.data.Low, {tz}, {_minute_of(opts['start'])}, "
                f"{a['minutes']}, {_py_str(ind['out'])})")
    raise ValueError(f"unknown function {fn}")


def _tuple_out(ind: dict) -> bool:
    return "out" in ind and not ind["fn"].startswith("qw.")


def _rule_expr(within: dict, e: dict, array: bool = False) -> str:
    if "src" in e or "ind" in e:
        base = f"self.data.{_SRC_ATTR[e['src']]}" if "src" in e else f"self.{e['ind']}"
        if array:
            return base
        return f"{base}[-{int(e.get('ago', '0')) + 1}]"
    if "clock" in e:
        t = f"self.data.index[-1].tz_convert({_py_str(e['tz'])})"
        return f"({t}.hour * 60 + {t}.minute)" if e["clock"] == "minute_of_day" else f"{t}.dayofweek"
    op = next(iter(e))
    arg = e[op]
    if op == "lit":
        return py_literal(arg)
    if op == "param":
        return f"self.{arg}"
    if op == "bar_time":
        return "self.data.index[-1]"
    if op == "bar_index":
        return "(len(self.data) - 1)"
    if op == "ts":
        return f"pd.Timestamp({_py_str(arg)})"
    if op in _CMP:
        return f"({_rule_expr(within, arg[0])} {_CMP[op]} {_rule_expr(within, arg[1])})"
    if op in _ARITH:
        return f"({_rule_expr(within, arg[0])} {_ARITH[op]} {_rule_expr(within, arg[1])})"
    if op == "crossover":
        return f"crossover({_rule_expr(within, arg[0], True)}, {_rule_expr(within, arg[1], True)})"
    if op in ("and", "or"):
        return "(" + f" {op} ".join(_rule_expr(within, a) for a in arg) + ")"
    if op == "not":
        return f"(not {_rule_expr(within, arg)})"
    if op == "isnan":
        return f"np.isnan({_rule_expr(within, arg)})"
    if op == "within":
        return f"any(self.within{within[canonical(e)]}[-int({_rule_expr(within, arg['bars'])}):])"
    raise ValueError(f"unknown operator {op}")


def _collect_within(r: dict) -> dict:
    """Every `within` node, once each, in a fixed order (the rules' fields in this order, depth first)."""
    out: dict = {}

    def walk(e) -> None:
        if isinstance(e, list):
            for v in e:
                walk(v)
        elif isinstance(e, dict):
            if "within" in e and len(e) == 1:
                key = canonical(e)
                if key not in out:
                    out[key] = {"idx": len(out), "cond": e["within"]["cond"]}
                return
            for _, v in _sorted(e):
                walk(v)

    for k in ("gate", "entry", "exit", "short_entry", "short_exit", "manage", "time_exit"):
        if k in r:
            walk(r[k])
    return out


def _uses_key(o, key: str) -> bool:
    if isinstance(o, list):
        return any(_uses_key(v, key) for v in o)
    if isinstance(o, dict):
        return key in o or any(_uses_key(v, key) for v in o.values())
    return False


def _risk_of(en: dict | None):
    if en and isinstance(en.get("size"), dict) and "risk_units" in en["size"]:
        return en["size"]["risk_units"]
    return None


def _entry_block(w: dict, en: dict, side: str, pad: str) -> list[str]:
    order = "buy" if side == "long" else "sell"
    toward = "-" if side == "long" else "+"
    lines: list[str] = []
    risk = _risk_of(en)
    if risk:
        lines += [
            f"{pad}stop_dist = {_rule_expr(w, risk['distance'])}",
            f"{pad}if np.isnan(stop_dist) or stop_dist <= 0:",
            f"{pad}    return",
            f"{pad}units = int(self.equity * {_rule_expr(w, risk['risk'])} / stop_dist)",
            f"{pad}units = min(units, int(self.equity / self.data.Close[-1]))",
            f"{pad}if units < 1:",
            f"{pad}    return",
        ]
        if risk.get("reanchor") == "fill_next_bar":
            lines += [f"{pad}self.rule_stop_dist = stop_dist", f"{pad}self.rule_anchor = True"]
        lines.append(f"{pad}self.{order}(size=units, sl=self.data.Close[-1] {toward} stop_dist)")
        return lines
    kw = [] if "size" not in en else [f"size={_rule_expr(w, en['size'])}"]
    if en.get("brackets") == "after_fill":
        lines += [f"{pad}self.rule_sl = {_rule_expr(w, en['stop'])}", f"{pad}self.rule_tp = {_rule_expr(w, en['target'])}"]
    else:
        if en.get("stop"):
            kw.append(f"sl={_rule_expr(w, en['stop'])}")
        if en.get("target"):
            kw.append(f"tp={_rule_expr(w, en['target'])}")
    lines.append(f"{pad}self.{order}({', '.join(kw)})")
    return lines


def generate_code(d: dict) -> str:
    """The strategy code for a valid definition (Refused with the first field error otherwise)."""
    errs = validate(d)
    if errs:
        raise Refused(f"invalid definition: {first_error(errs)}")
    r = d["rules"]
    inds = _sorted(d["indicators"])
    fns = {i["fn"] for _, i in inds}
    htf_rules = sorted({i["htf"] for _, i in inds if i.get("htf")})

    def lib(name: str) -> bool:
        return any(INDICATOR_FNS[f].get("lib") == name for f in fns)

    lines = ["import numpy as np", "import pandas as pd"]
    if lib("ta"):
        lines.append("import ta")
    lines.append("from backtesting import Strategy")
    if _uses_key(r, "crossover"):
        lines.append("from backtesting.lib import crossover")
    if lib("pine"):
        lines.append("from qw_features import pine")
    if htf_rules:
        lines.append("from qw_features import mtf")
    for f in ("wilder_atr_ewm", "qw.session_vwap", "qw.prior_day", "qw.orb"):
        if f in fns:
            lines += ["", "", _HELPERS[f]]
    lines += ["", "", "class TypedRule(Strategy):"]
    for k, n in _sorted(d["params"]):
        lines.append(f"    {k} = {py_literal(n)}")
    lines += ["", "    def init(self):"]
    for rule in htf_rules:
        lines.append(f"        h_{rule} = mtf.resample_ohlc(self.data.df, {_py_str(rule)})")
    deps = {k: {e["ind"] for e in ind["args"].values() if "ind" in e} for k, ind in inds}
    shared: dict = {}
    for k in indicator_order(deps):
        ind = d["indicators"][k]
        frame = f"h_{ind['htf']}" if ind.get("htf") else None
        a = {n: _ind_arg(e, frame) for n, e in ind["args"].items()}
        call = _ind_call(ind, a)
        if _tuple_out(ind):
            key = f"{ind.get('htf', '')}|{call}"
            if key not in shared:
                shared[key] = f"t_{k}"
                lines.append(f"        t_{k} = {call}")
            value = f"{shared[key]}[{INDICATOR_FNS[ind['fn']]['outs'].index(ind['out'])}]"
        else:
            value = call
        if ind.get("htf"):
            lines.append(f"        v_{k} = mtf.align_to_base(pd.Series(np.asarray({value}, dtype=float), "
                         f"index=h_{ind['htf']}.index), self.data.index, {_py_str(ind['htf'])}).to_numpy()")
        else:
            lines.append(f"        v_{k} = {value}")
    for k, _ in inds:
        lines.append(f"        self.{k} = self.I(lambda: v_{k}, name={_py_str(k)})")

    entries = [e for e in (r.get("entry"), r.get("short_entry")) if e]
    reanchor = any((_risk_of(e) or {}).get("reanchor") == "fill_next_bar" for e in entries)
    after_fill = any(e.get("brackets") == "after_fill" for e in entries)
    within_nodes = _collect_within(r)
    w = {key: v["idx"] for key, v in within_nodes.items()}
    lim = r.get("limits")
    day_pct = bool(lim) and "daily_loss_pct" in lim
    if reanchor:
        lines += ["        self.rule_stop_dist = 0.0", "        self.rule_anchor = False"]
    if after_fill:
        lines += ["        self.rule_sl = np.nan", "        self.rule_tp = np.nan"]
    for v in within_nodes.values():
        lines.append(f"        self.within{v['idx']} = []")
    if day_pct:
        lines += ["        self.qw_day = None", "        self.qw_day_equity = 0.0"]

    if lines[-1] == "    def init(self):":
        lines.append("        pass")
    lines += ["", "    def next(self):"]
    for v in within_nodes.values():
        lines.append(f"        self.within{v['idx']}.append(bool({_rule_expr(w, v['cond'])}))")
    lim_tz = _py_str(lim["tz"]) if lim else ""
    if day_pct:
        lines += [
            f"        today = self.data.index[-1].tz_convert({lim_tz}).date()",
            "        if self.qw_day != today:",
            "            self.qw_day = today",
            "            self.qw_day_equity = self.equity",
        ]
    fb = r.get("flat_by")
    if fb:
        lines += [
            f"        now = self.data.index[-1].tz_convert({_py_str(fb['tz'])})",
            f"        if now.hour * 60 + now.minute >= {_minute_of(fb['at'])}:",
            "            if self.position:",
            "                self.position.close()",
            "            return",
        ]
    if r.get("gate"):
        lines += [f"        if not {_rule_expr(w, r['gate'])}:", "            return"]

    lines.append("        if self.position:")
    body: list[str] = []
    side = r["side"]
    both = side == "both"
    if reanchor:
        body += ["            if self.rule_anchor and self.trades:", "                t = self.trades[-1]"]
        if side == "long":
            body.append("                t.sl = t.entry_price - self.rule_stop_dist")
        elif side == "short":
            body.append("                t.sl = t.entry_price + self.rule_stop_dist")
        else:
            body += [
                "                if t.is_long:",
                "                    t.sl = t.entry_price - self.rule_stop_dist",
                "                else:",
                "                    t.sl = t.entry_price + self.rule_stop_dist",
            ]
        body.append("                self.rule_anchor = False")
    if after_fill:
        body += [
            "            if not np.isnan(self.rule_sl) and not np.isnan(self.rule_tp):",
            "                for trade in self.trades:",
            "                    trade.tp = self.rule_tp",
            "                    trade.sl = self.rule_sl",
        ]
    manage = r.get("manage") or {}
    if manage.get("trail"):
        body += [
            f"            dist = {_rule_expr(w, manage['trail']['distance'])}",
            "            if not np.isnan(dist):",
            "                for trade in self.trades:",
            "                    if trade.is_long:",
            "                        level = self.data.Close[-1] - dist",
            "                        if trade.sl is None or level > trade.sl:",
            "                            trade.sl = level",
            "                    else:",
            "                        level = self.data.Close[-1] + dist",
            "                        if trade.sl is None or level < trade.sl:",
            "                            trade.sl = level",
        ]
    if manage.get("breakeven"):
        body += [
            f"            trigger = {_rule_expr(w, manage['breakeven']['trigger'])}",
            "            for trade in self.trades:",
            "                if trade.is_long and self.data.Close[-1] - trade.entry_price >= trigger:",
            "                    if trade.sl is None or trade.sl < trade.entry_price:",
            "                        trade.sl = trade.entry_price",
            "                if (not trade.is_long) and trade.entry_price - self.data.Close[-1] >= trigger:",
            "                    if trade.sl is None or trade.sl > trade.entry_price:",
            "                        trade.sl = trade.entry_price",
        ]
    if r.get("time_exit"):
        body += [
            f"            if self.trades and len(self.data) - 1 - self.trades[-1].entry_bar >= "
            f"int({_rule_expr(w, r['time_exit']['bars'])}):",
            "                self.position.close()",
            "                return",
        ]
    ex_long, ex_short = r.get("exit"), r.get("short_exit")
    if both and (ex_long or ex_short):
        body.append("            if self.position.is_long:")
        body += ([f"                if {_rule_expr(w, ex_long['when'])}:", "                    self.position.close()"]
                 if ex_long else ["                pass"])
        if ex_short:
            body += ["            else:", f"                if {_rule_expr(w, ex_short['when'])}:",
                     "                    self.position.close()"]
    else:
        ex = ex_long or ex_short
        if ex:
            body += [f"            if {_rule_expr(w, ex['when'])}:", "                self.position.close()"]
    lines += body if body else ["            return"]

    lines.append("        else:")
    if lim and (lim.get("max_trades_per_day") or lim.get("daily_loss_usd") or lim.get("daily_loss_pct")):
        if not day_pct:
            lines.append(f"            today = self.data.index[-1].tz_convert({lim_tz}).date()")
        count = bool(lim.get("max_trades_per_day"))
        loss = bool(lim.get("daily_loss_usd") or lim.get("daily_loss_pct"))
        if count:
            lines.append("            entries = 0")
        if loss:
            lines.append("            realized = 0.0")
        lines.append("            for trade in self.closed_trades:")
        if count:
            lines += [f"                if trade.entry_time.tz_convert({lim_tz}).date() == today:",
                      "                    entries = entries + 1"]
        if loss:
            lines += [f"                if trade.exit_time.tz_convert({lim_tz}).date() == today:",
                      "                    realized = realized + trade.pl"]
        if count:
            lines += [f"            if entries >= {py_literal(lim['max_trades_per_day'])}:", "                return"]
        if lim.get("daily_loss_usd"):
            lines += [f"            if realized <= -{py_literal(lim['daily_loss_usd'])}:", "                return"]
        if lim.get("daily_loss_pct"):
            lines += [f"            if realized <= -({py_literal(lim['daily_loss_pct'])} / 100.0) * self.qw_day_equity:",
                      "                return"]
    first = True
    for en, side_ in ((r.get("entry"), "long"), (r.get("short_entry"), "short")):
        if not en:
            continue
        lines.append(f"            {'if' if first else 'elif'} {_rule_expr(w, en['when'])}:")
        lines += _entry_block(w, en, side_, "                ")
        first = False
    return "\n".join(lines) + "\n"


# ---- the kit's file: the definition, then its code ----

def kit_code(d: dict) -> str:
    """The definition's canonical text in a two-line header, a blank line, then the code it generates."""
    code = generate_code(d)
    return f"{KIT_HEADER}\n{_DEF_PREFIX}{canonical(d)}\n\n{code}"


NOT_KIT_CODE = "This file has no qw.rule/1 header from `qwk typed-rule code`. Nothing was read."
EDITED = ("The code below the definition is not what the definition generates: it was changed after it was written, so it "
          "is no longer this definition. Nothing was read. Write it again from the definition with `qwk typed-rule code`.")


def read_kit_code(text: str) -> str:
    """The canonical text of the definition a kit file holds. Refused when the header is missing or does not validate,
    or when the code below it is not exactly what that definition generates."""
    lines = text.split("\n", 3)
    if len(lines) < 4 or lines[0] != KIT_HEADER or not lines[1].startswith(_DEF_PREFIX) or lines[2] != "":
        raise Refused(NOT_KIT_CODE)
    raw = lines[1][len(_DEF_PREFIX):]
    try:
        d = loads_refusing_duplicates(raw)
    except ValueError:
        raise Refused(NOT_KIT_CODE)
    errs = validate(d)
    if errs:
        raise Refused(f"The definition in this file does not validate ({first_error(errs)}). "
                      "Nothing was read.")
    if canonical(d) != raw:
        raise Refused("The definition in this file is not in canonical form, so it was edited by hand. Nothing was read.")
    if generate_code(d) != lines[3]:
        raise Refused(EDITED)
    return raw
