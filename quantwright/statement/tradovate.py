# SPDX-License-Identifier: MIT
# Adapted from ssap-pa/tilt-check@aa43eb788d96, MIT, (c) 2026 ssap-pa
#
# MIT License
#
# Copyright (c) 2026 ssap-pa
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""A Tradovate export as round trips: a Python port of /check's lib/check/parsers/tradovate.ts (itself tilt-check's
tradovate.py). Performance (one row per closed round trip) and Orders or Fills (one row per fill, paired first in,
first out). Commission is 0 unless a Commission column exists.
"""
from __future__ import annotations

import math

from . import js
from . import text as T
from .fills import POINT_VALUE, merge_split_rows, pair_fills, root_symbol, to_statement
from .rules import reason_words

PERFORMANCE = ["boughttimestamp", "soldtimestamp", "buyprice", "sellprice", "pnl", "qty"]
FILLS = ["contract", "bs", "action", "side", "filledqty", "qty", "quantity", "avgfillprice", "fillprice", "avgprice",
         "price", "filltime", "timestamp", "datetime"]


def performance_table(text: str):
    t = T.table_with(T.csv_lines(text)[0], PERFORMANCE, 4)
    return t if t and T.column(t[0], "boughtTimestamp") >= 0 and T.column(t[0], "soldTimestamp") >= 0 else None


def fills_table(text: str):
    t = T.table_with(T.csv_lines(text)[0], FILLS, 4)
    if not t:
        return None
    h = t[0]
    ok = (T.column(h, "Contract", "symbol") >= 0 and T.column(h, "B/S", "Action", "Side") >= 0 and
          T.column(h, "Filled Qty", "filledQty", "Qty", "Quantity") >= 0)
    return t if ok else None


def parse(text: str):
    perf = performance_table(text)
    table = perf or fills_table(text)
    if not table:
        return None
    return _from_performance(*perf) if perf else _from_fills(*table)


def _acc(r, i):
    return (T.cell(r, i) if i < len(r) else "?") if i >= 0 else "?"


def _cost(r, i):
    if i < 0:
        return 0
    v = abs(T.money(T.cell(r, i)))
    return v if js.finite(v) and v != 0 else 0


SAME_SECOND = ("{n} bought and sold in the same second: the file doesn't show which came first, so {it} counted without a direction or "
               "an entry and exit price")


def _ids_in_time_order(fills) -> bool:
    """Whether a lower fill id always means an earlier time. `fills`: (id, time) of every fill in the file. Ids Tradovate gave out of order
    inside one second wouldn't show here, and the direction could then be wrong."""
    first, last = {}, {}
    for fid, t in fills:
        first[t], last[t] = min(first.get(t, fid), fid), max(last.get(t, fid), fid)
    times = sorted(first)
    return all(last[a] < first[b] for a, b in zip(times, times[1:]))


def _from_performance(header, raw):
    c = {"sym": T.column(header, "symbol", "Contract"), "qty": T.column(header, "qty"),
         "buy": T.column(header, "buyPrice"), "sell": T.column(header, "sellPrice"), "pnl": T.column(header, "pnl"),
         "bt": T.column(header, "boughtTimestamp"), "st": T.column(header, "soldTimestamp"),
         "acc": T.column(header, "account"), "com": T.column(header, "commission"),
         "bid": T.column(header, "buyFillId"), "sid": T.column(header, "sellFillId")}
    if c["sym"] < 0 or c["pnl"] < 0:
        return None
    rows = [r for r in raw if any(x != "" for x in r)]
    cells = []
    for r in rows:
        cells += [T.cell(r, c["bt"]), T.cell(r, c["st"])]
    order, ambiguous = T.day_order_of(cells)
    reasons = {"statement.no_close_time": 0, "statement.unreadable_time": 0, "statement.unreadable_pnl": 0}
    trips, ids, times = [], [], []
    for r in rows:
        b_raw, s_raw = T.cell(r, c["bt"]), T.cell(r, c["st"])
        if js.trim(b_raw) == "" or js.trim(s_raw) == "":
            reasons["statement.no_close_time"] += 1
            continue
        b, s = T.parse_time(b_raw, order), T.parse_time(s_raw, order)
        if not b or not s:
            reasons["statement.unreadable_time"] += 1
            continue
        pnl = T.money(T.cell(r, c["pnl"]))
        if not js.finite(pnl):
            reasons["statement.unreadable_pnl"] += 1
            continue
        bs, ss = T.stamp(b, None), T.stamp(s, None)
        fid = [int(v) if (v := js.trim(T.cell(r, c[k]))).isdecimal() else None for k in ("bid", "sid")]
        ids.append(fid if None not in fid and fid[0] != fid[1] else None)
        long = bs <= ss
        buy, sell = T.plain(T.cell(r, c["buy"])), T.plain(T.cell(r, c["sell"]))
        contract = js.trim(T.cell(r, c["sym"]))
        qty = T.plain(T.cell(r, c["qty"]))
        times.append(s if long else b)
        trips.append({"account": _acc(r, c["acc"]), "contract": contract, "root": root_symbol(contract),
                      "dir": 1 if long else -1, "qty": int(qty) if js.finite(qty) and qty > 0 else 1,
                      "entryTime": bs if long else ss, "exitTime": ss if long else bs,
                      "entryPrice": buy if long else sell, "exitPrice": sell if long else buy,
                      "profit": pnl, "commission": _cost(r, c["com"])})
    unknown = 0
    if any(t["entryTime"] == t["exitTime"] for t in trips):  # only the ids can tell which of the two came first
        when = [(t["entryTime"], t["exitTime"])[::t["dir"]] for t in trips]  # bought, sold
        rest = {x for t, w in zip(trips, when) if t["entryTime"] != t["exitTime"] for x in w}  # three times: more than one row's own order
        told = len(rest) >= 3 and None not in ids and _ids_in_time_order([x for i, w in zip(ids, when) for x in zip(i, w)])
        for t, i in zip(trips, ids):
            if t["entryTime"] != t["exitTime"]:
                continue
            if not told:
                unknown += 1
                t.update(dir=0, entryPrice=math.nan, exitPrice=math.nan)
            elif i[1] < i[0]:  # sold first
                t.update(dir=-1, entryPrice=t["exitPrice"], exitPrice=t["entryPrice"])
    return _finish(trips, times, len(rows), reasons, c["com"] >= 0, ambiguous, merge_split_rows(trips),
                   c["buy"] >= 0 and c["sell"] >= 0, 0,
                   [SAME_SECOND.format(n="1 row was" if unknown == 1 else f"{unknown} rows were", it="it is" if unknown == 1 else "they are")]
                   if unknown else [])


