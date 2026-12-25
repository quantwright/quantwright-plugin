# SPDX-License-Identifier: MIT
"""Generic statement CSVs, named for no broker: one row per fill (executions) or one row per closed round trip.

Executions are paired first in, first out by fills.py, the way a Tradovate Orders or Fills export is. Closed positions
are read as round trips, the way a Tradovate Performance export is. The two are told apart by their columns. The
delimiter is comma or semicolon. Dates are ISO, day first or month first; a day above 12 settles which, and when no
date does, the reader stops and asks (--date-order dmy|mdy) rather than guess. Times are kept as the file writes them.
"""
from __future__ import annotations

import re

from . import js
from . import text as T
from .errors import KitError
from .fills import _ROOT, POINT_VALUE, merge_split_rows, pair_fills, root_symbol, settle_costs, to_statement
from .rules import reason_words

# Header words (T.norm form) per field.
ALIASES = {
    "when": ["time", "date", "datetime", "timestamp", "filltime", "filldate", "executiontime", "executiondate",
             "exectime", "executedat", "filledat", "tradetime", "tradedate", "dateandtime", "transactiontime"],
    "open": ["opentime", "opendate", "opendatetime", "opened", "openedat", "timeopened", "entrytime", "entrydate",
             "entrydatetime", "openingtime"],
    "close": ["closetime", "closedate", "closedatetime", "closed", "closedat", "timeclosed", "exittime", "exitdate",
              "exitdatetime", "closingtime"],
    "symbol": ["symbol", "ticker", "instrument", "contract", "market", "asset", "product", "item", "security"],
    "side": ["side", "direction", "action", "bs", "buysell", "type", "longshort", "positiontype", "openingdirection"],
    "qty": ["quantity", "qty", "size", "volume", "shares", "lots", "contracts", "units", "filledqty", "closingquantity"],
    "price": ["price", "fillprice", "avgprice", "avgfillprice", "executionprice", "tradeprice", "filledprice"],
    "entry": ["entryprice", "openprice", "openingprice", "avgentryprice", "pricein", "buyprice"],
    "exit": ["exitprice", "closeprice", "closingprice", "avgexitprice", "priceout", "sellprice"],
    "pnl": ["pnl", "pl", "profit", "profitloss", "profitandloss", "netpnl", "netpl", "netprofit", "realizedpnl",
            "realisedpnl", "realizedpl", "result", "gain", "grosspnl", "net", "netusd", "neteur", "netgbp"],
    "fee": ["commission", "commissions", "comm", "fee", "fees", "brokerage", "charges"],
}
LAYOUTS = {
    "executions": {"fields": ["when", "symbol", "side", "qty", "price", "fee"], "need": ["when", "symbol", "side", "qty", "price"]},
    "closed": {"fields": ["open", "close", "symbol", "side", "qty", "entry", "exit", "pnl", "fee"],
               "need": ["open", "close", "symbol", "side", "qty", "pnl"]},
}
WORDS = {"when": "time or date", "open": "open time", "close": "close time", "symbol": "symbol", "side": "side or direction",
         "qty": "quantity", "price": "price", "entry": "entry price", "exit": "exit price", "pnl": "P&L",
         "fee": "commission or fees"}
ORDERS = {"dmy": "day-first", "mdy": "month-first"}
DATE_ORDER_FLAG = "--date-order"  # the one name: qwk's argparse flag and every message that tells the user about it


def _word(header: str) -> str:
    """A header cell as one word, without a clock in brackets: cTrader writes "Opening time (UTC+2)"."""
    return T.norm(re.sub(r"\(utc[^)]*\)", "", header, flags=re.I))


def _map(header: list[str], layout: str) -> dict:
    words = [_word(h) for h in header]
    cols, used = {}, set()
    for f in LAYOUTS[layout]["fields"]:
        for k, w in enumerate(words):
            if k not in used and w in ALIASES[f]:
                cols[f] = k
                used.add(k)
                break
    return cols


def _known_words() -> set:
    from .mt import HEADER
    return set(HEADER)


def _find(lines):
    """(layout, header index, columns) of the best header line within the first 40 lines, or None."""
    best = None
    for at in range(min(len(lines), 40)):
        words = [_word(c) for c in lines[at]]
        layouts = ["closed"] if "open" in _map(lines[at], "closed") and "close" in _map(lines[at], "closed") else ["executions"]
        for layout in layouts:
            cols = _map(lines[at], layout)
            hits = [f for f in cols if f != "fee"]
            if len(hits) >= 3 and "symbol" in cols and (best is None or len(hits) > best[3]):
                best = (layout, at, cols, len(hits), words)
    return best


def recognise(b: bytes, after_date_error: bool = False):
    """The (layout, header index, columns, lines, semicolon) of a generic file, or None when it is not one.

    A file the MetaTrader CSV reader already knows by every header word stays that reader's, unless it failed on a date.
    """
    if T.is_binary_container(b):
        return None
    lines, semi = T.csv_lines(T.decode_bytes(b))
    found = _find(lines)
    if not found:
        return None
    layout, at, cols, _, words = found
    own = [words[k] for f, k in cols.items() if f != "fee"]
    if not after_date_error and all(w in _known_words() for w in own):
        return None
    return layout, at, cols, lines, semi


