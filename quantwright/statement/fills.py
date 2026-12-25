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
"""Fills paired first in, first out into round trips, and the dollar value per point of the contracts we know.

A Python port of /check's lib/check/parsers/fills.ts (itself tilt-check's tradovate.pair_fills and
ninjatrader.merge_split_rows), and of bridge.ts's `toStatement`. Times are "YYYY-MM-DD HH:MM:SS" and sort as text.
"""
from __future__ import annotations

import re

from . import js
from .text import clock_of

POINT_VALUE = {
    "MNQ": 2, "NQ": 20, "MES": 5, "ES": 50, "MYM": 0.5, "YM": 5, "M2K": 5, "RTY": 50, "MGC": 10, "GC": 100, "MCL": 100,
    "CL": 1000, "SIL": 1000, "SI": 5000, "MHG": 2500, "HG": 25000, "NG": 10000, "ZB": 1000, "ZN": 1000, "ZF": 1000,
    "ZC": 50, "ZS": 50, "ZW": 50, "6E": 125000, "6B": 62500, "6J": 12500000, "6A": 100000, "6C": 100000,
}
_ROOT = re.compile(r"([A-Z0-9]+?)([FGHJKMNQUVXZ]\d{1,2})?", re.A)


def root_symbol(contract: str) -> str:
    """'MNQZ6' is 'MNQ', 'ESH27' is 'ES', 'MNQ DEC26' is 'MNQ'."""
    c = re.split(js.WS_CLASS + "+", js.trim(contract).upper())[0]
    m = _ROOT.fullmatch(c)
    return m[1] if m else c


def pair_fills(fills: list[dict], point_value) -> tuple[list[dict], int]:
    """Walks fills in time order per account and contract; returns (round trips, lots never closed)."""
    groups: dict = {}
    for f in fills:
        groups.setdefault((f["account"], f["contract"]), []).append(f)
    done, open_ = [], 0
    for g in groups.values():
        g.sort(key=lambda f: (f["time"], f["seq"]))
        lots, made = [], []
        for f in g:
            left = f["qty"]
            per_fill = f["commission"] / max(f["qty"], 1)
            pv = point_value(f)
            while left > 0 and lots and lots[0]["dir"] != f["side"]:
                lot = lots[0]
                n = min(left, lot["left"])
                won = (f["price"] - lot["entryPrice"]) * lot["dir"] * n * pv
                lot["profit"] += won
                lot["exitValue"] += f["price"] * n
                lot["closed"] += n
                lot["exitTime"] = f["time"]
                lot["commission"] += per_fill * n
                lot["exits"].append({"time": f["time"], "qty": n, "price": f["price"], "profit": won,
                                     "commission": (lot["perLot"] + per_fill) * n})
                left -= n
                lot["left"] -= n
                if lot["left"] == 0:
                    lots.pop(0)
            if left > 0:
                lot = {"dir": f["side"], "qty": left, "closed": 0, "left": left, "account": f["account"],
                       "contract": f["contract"], "root": f["root"], "entryTime": f["time"], "entryPrice": f["price"],
                       "exitTime": "", "exitValue": 0, "profit": 0, "commission": per_fill * left,
                       "perLot": per_fill, "exits": []}
                made.append(lot)
                lots.append(lot)
        for lot in made:
            if lot["closed"] == lot["qty"]:
                done.append(lot)
            else:
                open_ += 1

    def r2(n):
        return js.js_round(n * 100) / 100

    def exits(x):
        """The lot's exits in cents; the last one takes what rounding left, so they add up to the lot."""
        *first, last = x["exits"]
        for k in ("profit", "commission"):
            left = r2(x[k])
            for e in first:
                e[k] = r2(e[k])
                left -= e[k]
            last[k] = r2(left) if first else left
        return x["exits"]
    return [{"account": x["account"], "contract": x["contract"], "root": x["root"], "dir": x["dir"], "qty": x["qty"],
             "entryTime": x["entryTime"], "exitTime": x["exitTime"], "entryPrice": x["entryPrice"],
             "exitPrice": x["exitValue"] / x["closed"], "profit": r2(x["profit"]), "commission": r2(x["commission"]),
             "exits": exits(x)}
            for x in done], open_


def _already_taken(t: dict, com: float, cost: float, value: float, known: bool) -> str | None:
    """What one row says of its profit: "before" costs, "after commission" or "after all", "" when its prices fit none of them. None when it
    can't say: two of them fit, or its value per point is only taken to be 1 and the price move is worth next to nothing at that."""
    before = (t["exitPrice"] - t["entryPrice"]) * t["dir"] * t["qty"] * value
    if not known and abs(before) < 0.02:  # 0.01 lots of a currency pair: what fits here fits by chance
        return None
    near = [k for k, v in (("before", before), ("after commission", before - com), ("after all", before - cost)) if abs(v - t["profit"]) < 0.011]
    # Without a commission or without other fees two of them are the same amount: "after commission" then says nothing of its own
    own = [k for k in near if k != "after commission" or (com > 0 and com != cost)]
    return own[0] if len(own) == 1 else None if own else ""