def _from_fills(header, raw):
    c = {"sym": T.column(header, "Contract", "symbol"), "bs": T.column(header, "B/S", "Action", "Side"),
         "qty": T.column(header, "Filled Qty", "filledQty", "Qty", "Quantity"),
         "price": T.column(header, "Avg Fill Price", "avgPrice", "decimalFillAvg", "Fill Price", "Price"),
         "when": T.column(header, "Fill Time", "Timestamp", "Date/Time"), "status": T.column(header, "Status"),
         "acc": T.column(header, "Account"), "com": T.column(header, "Commission")}
    if c["price"] < 0 or c["when"] < 0:
        return None
    rows = [r for r in raw if any(x != "" for x in r) and (c["status"] < 0 or T.norm(T.cell(r, c["status"])) == "filled")]
    order, ambiguous = T.day_order_of([T.cell(r, c["when"]) for r in rows])
    reasons = {"statement.no_close_time": 0, "statement.unreadable_time": 0, "statement.unreadable_fill": 0,
               "statement.unknown_contract": 0}
    fills, times = [], []
    for seq, r in enumerate(rows):
        when = T.parse_time(T.cell(r, c["when"]), order)
        first = T.norm(T.cell(r, c["bs"])[:1])
        side = 1 if first == "b" else -1 if first == "s" else 0
        qty = T.plain(T.cell(r, c["qty"]))
        price = T.plain(T.cell(r, c["price"]))
        contract = js.trim(T.cell(r, c["sym"]))
        if js.trim(T.cell(r, c["when"])) == "":
            reasons["statement.no_close_time"] += 1
        elif not when:
            reasons["statement.unreadable_time"] += 1
        elif side == 0 or not (qty > 0) or not js.finite(price):
            reasons["statement.unreadable_fill"] += 1
        elif root_symbol(contract) not in POINT_VALUE:
            reasons["statement.unknown_contract"] += 1
        else:
            times.append(when)
            fills.append({"account": _acc(r, c["acc"]), "contract": contract, "root": root_symbol(contract),
                          "time": T.stamp(when, None), "side": side, "qty": qty, "price": price,
                          "commission": _cost(r, c["com"]), "multiplier": 1, "seq": seq})
    trips, open_ = pair_fills(fills, lambda f: POINT_VALUE[f["root"]])
    reasons["statement.no_close_time"] += open_
    return _finish(trips, times, len(rows), reasons, c["com"] >= 0, ambiguous, merge_split_rows(trips), True, open_)


def _finish(raw_trips, times, total, reasons, has_commission, ambiguous, trades, prices, open_, said=()):
    skipped = sum(reasons.values())
    read = max(0, total - skipped)
    flags = []
    if not has_commission:
        flags.append("commission not in file")
    if ambiguous:
        flags.append("dates read month first (10/01/2026 is 1 October)")
    flags += said
    return {"format": "tradovate",
            "statement": to_statement(trades, len(raw_trips), times, has_commission, prices, open_),
            "rowsRead": read, "rowsTotal": total,
            "skippedLine": T.skipped_line(read, total, reason_words(reasons)), "flags": flags}