_ISO = re.compile(r"^\d{4}[-/.]\d{1,2}[-/.]\d{1,2}")
_DMY = re.compile(r"^(\d{1,2})([/.\-])(\d{1,2})\2(\d{4})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)?\s*(?:AM|PM)?$", re.I | re.A)
_TIME = re.compile(r"[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*(AM|PM)?$", re.I | re.A)


def day_order(cells, given=None) -> tuple[str, bool]:
    """('dmy' | 'mdy', whether the user's --date-order decided it): the file's own dates first, the flag when none settles it."""
    first = second = dotted = 0
    for c in cells:
        m = _DMY.match(js.trim(c))
        if not m:
            continue
        if m[2] == ".":
            dotted += 1
        first += int(m[1]) > 12
        second += int(m[3]) > 12
    if (first or dotted) and second:
        raise KitError("Can't read the dates: some have the day first and some the month first. Nothing was read. "
                       "Export the file again with one date order.")
    if first or dotted:
        return "dmy", False
    if second:
        return "mdy", False
    if given and any(_DMY.match(js.trim(c)) for c in cells):
        return given, True
    if any(_DMY.match(js.trim(c)) for c in cells):
        raise KitError("Can't tell day-first (31/12/2026) from month-first (12/31/2026) in this file: every date has a "
                       "day of 12 or less. Nothing was read. Tell it which with --date-order dmy (day first) or "
                       "--date-order mdy (month first).")
    return "dmy", False


def _when(raw: str, order: str):
    """One date or time as parts {y, mo, d, h, mi, s, shown}; None when it is not one."""
    s = js.trim(raw)
    if _ISO.match(s):
        return T.parse_time(s)
    m = _DMY.match(s)
    if not m:
        return None
    a, b = int(m[1]), int(m[3])
    day, mon = (a, b) if order == "dmy" else (b, a)
    t = _TIME.search(s)
    h, mi, sec = (int(t[1]), int(t[2]), int(t[3] or 0)) if t else (0, 0, 0)
    if t and t[4]:
        h = (h % 12) + (12 if t[4].upper() == "PM" else 0)
    p = {"y": int(m[4]), "mo": mon, "d": day, "h": h, "mi": mi, "s": sec, "shown": T.shown(t and t[1], t and t[3])}
    return p if 1 <= mon <= 12 and 1 <= day <= 31 and h < 24 and mi < 60 and sec < 60 else None


def _number(raw: str, semicolon: bool) -> float:
    """A price, quantity or amount: '$1,234.50', '(12,5)', '1.234,50', '-3'. NaN when it is not a number."""
    t = re.sub(r"[−–]", "-", re.sub("[" + re.escape(js.WS) + "']", "", js.trim(raw)))
    if t == "":
        return js.NAN
    negative = t.startswith("(") or t.startswith("-") or t.startswith("$-") or t.startswith("$(")
    d = re.sub(r"[^0-9.,]", "", t)
    comma, dot = d.rfind(","), d.rfind(".")
    if comma >= 0 and dot >= 0:
        d = d.replace(".", "").replace(",", ".") if comma > dot else d.replace(",", "")
    elif comma >= 0:
        thousands = re.fullmatch(r"\d{1,3}(,\d{3})+", d) and not semicolon
        d = d.replace(",", "") if thousands else d.replace(",", ".", 1)
    elif dot >= 0 and semicolon and re.fullmatch(r"\d{1,3}(\.\d{3}){2,}", d):
        d = d.replace(".", "")
    v = js.number(d) if re.fullmatch(r"\d*\.?\d+|\d+\.", d) else js.NAN
    return -v if negative else v


def _side(raw: str) -> int:
    w = T.norm(raw)
    if w in ("b", "buy", "bought", "long") or w.startswith(("buy", "long")):
        return 1
    if w in ("s", "sell", "sold", "short") or w.startswith(("sell", "short")):
        return -1
    return 0


def _symbol(raw: str):
    c = re.sub(js.WS_CLASS + "+", " ", js.trim(raw)).upper()
    root = root_symbol(c)
    return c, root if root in POINT_VALUE else c


def _unknown_future(contract: str) -> bool:
    """A futures-shaped symbol (root, month code, year: 'XYZH7') whose root has no known dollar value per point."""
    first = contract.split(" ")[0]
    m = _ROOT.fullmatch(first)
    return bool(m and m[2] and m[1] not in POINT_VALUE)


def _qty(n: float):
    return int(n) if n == int(n) else n


def _fee(raw: str, semicolon: bool) -> float:
    v = abs(_number(raw, semicolon))
    return v if js.finite(v) else 0


