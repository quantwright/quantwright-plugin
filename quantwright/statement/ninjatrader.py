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
"""A NinjaTrader "Trades" grid export as round trips: a Python port of /check's lib/check/parsers/ninjatrader.ts (itself
tilt-check's ninjatrader.py `load_trades`). English and Korean headers. Times are the PC's clock: `utc_offset_minutes`
says which, and None leaves them as the file has them (flagged).
"""
from __future__ import annotations

import re

from . import js
from . import text as T
from .fills import merge_split_rows, settle_costs, to_statement
from .rules import reason_words

NT_HEADERS = {
    "instrument": ["Instrument", "종목"], "account": ["Account", "계좌"], "marketPos": ["Market pos.", "매매구분"],
    "qty": ["Qty", "수량"], "entryPrice": ["Entry price", "진입가"], "exitPrice": ["Exit price", "청산가격"],
    "entryTime": ["Entry time", "진입시간"], "exitTime": ["Exit time", "청산시간"], "profit": ["Profit", "익절"],
    "commission": ["Commission", "수수료"],
}
FEES = ["Clearing fee", "Exchange fee", "IB fee", "NFA fee", "Other fee", "Fees"]
LONG = {"long", "매수"}
SHORT = {"short", "매도"}
WORDS = [T.norm(n) for names in NT_HEADERS.values() for n in names]


def ninja_table(text: str):
    t = T.table_with(T.csv_lines(text)[0], WORDS, 5)
    if not t:
        return None
    need = ("instrument", "marketPos", "qty", "entryTime", "exitTime", "profit")
    return t if all(T.column(t[0], *NT_HEADERS[k]) >= 0 for k in need) else None


def offset_label(minutes: int) -> str:
    a = abs(minutes)
    return f"UTC{'-' if minutes < 0 else '+'}{a // 60:02d}:{a % 60:02d}"


def _cost(r: list, i: int) -> float:
    v = abs(T.money(T.cell(r, i))) if i >= 0 else 0
    return v if js.finite(v) else 0


def parse(text: str, utc_offset_minutes):
    table = ninja_table(text)
    if not table:
        return None
    header, raw = table
    c = {k: T.column(header, *NT_HEADERS[k]) for k in NT_HEADERS}
    fees = [i for i in (T.column(header, f) for f in FEES) if i >= 0]
    rows = [r for r in raw if any(x != "" for x in r)]
    cells = []
    for r in rows:
        cells += [T.cell(r, c["entryTime"]), T.cell(r, c["exitTime"])]
    order, ambiguous = T.day_order_of(cells)
    reasons = {"statement.no_close_time": 0, "statement.unreadable_time": 0, "statement.unreadable_pnl": 0,
               "statement.unreadable_direction": 0}
    trips, times, paid = [], [], []
    for r in rows:
        if js.trim(T.cell(r, c["exitTime"])) == "":
            reasons["statement.no_close_time"] += 1
            continue
        e, x = T.parse_time(T.cell(r, c["entryTime"]), order), T.parse_time(T.cell(r, c["exitTime"]), order)
        if not e or not x:
            reasons["statement.unreadable_time"] += 1
            continue
        profit = T.money(T.cell(r, c["profit"]))
        if not js.finite(profit):
            reasons["statement.unreadable_pnl"] += 1
            continue
        pos = js.trim(T.cell(r, c["marketPos"])).lower()
        if pos not in LONG and pos not in SHORT:
            reasons["statement.unreadable_direction"] += 1
            continue
        qty = T.plain(T.cell(r, c["qty"]))
        contract = js.trim(T.cell(r, c["instrument"]))
        com, *rest = [_cost(r, i) for i in (c["commission"], *fees)]
        cost = com + sum(rest)
        paid.append((com, cost))
        times.append(x)
        trips.append({
            "account": (T.cell(r, c["account"]) if c["account"] < len(r) else "?") if c["account"] >= 0 else "?",
            "contract": contract, "root": re.split(js.WS_CLASS + "+", contract)[0].upper(),
            "dir": 1 if pos in LONG else -1,
            "qty": int(qty) if js.finite(qty) and qty > 0 else 1,
            "entryTime": T.stamp(e, utc_offset_minutes), "exitTime": T.stamp(x, utc_offset_minutes),
            "entryPrice": T.plain(T.cell(r, c["entryPrice"])), "exitPrice": T.plain(T.cell(r, c["exitPrice"])),
            "profit": profit, "commission": cost,
        })
    basis = settle_costs(trips, paid)
    skipped = sum(reasons.values())
    read = len(rows) - skipped
    flags = ["times are your PC's clock" if utc_offset_minutes is None
             else f"times moved from your PC's clock ({offset_label(utc_offset_minutes)}) to UTC"]
    if c["commission"] < 0:
        flags.append("commission not in file")
    if basis.startswith("after"):
        flags.append("the Profit column is after commission, so it is not taken off again")
    if basis == "unknown":
        flags.append("we couldn't tell whether the Profit column is before or after commission: we took commission off, so compare the "
                     "total with NinjaTrader's")
    if ambiguous:
        flags.append("dates read month first (9/2/2026 is 2 September)")
    return {"format": "ninjatrader",
            "statement": to_statement(merge_split_rows(trips), len(trips), times, c["commission"] >= 0,
                                      c["entryPrice"] >= 0 and c["exitPrice"] >= 0),
            "rowsRead": read, "rowsTotal": len(rows),
            "skippedLine": T.skipped_line(read, len(rows), reason_words(reasons)), "flags": flags}