def settle_costs(trips: list[dict], paid: list[tuple[float, float]]) -> str:
    """Whether a file's profit column is before or after its costs, told from the file's own prices: price move x size x value per point
    is the profit before costs. `paid`: each trip's (commission, commission and fees). The statement adds the costs itself, so a profit the
    file writes after them gets them back here. Returns "before", "after commission", "after all" or "unknown" (then nothing is changed).
    One column has one meaning: more than half the rows that can say must say it, and none anything else. The contracts whose value per point we
    know speak first; without any, those worth `value` a point (shares), and then at least two rows."""
    if not any(cost > 0 for _, cost in paid):
        return "before"
    known, taken = [], []
    for t, (com, cost) in zip(trips, paid):
        value = POINT_VALUE.get(t["root"])
        if cost > 0 and (value or t.get("value")):
            (known if value else taken).append(_already_taken(t, com, cost, value or t["value"], bool(value)))
    rows = [x for x in known or taken if x is not None]
    said = [x for x in rows if x]
    basis = said[0] if len(set(said)) == 1 and 2 * len(said) > len(rows) and len(said) >= (1 if known else 2) else "unknown"
    if basis in ("after commission", "after all"):
        for t, p in zip(trips, paid):
            t["profit"] = js.js_round((t["profit"] + p[basis == "after all"]) * 100) / 100
    return basis


def _weighted(a: float, qa: float, b: float, qb: float) -> float:
    return a if a == b else (a * qa + b * qb) / (qa + qb)


def _exits(t: dict) -> list[dict]:
    return t.get("exits") or [{"time": t["exitTime"], "qty": t["qty"], "price": t["exitPrice"], "profit": t["profit"],
                               "commission": t["commission"]}]


def merge_split_rows(trips: list[dict]) -> list[dict]:
    """Rows with one entry time fold into one trade (a scale-out is one decision), sorted by entry then exit time.

    The money adds up; the prices are the fills' own, weighted by size, never worked back from the money. `exits` keeps
    each exit's time, size, price and money."""
    merged: dict = {}
    for t in sorted(trips, key=lambda t: (t["entryTime"], t["exitTime"])):
        key = (t["account"], t["root"], t["dir"], t["entryTime"])
        m = merged.get(key)
        if m is None:
            merged[key] = {**t, "exits": _exits(t)}
        else:
            m["exits"] = m["exits"] + _exits(t)
            for k in ("entryPrice", "exitPrice"):
                m[k] = _weighted(m[k], m["qty"], t[k], t["qty"])
            m["qty"] += t["qty"]
            if t["exitTime"] > m["exitTime"]:
                m["exitTime"] = t["exitTime"]
            m["profit"] += t["profit"]
            m["commission"] += t["commission"]
    return sorted(merged.values(), key=lambda t: (t["entryTime"], t["exitTime"]))


def _closes(t: dict, whole: float, clock) -> list[dict]:
    """The exits, one per time: what closed in the same second is one step of the balance. A part's cost keeps its sign
    (rounding can leave the last one a credit). With one exit time the money is exactly the trade's. A file without seconds
    keeps every part, for check.steps_of to add up or keep apart."""
    sign = -1 if t["commission"] > 0 else 1
    parts = [{"time": e["time"], "net": e["profit"] + sign * e["commission"]} for e in _exits(t)]
    if clock and len(parts) > 1:
        return parts
    at: dict = {}
    for p in parts:
        at[p["time"]] = at.get(p["time"], 0) + p["net"]
    return [{"time": k, "net": v} for k, v in at.items()] if len(at) > 1 else [{"time": t["exitTime"], "net": whole}]


def to_statement(trips: list[dict], raw_rows: int, times: list[dict], has_commission: bool, has_prices: bool, open_: int = 0) -> dict:
    """bridge.ts: round trips to /check's Statement. Commission is signed, as MetaTrader writes it. `closes` holds
    the time and money of each exit time, as for MetaTrader. A `dir` of 0 (it can't be told) is a `side` of None.
    `times`: the close times as the reader read them (text.clock_of)."""
    clock = clock_of(times)
    trades = []
    for i, t in enumerate(trips):
        commission = 0 if t["commission"] == 0 else -abs(t["commission"])
        trades.append({
            "id": str(i + 1), "instrument": t["root"], "side": {1: "buy", -1: "sell"}.get(t["dir"]),
            "openTime": t["entryTime"], "closeTime": t["exitTime"], "lots": t["qty"],
            "openPrice": t["entryPrice"] if js.finite(t["entryPrice"]) else None,
            "closePrice": t["exitPrice"] if js.finite(t["exitPrice"]) else None,
            "stop": None, "profit": t["profit"], "commission": commission, "swap": 0, "taxes": 0,
            "closes": _closes(t, t["profit"] + commission, clock.get("clock")),
        })
    return {"trades": trades, "folded": max(0, raw_rows - len(trades)), "unlinked": 0,
            "skipped": {"balance": 0, "pending": 0, "open": open_, "other": 0},
            "has": {"prices": has_prices, "stop": False, "commission": has_commission, "swap": False, "taxes": False}, **clock}