def parse(b: bytes, date_order=None, after_date_error: bool = False):
    """The read of a generic file as the kit's usual parsed dict, or None when the file is not one."""
    if date_order not in (None, "dmy", "mdy"):
        raise KitError(f"{DATE_ORDER_FLAG} takes dmy (day first) or mdy (month first). Nothing was read.")
    found = recognise(b, after_date_error)
    if not found:
        return None
    layout, at, cols, lines, semi = found
    missing = [f for f in LAYOUTS[layout]["need"] if f not in cols]
    if missing:
        have = ", ".join(WORDS[f] for f in cols)
        raise KitError(f"Can't read this file. Missing columns: {', '.join(WORDS[f] for f in missing)}. Found: {have}.")
    header, raw = lines[at], lines[at + 1:]
    rows = [r for r in raw if any(x != "" for x in r)]
    date_cols = [cols[f] for f in (("open", "close") if layout == "closed" else ("when",))]
    order, told = day_order([T.cell(r, k) for r in rows for k in date_cols], date_order)
    cell = lambda r, f: T.cell(r, cols[f]) if f in cols else ""
    net = layout == "closed" and "pnl" in cols and _word(header[cols["pnl"]]).startswith("net")
    reasons = {"statement.no_close_time": 0, "statement.unreadable_time": 0, "statement.unreadable_pnl": 0,
               "statement.unreadable_direction": 0, "statement.unreadable_fill": 0}
    open_, basis = 0, "before"
    if layout == "executions":
        fills, unknown, times = [], [], []
        for seq, r in enumerate(rows):
            when = _when(cell(r, "when"), order)
            side, qty, price = _side(cell(r, "side")), _number(cell(r, "qty"), semi), _number(cell(r, "price"), semi)
            contract, root = _symbol(cell(r, "symbol"))
            if js.trim(cell(r, "when")) == "":
                reasons["statement.no_close_time"] += 1
            elif not when:
                reasons["statement.unreadable_time"] += 1
            elif side == 0:
                reasons["statement.unreadable_direction"] += 1
            elif not (qty > 0) or not js.finite(price) or contract == "":
                reasons["statement.unreadable_fill"] += 1
            else:
                if _unknown_future(contract) and contract not in unknown:
                    unknown.append(contract)
                times.append(when)
                fills.append({"account": "?", "contract": contract, "root": root, "time": T.stamp(when, None),
                              "side": side, "qty": qty, "price": price, "commission": _fee(cell(r, "fee"), semi),
                              "multiplier": 1, "seq": seq})
        if unknown:
            raise KitError(f"Can't read this file. Point value not known for {', '.join(unknown[:5])}: a futures "
                           "contract with no known dollar value per point, so its P&L can't be counted. Nothing was read.")
        trips, open_ = pair_fills(fills, lambda f: POINT_VALUE.get(f["root"], 1))
        for t in trips:
            t["qty"] = _qty(t["qty"])
        reasons["statement.no_close_time"] += open_
        prices = True
    else:
        trips, times = [], []
        for r in rows:
            o_raw, c_raw = cell(r, "open"), cell(r, "close")
            side, qty = _side(cell(r, "side")), _number(cell(r, "qty"), semi)
            if js.trim(c_raw) == "" or js.trim(o_raw) == "":
                reasons["statement.no_close_time"] += 1
                continue
            o, c = _when(o_raw, order), _when(c_raw, order)
            pnl = _number(cell(r, "pnl"), semi)
            contract, root = _symbol(cell(r, "symbol"))
            if not o or not c:
                reasons["statement.unreadable_time"] += 1
            elif side == 0:
                reasons["statement.unreadable_direction"] += 1
            elif not js.finite(pnl):
                reasons["statement.unreadable_pnl"] += 1
            elif not (qty > 0) or contract == "":
                reasons["statement.unreadable_fill"] += 1
            else:
                entry, exit_ = _number(cell(r, "entry"), semi), _number(cell(r, "exit"), semi)
                times.append(c)
                trips.append({"account": "?", "contract": contract, "root": root, "dir": side, "qty": _qty(qty),
                              "entryTime": T.stamp(o, None), "exitTime": T.stamp(c, None), "entryPrice": entry,
                              "exitPrice": exit_, "profit": pnl, "commission": 0 if net else _fee(cell(r, "fee"), semi),
                              "value": 1})
        basis = settle_costs(trips, [(t["commission"], t["commission"]) for t in trips])
        prices = "entry" in cols and "exit" in cols
    skipped = sum(reasons.values())
    read = max(0, len(rows) - skipped)
    flags = []
    if net:
        flags.append("P&L is the file's net column: costs are already in it")
    elif "fee" not in cols:
        flags.append("commission not in file")
    elif basis == "after all":
        flags.append("the P&L column is after costs, so they are not taken off again")
    elif basis == "unknown":
        flags.append("it isn't clear from the prices whether the P&L column is before or after costs: they were taken off, so compare the total "
                     "with your broker's")
    if told:
        flags.append(f"dates read {ORDERS[order]}, as you told it ({DATE_ORDER_FLAG} {order})")
    return {"format": f"generic_{layout}",
            "statement": to_statement(merge_split_rows(trips), len(trips), times, "fee" in cols and not net, prices, open_),
            "rowsRead": read, "rowsTotal": len(rows),
            "skippedLine": T.skipped_line(read, len(rows), reason_words(reasons)), "flags": flags}
