# SPDX-License-Identifier: MIT
"""Reading helpers shared by the broker readers: bytes to text, CSV rows, money, times.

A Python port of /check's lib/check/parsers/text.ts, line for line, so `qwk statement` and /check give the same
answer on the same file. The number and time shapes follow what ssap-pa/tilt-check@aa43eb788d96 (MIT,
Copyright (c) 2026 ssap-pa) accepts for NinjaTrader and Tradovate exports. No network, no logging of rows.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from . import js

A = re.ASCII


def decode_bytes(b: bytes) -> str:
    if b[:2] == b"\xff\xfe":
        return b[2:].decode("utf-16-le", errors="replace")
    if b[:2] == b"\xfe\xff":
        return b[2:].decode("utf-16-be", errors="replace")
    head = b[:1024]
    if len(head) > 3 and sum(1 for i, x in enumerate(head) if x == 0 and i % 2 == 1) > len(head) / 4:
        return b.decode("utf-16-le", errors="replace")
    if len(head) > 3 and sum(1 for i, x in enumerate(head) if x == 0 and i % 2 == 0) > len(head) / 4:
        return b.decode("utf-16-be", errors="replace")
    text = b.decode("utf-8", errors="replace")
    return text[1:] if text[:1] == "﻿" else text


def is_binary_container(b: bytes) -> bool:
    """Excel, PDF and zip files start with these bytes; none is a text export."""
    return b[:4] in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"%PDF")


def split_line(line: str, delimiter: str) -> list[str]:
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
    return [js.trim(c) for c in cells]


_LINES = re.compile(r"\r\n|\r|\n")


def csv_lines(text: str) -> tuple[list[list[str]], bool]:
    """Lines of a CSV as cells; the delimiter is the one that makes the widest line. Returns (lines, decimal_comma)."""
    raw = [line for line in _LINES.split(text) if js.trim(line) != ""]
    sample = raw[:50]

    def widest(d):
        return max([len(split_line(line, d)) for line in sample], default=0)

    delim = ","
    for d in (";", "\t", "|"):
        if widest(d) > widest(delim):
            delim = d
    return [split_line(line, delim) for line in raw], delim != ","


def norm(s: str) -> str:
    """A header word with everything but letters and digits dropped, lower-cased: "Market pos." is "marketpos"."""
    return "".join(ch for ch in s.lower() if unicodedata.category(ch)[0] in "LN")


def table_with(lines: list[list[str]], any_words, need: int):
    """(header, rows) of the first line with at least `need` of the wanted words, or None."""
    wanted = set(any_words)
    for i in range(min(len(lines), 40)):
        if sum(1 for c in lines[i] if norm(c) in wanted) >= need:
            return [js.trim(c) for c in lines[i]], lines[i + 1:]
    return None


def column(header: list[str], *names: str) -> int:
    h = [norm(x) for x in header]
    for n in names:
        k = norm(n)
        if k in h:
            return h.index(k)
    return -1


def cell(row: list[str], i: int) -> str:
    """row[i], or '' when the column is missing (JavaScript's `r[i] ?? ''`, never Python's r[-1])."""
    return row[i] if 0 <= i < len(row) else ""


_NEG1 = re.compile(r"^\$?[-(−]")
_DIGITS_ONLY = re.compile(r"^\d*\.?\d*$", A)
_COMMA_CENTS = re.compile(r"^\d+,\d{1,2}$", A)


def money(raw: str, decimal_comma: bool = False) -> float:
    """"$59.46", "-$194.16", "($194.16)", "$(194.16)", "1,234.50" as a signed number (tilt-check's `_money`)."""
    t = js.trim(raw)
    if t == "":
        return 0.0
    negative = bool(_NEG1.search(t)) or t.startswith("(")
    digits = re.sub(r"[^0-9.,]", "", t)
    if decimal_comma or (_COMMA_CENTS.search(digits) and "." not in digits):
        digits = digits.replace(".", "").replace(",", ".", 1)
    else:
        digits = digits.replace(",", "")
    if digits == "" or not _DIGITS_ONLY.search(digits):
        return js.NAN
    v = js.number(digits)
    return -v if negative else v


_PLAIN = re.compile(r"^[-+]?\d*\.?\d+(e[-+]?\d+)?$", re.I | A)


def plain(raw: str, decimal_comma: bool = False) -> float:
    """A plain number (price, quantity): blank is NaN."""
    t = re.sub(r"[−–]", "-", re.sub(r"[" + re.escape(js.WS) + "']", "", js.trim(raw)))
    if t == "":
        return js.NAN
    if decimal_comma and "," in t and not re.search(r"\.\d{3}\b", t, A):
        s = t.replace(".", "").replace(",", ".", 1)
    else:
        s = t.replace(",", "")
    return js.number(s) if _PLAIN.search(s) else js.NAN


_KO = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (오전|오후) (\d{1,2}):(\d{2}):(\d{2})", A)
_YMD = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?\s*(AM|PM)?$",
                  re.I | A)
