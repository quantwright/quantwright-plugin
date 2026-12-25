# SPDX-License-Identifier: MIT
"""MetaTrader 4 and 5 statements (HTML) and plain trade CSVs: a Python port of /check's `readStatement`
(lib/statementCheck.ts), line for line, so both read the same file the same way.

Above the trade table it only looks for the header row and keeps nothing: the name, account, broker and server stay
out of its data. No refusal quotes a cell of the file.
"""
from __future__ import annotations

import re

from . import js
from .errors import KitError
from .text import clock_of, shown

REQUIRED = ["openTime", "closeTime", "symbol", "type", "size", "profit"]
WORDS = {"id": "position or ticket", "openTime": "open time", "closeTime": "close time", "symbol": "symbol",
         "type": "type", "size": "size", "openPrice": "open price", "closePrice": "close price", "stop": "S/L",
         "commission": "commission", "taxes": "taxes or fees", "swap": "swap", "profit": "profit", "comment": "comment"}
HEADER = {
    "time": ["openTime", "closeTime"], "opentime": ["openTime"], "closetime": ["closeTime"],
    "price": ["openPrice", "closePrice"], "openprice": ["openPrice"], "closeprice": ["closePrice"],
    "position": ["id"], "ticket": ["id"], "order": ["id"], "symbol": ["symbol"], "item": ["symbol"], "type": ["type"],
    "volume": ["size"], "size": ["size"], "lots": ["size"], "sl": ["stop"], "commission": ["commission"],
    "taxes": ["taxes"], "fee": ["taxes"], "fees": ["taxes"], "swap": ["swap"], "profit": ["profit"],
    "comment": ["comment"],
}
SECTION_END = re.compile(r"^(orders|deals|openpositions|opentrades|workingorders|results|summary|closedpl)$")
WS = js.WS_CLASS
I = re.I


