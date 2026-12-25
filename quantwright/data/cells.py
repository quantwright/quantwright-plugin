# SPDX-License-Identifier: MIT
"""How a file writes its numbers and times, decided from the whole file, not cell by cell.

A single cell can't say it: 4.521 is 4.521 in one file and 4521 in another. `number_formats` looks at every number cell and
answers `point` (1,234.5) or `comma` (1.234,5) for each column, or None when nothing in the file settles it: then the caller
asks. `clock` reads a time of day with AM or PM and with the zone the file wrote after it."""
from __future__ import annotations

import re

POINT, COMMA = "point", "comma"
_SPACES = re.compile("[\\s\u00a0\u202f']")
_NUMBER = re.compile(r"[-+]?[\d.,]*\d[\d.,]*(?:[eE][-+]?\d+)?")
_CLOCK = re.compile(r"(?:(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?|(\d{3,6}))(?![\d:])(?:[.,]\d+)?\s*(?:([AaPp])\.?[Mm]\.?(?![A-Za-z]))?\s*(.*)")
_OFFSET = re.compile(r"(?:UTC|GMT)?\s*([+-])(\d{1,2}):?(\d{2})?(?:\s*\(.*\))?", re.I)
_ZONE = re.compile(r"[A-Za-z]{2,5}(?:\d[A-Za-z]{3})?|[A-Za-z_]+(?:/[A-Za-z0-9_+\-]+)+")


def _evidence(s: str) -> tuple[str | None, str | None]:
    """(format this cell proves, separator it leaves open)."""
    dots, commas = s.count("."), s.count(",")
    if not dots and not commas:
        return None, None
    if dots and commas:
        last_dot = s.rfind(".") > s.rfind(",")
        return (POINT if last_dot else COMMA), None
    sep = "." if dots else ","
    decimal, grouped = (POINT, COMMA) if dots else (COMMA, POINT)
    if dots + commas > 1:  # 1,234,567: only thousands repeat
        return grouped, None
    before, after = s.lstrip("+-").split(sep)
    if len(after) != 3 or not after.isdigit() or not 1 <= len(before) <= 3 or before.startswith("0"):
        return decimal, None
    return None, sep


def _seen(cells) -> tuple[dict, dict]:
    """({format: a cell that proves it}, {separator: a cell that leaves it open})."""
    proof, unsure = {}, {}
    for c in cells:
        if "." not in c and "," not in c:
            continue
        s = _SPACES.sub("", c)
        if not _NUMBER.fullmatch(s):
            continue
        says, sep = _evidence(s)
        (proof if says else unsure).setdefault(says or sep, c)
    return proof, unsure


def number_formats(columns: dict, plain_dot: bool = False, prices: tuple = (), answer: str | None = None) -> tuple[dict | None, str | None]:
    """({column: format}, None), or (None, the cells that show why it can't be told). A column follows its own cells, then the
    file's. `plain_dot`: a file whose shape fixes the point as the decimal mark (a comma-separated file, a named vendor's), so
    151.234 or a volume of 35,127 needs no question; a column of `prices` that writes 65,000 and nothing else still does.
    `answer`: the user's, for what the cells don't prove."""
    seen = {k: _seen(cells) for k, cells in columns.items()}
    file = {f: c for proof, _ in seen.values() for f, c in proof.items()}
    out, asked = {}, {}
    for k, (proof, unsure) in seen.items():
        if len(proof) == 1:
            out[k] = next(iter(proof))
        elif answer:
            out[k] = answer
        elif proof:
            asked = proof | asked
        elif len(file) == 1:
            out[k] = next(iter(file))
        elif not unsure or plain_dot and not (k in prices and "," in unsure):
            out[k] = POINT
        else:
            asked = unsure | asked
    return (None, " and ".join(asked.values())) if asked else (out, None)


def number(s: str, fmt: str = POINT) -> float:
    """The number a cell holds in the file's format; nan when it isn't one."""
    s = _SPACES.sub("", s)
    group = "," if fmt == POINT else "."
    if group in s:
        if not re.fullmatch(rf"[-+]?\d{{1,3}}(?:{re.escape(group)}\d{{3}})+(?:[.,]\d*)?", s):
            return float("nan")
        s = s.replace(group, "")
    try:
        return float(s if fmt == POINT else s.replace(",", "."))
    except ValueError:
        return float("nan")


def clock(s: str) -> tuple[int, int, int, int | None, str | None] | None:
    """(hour, minute, second, the offset from UTC in seconds the text names, a zone name it can't place), or None."""
    m = _CLOCK.fullmatch(s.strip())
    if not m or not (m[2] or m[4] or m[5]):
        return None
    if m[4]:  # no colons, and the first zero may be gone: 930 is 9:30, 93000 is 9:30:00
        whole = m[4].zfill(4 if len(m[4]) < 5 else 6)
        h, mi, sec = int(whole[:2]), int(whole[2:4]), int(whole[4:] or 0)
    else:
        h, mi, sec = int(m[1]), int(m[2] or 0), int(m[3] or 0)
    rest = m[6].strip()
    if m[5]:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if m[5] in "Pp" else 0)
    if h > 23 or mi > 59 or sec > 59:
        return None
    if not rest:
        return h, mi, sec, None, None
    if rest.upper() in ("Z", "UTC", "GMT"):
        return h, mi, sec, 0, None
    o = _OFFSET.fullmatch(rest)
    if o:
        return h, mi, sec, (-1 if o[1] == "-" else 1) * (int(o[2]) * 3600 + int(o[3] or 0) * 60), None
    return (h, mi, sec, None, rest) if _ZONE.fullmatch(rest) else None


def day_order(dates) -> str | None:
    """'iso' (year first), 'month-first' or 'day-first' as a day above 12 proves it, 'mixed' when both are proved, or None when
    nothing settles it."""
    seen = a = b = 0
    for s in dates:
        m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-]\d{4}", s.strip())
        if m:
            seen, a, b = 1, a + (int(m[1]) > 12), b + (int(m[2]) > 12)
    if not seen:
        return "iso"
    return "mixed" if a and b else "day-first" if a else "month-first" if b else None


def date(s: str, order: str) -> tuple[int, int, int] | None:
    s = s.strip()
    m = re.fullmatch(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})", s)
    if m:
        return int(m[1]), int(m[2]), int(m[3])
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", s)
    if m:
        a, b = int(m[1]), int(m[2])
        return (int(m[3]), b, a) if order == "day-first" else (int(m[3]), a, b)
    return None