_MDY = re.compile(r"^(\d{1,2})([/.])(\d{1,2})\2(\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?\s*(AM|PM)?$", re.I | A)


def _hour(h: int, ampm) -> int:
    return (h % 12) + (12 if re.search("pm", ampm, re.I) else 0) if ampm else h


def _valid(p: dict):
    if p["mo"] < 1 or p["mo"] > 12 or p["d"] < 1 or p["d"] > 31 or p["h"] > 23 or p["mi"] > 59 or p["s"] > 59:
        return None
    return p


def _n(x) -> int:
    return int(x) if x is not None else 0


def shown(hour, second) -> int:
    """How much of the clock a reader's match found in the cell: 0 none, 1 hours and minutes, 2 seconds too."""
    return 0 if hour is None else 1 if second is None else 2


def parse_time(raw: str, order: str = "month-first"):
    """One time as the file writes it, as parts {y, mo, d, h, mi, s, shown (see `shown`)}; None when it is not a time."""
    s = js.trim(raw)
    m = _KO.match(s)
    if m:
        return _valid({"y": int(m[1]), "mo": int(m[2]), "d": int(m[3]),
                       "h": (int(m[5]) % 12) + (12 if m[4] == "오후" else 0), "mi": int(m[6]), "s": int(m[7]), "shown": 2})
    m = _YMD.fullmatch(s)
    if m:
        return _valid({"y": int(m[1]), "mo": int(m[2]), "d": int(m[3]), "h": _hour(_n(m[4]), m[7]),
                       "mi": _n(m[5]), "s": _n(m[6]), "shown": shown(m[4], m[6])})
    m = _MDY.fullmatch(s)
    if m:
        day_first = m[2] == "." or order == "day-first"
        a, b = int(m[1]), int(m[3])
        return _valid({"y": int(m[4]), "mo": b if day_first else a, "d": a if day_first else b,
                       "h": _hour(_n(m[5]), m[8]), "mi": _n(m[6]), "s": _n(m[7]), "shown": shown(m[5], m[7])})
    return None


def clock_of(times) -> dict:
    """How a file prints its close times, as the statement keeps it: {"clock": "dates"} when one shows no clock time or all are midnight (a
    program that has only dates can print them so), "minutes" when none shows seconds, nothing with seconds. `times`: what the reader read
    in each cell ({h, mi, s, shown}), before any move to another time zone."""
    if any(not t["shown"] for t in times) or not any(t["h"] or t["mi"] or t["s"] for t in times):
        return {"clock": "dates"}
    return {} if any(t["shown"] == 2 for t in times) else {"clock": "minutes"}


_SLASH = re.compile(r"^(\d{1,2})/(\d{1,2})/\d{4}", A)


def day_order_of(cells) -> tuple[str, bool]:
    """('month-first' | 'day-first', ambiguous)."""
    a = b = slashes = 0
    for c in cells:
        m = _SLASH.match(js.trim(c))
        if not m:
            continue
        slashes += 1
        if int(m[1]) > 12:
            a += 1
        if int(m[2]) > 12:
            b += 1
    if a > 0 and b == 0:
        return "day-first", False
    if b > 0 and a == 0:
        return "month-first", False
    return "month-first", slashes > 0 and a == 0 and b == 0


_EPOCH = dt.datetime(1970, 1, 1)


def utc_ms(y: int, mo: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> int:
    """Date.UTC: years 0 to 99 are 1900 to 1999, and a day past the month's end rolls over."""
    if 0 <= y <= 99:
        y += 1900
    t = dt.datetime(y, mo, 1) + dt.timedelta(days=d - 1, hours=h, minutes=mi, seconds=s)
    return int((t - _EPOCH).total_seconds()) * 1000


def stamp(p: dict, offset_minutes) -> str:
    """"YYYY-MM-DD HH:MM:SS" with the clock moved from `offset_minutes` east of UTC to UTC."""
    t = utc_ms(p["y"], p["mo"], p["d"], p["h"], p["mi"], p["s"])
    if offset_minutes:
        t -= offset_minutes * 60_000
    d = _EPOCH + dt.timedelta(milliseconds=t)
    return f"{d.year:04d}-{d.month:02d}-{d.day:02d} {d.hour:02d}:{d.minute:02d}:{d.second:02d}"


def skipped_line(read: int, total: int, reasons: dict):
    """The partial-read line, or None when every row was read."""
    parts = [(r, n) for r, n in reasons.items() if n > 0]
    if not parts:
        return None

    def rows(n):
        return f"{n} {'row' if n == 1 else 'rows'}"
    if len(parts) == 1:
        reason, n = parts[0]
        return f"Read {read} of {total} rows; {rows(n)} had {reason} and {'was' if n == 1 else 'were'} skipped."
    return f"Read {read} of {total} rows; skipped: {', '.join(f'{rows(n)} with {r}' for r, n in parts)}."
