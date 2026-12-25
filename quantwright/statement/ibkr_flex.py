# SPDX-License-Identifier: MIT
# Adapted from csingley/ibflex@9cfc26c574b1, MIT, (c) 2017 Christopher Singley
#
# Copyright (c) 2017 Christopher Singley
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
# documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
# rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
# persons to whom the Software is furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
# Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
# WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
# COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
# OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""An IBKR Activity Flex Query (XML), Trades section only, as round trips.

A Python port of /check's lib/check/parsers/ibkrFlex.ts (itself a port of ibflex's Trades reading). Report-only: the
account-information block (name, account number, address) is dropped before anything reads the text; the accountId of a
trade only keeps two accounts apart. No Flex Web Service token is ever asked for: the user downloads the file.
"""
from __future__ import annotations

import re

from . import js
from . import text as T
from .fills import merge_split_rows, pair_fills, to_statement
from .rules import reason_words
from .errors import KitError

NO_TRADES_TEXT = ("This Flex statement has no Trades section. In your Flex Query, tick Trades and export again. "
                  "Nothing was uploaded.")
_ENT = re.compile(r"&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos);", re.I | re.A)
_ATTR = re.compile(r"""([A-Za-z_][\w.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.A)
_FLEX_TIME = re.compile(r"^(\d{4})-?(\d{2})-?(\d{2})(?:[;, T]+(\d{2}):?(\d{2}):?(\d{2}))?$", re.A)
_NUM = re.compile(r"^[-+]?\d*\.?\d+(e[-+]?\d+)?$", re.I | re.A)


def _unescape(s: str) -> str:
    def rep(m):
        k = m[1].lower()
        named = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
        if k in named:
            return named[k]
        return chr(int(k[2:], 16) if k[1] == "x" else int(k[1:], 10))
    return _ENT.sub(rep, s)


def _attributes(tag: str) -> dict:
    return {m[1]: _unescape(m[2] if m[2] is not None else (m[3] or "")) for m in _ATTR.finditer(tag)}


def _flex_time(raw: str):
    m = _FLEX_TIME.fullmatch(js.trim(raw))
    if not m:
        return None
    mo, d = int(m[2]), int(m[3])
    h, mi, sec = (int(m[4]), int(m[5]), int(m[6])) if m[4] is not None else (0, 0, 0)
    if mo < 1 or mo > 12 or d < 1 or d > 31 or h > 23 or mi > 59 or sec > 59:
        return None
    return {"y": int(m[1]), "mo": mo, "d": d, "h": h, "mi": mi, "s": sec, "shown": T.shown(m[4], m[6])}


def _num(v) -> float:
    if v is None or js.trim(v) == "":
        return js.NAN
    return js.number(v) if _NUM.search(js.trim(v)) else js.NAN


def _read(text: str) -> tuple:
    """(round trips, the rows they came from, why rows were left out, lots never closed, the times as read)."""
    if re.search(r"<!ENTITY", text, re.I):
        raise KitError("We couldn't read this file as an IBKR Flex statement. Nothing was uploaded.")
    body = re.sub(r"<AccountInformation\b[^>]*?(?:/>|>[\s\S]*?</AccountInformation\s*>)", "", text, flags=re.I)
    if not re.search(r"<Trades\b", body, re.I):
        raise KitError(NO_TRADES_TEXT)
    section = "\n".join(m[0] for m in re.finditer(r"<Trades\b[\s\S]*?(?:</Trades\s*>|\Z)", body, re.I))

    def tag(name):
        return [_attributes(m[1]) for m in re.finditer(rf"<{name}\b([^>]*?)/?>", section, re.I)]
    source = [a for a in tag("Trade") if not a.get("levelOfDetail") or re.fullmatch("execution", a["levelOfDetail"], re.I)]
    if not source:
        source = [a for a in tag("Order") if re.fullmatch("order", a.get("levelOfDetail", "order"), re.I)]
    reasons = {"statement.no_close_time": 0, "statement.unreadable_time": 0, "statement.unreadable_fill": 0}
    fills, times = [], []
    for seq, a in enumerate(source):
        dtv = a.get("dateTime")
        when = _flex_time(dtv if dtv is not None else "")
        if when is None and not dtv:
            when = _flex_time(a.get("tradeDate", ""))
        bs = a.get("buySell", "")
        side = 1 if re.match("buy", bs, re.I) else -1 if re.match("sell", bs, re.I) else 0
        qty = abs(_num(a.get("quantity")))
        price = _num(a.get("tradePrice"))
        if not when:
            raw = dtv if dtv is not None else a.get("tradeDate", "")
            reasons["statement.no_close_time" if js.trim(raw) == "" else "statement.unreadable_time"] += 1
        elif side == 0 or not (qty > 0) or not js.finite(price):
            reasons["statement.unreadable_fill"] += 1
        else:
            sym = a.get("symbol") if "symbol" in a else a.get("underlyingSymbol", "?")
            symbol = js.trim(sym).upper()
            com = abs(_num(a.get("ibCommission")))
            mult = _num(a.get("multiplier"))
            times.append(when)
            fills.append({"account": a.get("accountId", "?"),
                          "contract": f"{symbol}#{a['conid']}" if a.get("conid") else symbol, "root": symbol,
                          "time": T.stamp(when, None), "side": side, "qty": qty, "price": price,
                          "commission": com if js.finite(com) and com != 0 else 0,
                          "multiplier": mult if mult > 0 else 1, "seq": seq})
    trips, open_ = pair_fills(fills, lambda f: f["multiplier"])
    return trips, source, reasons, open_, times


def trade_rows(text: str) -> list[dict]:
    """A DATA-CONTRACT.md trade list: one row per exit, and the exits of one trade share its entry time and price."""
    return [{"entry_ts": t["entryTime"], "exit_ts": e["time"], "side": "long" if t["dir"] > 0 else "short",
             "qty": e["qty"], "entry_price": t["entryPrice"], "exit_price": e["price"], "symbol": t["root"],
             "pnl": e["profit"] - e["commission"]}
            for t in merge_split_rows(_read(text)[0]) for e in t["exits"]]


def parse(text: str) -> dict:
    trips, source, reasons, open_, times = _read(text)
    reasons["statement.no_close_time"] += open_
    skipped = sum(reasons.values())
    read = max(0, len(source) - skipped)
    if not trips and not source:
        raise KitError("This Flex statement has a Trades section with no trades in it. Nothing was uploaded.")
    return {"format": "ibkr_flex",
            "statement": to_statement(merge_split_rows(trips), len(trips), times, any("ibCommission" in a for a in source),
                                      True, open_),
            "rowsRead": read, "rowsTotal": len(source),
            "skippedLine": T.skipped_line(read, len(source), reason_words(reasons)), "flags": []}