def _letters(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def _decode(b: bytes) -> str:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        t = b[2:].decode("utf-16-le" if b[:2] == b"\xff\xfe" else "utf-16-be", errors="replace")
        return t
    head = b[:1024]
    if sum(1 for i, x in enumerate(head) if x == 0 and i % 2 == 1) > len(head) / 4:
        return b.decode("utf-16-le", errors="replace")
    if sum(1 for i, x in enumerate(head) if x == 0 and i % 2 == 0) > len(head) / 4:
        return b.decode("utf-16-be", errors="replace")
    t = b.decode("utf-8", errors="replace")
    return t[1:] if t[:1] == "﻿" else t  # TextDecoder drops a leading BOM


def _attribute(attrs: str, name: str) -> str:
    m = re.search(rf"\b{name}\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", attrs, I)
    if not m:
        return ""
    return m[1] if m[1] is not None else (m[2] if m[2] is not None else (m[3] or ""))


def _cell_text(html: str) -> str:
    s = re.sub(r"<[^>]*>", "", html)
    s = re.sub(r"&nbsp;|&#160;|&#xa0;", " ", s, flags=I)
    s = re.sub(r"&minus;|&#8722;|&#x2212;", "-", s, flags=I)
    s = re.sub(r"&amp;", "&", s, flags=I)
    s = re.sub(WS + "+", " ", s)
    return js.trim(s)


def _html_rows(html: str) -> list[tuple[list[str], str]]:
    clean = re.sub(r"<(script|style)\b[\s\S]*?</\1\s*>", "", html, flags=I)
    clean = re.sub(r"<!--[\s\S]*?-->", "", clean)
    rows = []
    for part in re.split(r"<tr\b", clean, flags=I)[1:]:
        m = re.search(r"</tr\s*>|</table\s*>", part, I)
        body = part if not m else part[:m.start()]
        gt = body.find(">")
        if re.search(r"\bhidden\b", _attribute(body[0:gt], "class"), I):
            continue
        cells, note = [], ""
        for c in re.finditer(r"<t[dh]\b([^>]*)>([\s\S]*?)(?=</?t[dh]\b|\Z)", body, I):
            if re.search(r"\bhidden\b", _attribute(c[1], "class"), I):
                continue
            note += " " + _attribute(c[1], "title")
            span = js.number(_attribute(c[1], "colspan"))
            span = span if js.finite(span) and span != 0 else 1
            cells.append(_cell_text(c[2]))
            cells += [""] * max(0, int(span - 1) if span - 1 >= 0 else 0)
        rows.append((cells, note))
    return rows


def _split_line(line: str, delimiter: str) -> list[str]:
    cells, cell, quoted, i = [], "", False, 0
    while i < len(line):
        ch = line[i]
        if ch == '"' and quoted and line[i + 1:i + 2] == '"':
            cell += '"'
            i += 1
        elif ch == '"':
            quoted = not quoted
        elif ch == delimiter and not quoted:
            cells.append(cell)
            cell = ""
        else:
            cell += ch
        i += 1
    cells.append(cell)
    return cells


def _csv_rows(text: str):
    lines = re.split(r"\r\n|\r|\n", text)

    def widest(d):
        return max([len(_split_line(line, d)) for line in lines], default=0)
    delim = ","
    for d in (";", "\t", "|"):
        if widest(d) > widest(delim):
            delim = d
    return [([js.trim(c) for c in _split_line(line, delim)], "") for line in lines], delim != ","


def _number(raw: str, decimal_comma: bool):
    s = re.sub("[" + re.escape(js.WS) + "']", "", raw)
    s = re.sub(r"[−–]", "-", s)
    if s == "":
        return None
    comma, dot = s.rfind(","), s.rfind(".")
    if comma >= 0 and dot >= 0:
        s = s.replace(".", "").replace(",", ".", 1) if comma > dot else s.replace(",", "")
    elif comma >= 0:
        s = s.replace(",", ".", 1) if decimal_comma else s.replace(",", "")
    return js.number(s)


_TIME = re.compile(r"^(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", re.A)


def _clock(raw: str) -> dict:
    """The clock time `_stamp` reads in the cell, for `clock_of`. It leaves AM and PM out, so with them 10:00 can be two times: none shown."""
    m = _TIME.match(raw)
    half = re.match(rf"(?:\.[0-9]+)?{WS}*[ap]\.?{WS}?m(?![a-z0-9_])", raw[m.end():], I)
    return {"h": int(m[4] or 0), "mi": int(m[5] or 0), "s": int(m[6] or 0), "shown": 0 if half else shown(m[4], m[6])}


def _stamp(raw: str):
    m = _TIME.match(raw)
    if not m or int(m[2]) > 12 or int(m[3]) > 31:
        return None

    def two(s):
        return (s or "0").rjust(2, "0")
    return f"{m[1]}-{two(m[2])}-{two(m[3])} {two(m[4])}:{two(m[5])}:{two(m[6])}"


def _instrument(raw: str) -> str:
    m = re.search(r"[A-Za-z0-9]+(?:/[A-Za-z0-9]+)?", raw)
    base = m[0] if m else "?"
    m2 = re.fullmatch(r"([A-Z0-9]{3,})[a-z]+", base)
    return (m2[1] if m2 else base).upper()


def _map_header(cells: list[str]) -> dict:
    cols: dict = {}
    for index, c in enumerate(cells):
        for f in HEADER.get(_letters(c), []):
            if f not in cols:
                cols[f] = index
                break
    return cols


def _find_header(rows):
    best = None
    for at, (cells, _) in enumerate(rows):
        cols = _map_header(cells)
        if len(cols) >= 3 and (best is None or len(cols) > len(best[1])):
            best = (at, cols)
    return best


def _unsupported(b: bytes):
    if b[:4] in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0"):
        return "This is an Excel file. Save it as CSV first."
    if b[:4] == b"%PDF":
        return "This is a PDF. The kit reads HTML and CSV only."
    return None


def read_statement(b: bytes) -> dict:
    refusal = _unsupported(b)
    if refusal:
        raise KitError(refusal)
    text = _decode(b)
    if re.search(r"<tr\b", text, I):
        rows, decimal_comma = _html_rows(text), False
    else:
        rows, decimal_comma = _csv_rows(text)
    needed = ", ".join(WORDS[f] for f in REQUIRED)
    header = _find_header(rows)
    if not header:
        raise KitError(f"Can't read this file: no trade table found. It needs these columns, in English: {needed}.")
    at, columns = header
    missing = [f for f in REQUIRED if f not in columns]
    if missing:
        found = ", ".join(WORDS[f] for f in columns)
        raise KitError(f"Can't read this file. Missing columns: {', '.join(WORDS[f] for f in missing)}. Found: {found}.")

    skipped = {"balance": 0, "pending": 0, "open": 0, "other": 0}
    parts, times = [], []
    for i in range(at + 1, len(rows)):
        cells, note = rows[i]
        filled = [c for c in cells if c != ""]
        if not filled:
            continue
        if len(filled) <= 2 and SECTION_END.search(_letters(filled[0])):
            break
        if len(_map_header(cells)) >= 3:
            break

        def cell(f):
            k = columns.get(f, -1)
            return cells[k] if 0 <= k < len(cells) else ""
        typ = cell("type").lower()
        if re.match(r"^(buy|sell)[" + re.escape(js.WS) + r"-]*(limit|stop)", typ):
            skipped["pending"] += 1
        elif re.match(r"^(balance|credit|deposit|withdraw|bonus|correction|charge|rebate)", typ):
            skipped["balance"] += 1
        elif typ not in ("buy", "sell"):
            skipped["other"] += 1
        elif cell("closeTime") == "":
            skipped["open"] += 1
        else:
            where = f"row {i - at} of the trade table"
            open_time, close_time = _stamp(cell("openTime")), _stamp(cell("closeTime"))
            if not open_time or not close_time:
                raise KitError(f"Can't read a date in {where}. Dates must be year first, like 2026.03.02.")
            times.append(_clock(cell("closeTime")))

            def read(f, raw=None):
                n = _number(cell(f) if raw is None else raw, decimal_comma)
                if n is not None and n != n:
                    raise KitError(f"Can't read the {WORDS[f]} in {where}.")
                return n
            lots = read("size", cell("size").split("/")[0])
            profit = read("profit")
            if lots is None or profit is None:
                raise KitError(f"The {'size' if lots is None else 'profit'} is blank in {where}.")
            commission = read("commission")
            commission = 0 if commission is None else commission
            swap = read("swap")
            swap = 0 if swap is None else swap
            taxes = read("taxes")
            taxes = 0 if taxes is None else taxes
            stop = read("stop")
            parts.append({
                "id": cell("id"), "instrument": _instrument(cell("symbol")), "side": typ, "openTime": open_time,
                "closeTime": close_time, "lots": lots, "openPrice": read("openPrice"), "closePrice": read("closePrice"),
                "stop": stop if stop else None, "profit": profit, "commission": commission, "swap": swap,
                "taxes": taxes, "closes": [{"time": close_time, "net": profit + commission + swap + taxes}],
                "note": f"{note} {cell('comment')}",
            })
    if not parts:
        raise KitError("Can't read this file: the trade table has no closed buy or sell rows.")

    parent: dict = {}

    def root(x):
        r = x
        while r in parent:
            r = parent[r]
        return r
    for p in parts:
        if p["id"] == "":
            continue
        for m in re.finditer(r"\b(?:from|to)\s*#\s*(\d+)", p["note"], I):
            a, b = root(p["id"]), root(m[1])
            if a != b:
                parent[b] = a

    positions: dict = {}
    for index, full in enumerate(parts):
        part = {k: v for k, v in full.items() if k != "note"}
        key = f"row {index}" if part["id"] == "" else "|".join([root(part["id"]), part["instrument"], part["side"]])
        t = positions.get(key)
        if t is None:
            positions[key] = part
            continue
        if t["closePrice"] is None or part["closePrice"] is None:
            t["closePrice"] = None
        else:
            t["closePrice"] = (t["closePrice"] * t["lots"] + part["closePrice"] * part["lots"]) / (t["lots"] + part["lots"])
        t["lots"] += part["lots"]
        t["profit"] += part["profit"]
        t["commission"] += part["commission"]
        t["swap"] += part["swap"]
        t["taxes"] += part["taxes"]
        if t["stop"] is None:
            t["stop"] = part["stop"]
        t["closes"] = t["closes"] + part["closes"]
        if part["openTime"] < t["openTime"]:
            t["openTime"] = part["openTime"]
        if part["closeTime"] > t["closeTime"]:
            t["closeTime"] = part["closeTime"]
    trades = list(positions.values())

    twins: dict = {}
    for t in trades:
        key = (t["openTime"], t["instrument"], t["side"], t["openPrice"])
        twins[key] = twins.get(key, 0) + 1
    return {
        "trades": trades,
        "folded": len(parts) - len(trades),
        "unlinked": sum(n for n in twins.values() if n > 1),
        "skipped": skipped,
        "has": {"prices": "openPrice" in columns and "closePrice" in columns, "stop": "stop" in columns,
                "commission": "commission" in columns, "swap": "swap" in columns, "taxes": "taxes" in columns},
        **clock_of(times),
    }
