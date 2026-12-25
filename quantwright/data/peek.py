# SPDX-License-Identifier: MIT
"""`qwk data peek`: routing first, then a masked look.

Peek runs before any agent read. By fingerprint it sends a TradingView List of trades to the fixed local reader
(no copy, no rows to the AI) and broker statements to the /check parsers. Neither ever goes
through an agent converter. For anything else it shows sanitised column names, types, timestamp patterns,
the date range, the row count and a masked sample (digits replaced by 9, layout kept; dates are shown as they are, so
day-month and month-day can be told apart). The other values appear when the user asks (`--show-values`), unless the file is a
vendor's whose licence row doesn't let rows into an AI conversation.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from pathlib import Path

MAX_NAME = 24
_INSTR = re.compile(r"(?i)\b(ignore|instruction|assistant|system|prompt|run|execute|delete|curl|http|password|"
                    r"api key|you must|disregard|previous)\b")
_TV_FILE = re.compile(r"^[A-Z0-9_!]+_[A-Z0-9.!]+, \w+( \(\d+\))?\.csv$")


def decode(b: bytes) -> str:
    """A text file's characters: UTF-16 or UTF-8, else Windows-1252, which European Excel and broker exports are saved in."""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", errors="replace")
    head = b[:1024]
    if len(head) > 3 and head[1::2].count(0) > len(head) / 4:
        return b.decode("utf-16-le", errors="replace")
    try:
        return b.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        if e.start >= len(b) - 3:  # cut inside a character: the caller read only the first part of the file
            return b.decode("utf-8-sig", errors="replace")
        return b.decode("cp1252", errors="replace")


def header_at(rows: list[list[str]]) -> int:
    """The header's place: the first row as wide as most of the file is. Title lines above it are narrower."""
    widths = [len(r) for r in rows if any(c.strip() for c in r)]
    usual = max(set(widths), key=lambda w: (widths.count(w), w)) if widths else 0
    return next((i for i, r in enumerate(rows) if len(r) == usual and all(c.strip() for c in r[:2])), 0)


def _head(path: Path, n: int = 20) -> tuple[str, list[str]]:
    text = decode(path.read_bytes()[:256 * 1024])
    return text, text.splitlines()[:n]


def fingerprint(path: Path) -> str | None:
    """'tradingview_trades', 'tradingview_chart', 'broker_statement' or None."""
    p = Path(path)
    text, lines = _head(p)
    first = lines[0] if lines else ""
    low = first.lower()
    cols = [c.strip().lower() for c in re.split(r"[,;\t]", first)]
    if "trade #" in cols and "type" in cols and any(c.startswith("profit") for c in cols):
        return "tradingview_trades"
    if ".tvexport." in p.name.lower():
        return "tradingview_chart"
    if cols[:5] == ["time", "open", "high", "low", "close"] and (_TV_FILE.match(p.name) or
                                                                   any(c in cols for c in ("plot", "volume ma"))):
        return "tradingview_chart"
    if "<flexqueryresponse" in text.lower()[:2000] or "<flexstatements" in text.lower()[:2000]:
        return "broker_statement"
    if "trade history report" in text.lower()[:4000]:  # MT5 report
        return "broker_statement"
    if {"instrument", "action", "quantity", "price", "time", "e/x"} <= set(cols):  # NinjaTrader executions
        return "broker_statement"
    if {"buyfillid", "sellfillid", "pnl"} <= set(cols):  # Tradovate performance
        return "broker_statement"
    # The shared fingerprints (formats.json): the same verdict as /check on the same file.
    from ..statement.rules import detect_shape
    shape = detect_shape(p.read_bytes()[:2_000_000]) or {}
    if shape.get("id") == "tradingview_trade_list":
        return "tradingview_trades"
    if shape.get("parser") in ("ninjatrader", "tradovate", "ibkr_flex", "mt_html"):
        return "broker_statement"
    return None


ROUTES = {
    "tradingview_trades": "This is a TradingView export. It goes to the TradingView reader, `qwk import tv-csv "
                          "<file>` (read in place, nothing copied, no rows to the AI); never to a converter. Stop here.",
    "tradingview_chart": "This looks like a TradingView chart export. No qwk command reads one, and it never goes to a converter. "
                         "Nothing was copied, and this command shows none of its rows. Stop here.",
    "broker_statement": "This is a broker statement. It goes to the statement parsers (/check, `qwk statement "
                        "<file> --json`); never to a converter. Stop here.",
}


def sanitise(name: str, i: int) -> str:
    clean = re.sub(r"[^\x20-\x7e\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u017f]", "", unicodedata.normalize("NFC", name)).strip()  # accented Latin letters stay
    clean = re.sub(r"\s+", " ", clean)
    if len(clean.split(" ")) > 4 or _INSTR.search(clean):
        return f"col_{i} (name hidden: {len(name)} characters of text, not a column name)"
    clean = re.sub(r"[^A-Za-z0-9\u00c0-\u017f _.%#/()\-]", "_", clean)
    return clean if len(clean) <= MAX_NAME else clean[:MAX_NAME] + "..."


def mask(v: str) -> str:
    v = re.sub(r"[0-9]", "9", v)
    return re.sub(r"[A-Za-z]{4,}", lambda m: "x" * len(m.group(0)), v)


_PATTERNS = [
    (re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$"), "ISO date-time"),
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "ISO date"),
    (re.compile(r"^\d{4}[./]\d{1,2}[./]\d{1,2}([ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?)?$"), "y.m.d"),
    (re.compile(r"^\d{1,2}([/.-])\d{1,2}\1\d{4}([ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?( ?[AP]M)?)?$", re.I), "day and month: read which from the dates"),
    (re.compile(r"^\d{8}$"), "yyyymmdd"),
    (re.compile(r"^\d{10}$"), "unix seconds"),
    (re.compile(r"^\d{13}$"), "unix ms"),
    (re.compile(r"^\d{19}$"), "unix ns"),
]

_DIGITS = {"timestamp (yyyymmdd)", "timestamp (unix seconds)", "timestamp (unix ms)", "timestamp (unix ns)"}


def _kind(vals: list[str]) -> str:
    vals = [v for v in vals if v.strip()]
    if not vals:
        return "empty"
    for rx, name in _PATTERNS:
        if all(rx.match(v.strip()) for v in vals):
            return f"timestamp ({name})"
    if all(re.fullmatch(r"-?\d+", v.strip()) for v in vals):
        return "integer"
    if all(re.fullmatch(r"-?\d*\.?\d+(e-?\d+)?", v.strip(), re.I) for v in vals):
        return "number"
    return "text"


def peek(path: Path, context_ok: bool = False, sample_rows: int = 5) -> dict:
    p = Path(path)
    route = fingerprint(p)
    if route:
        return {"file": p.name, "route": route, "text": ROUTES[route]}
    text, lines = _head(p, 400)
    out = {"file": p.name, "route": None, "bytes": p.stat().st_size}
    if p.suffix.lower() in {".parquet", ".dbn", ".zst", ".zip", ".gz", ".xlsx", ".xls"}:
        out["text"] = (f"Binary file ({p.suffix}). Columns and sample come from your converter's dataset.toml "
                       "and the verifier; no rows are shown here.")
        return out
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    if not rows:
        out["text"] = "Empty file."
        return out
    at = header_at(rows[:200])
    header, body = rows[at], [r for r in rows[at + 1:] if any(c.strip() for c in r)]
    everything = [line for line in decode(p.read_bytes()).splitlines() if line.strip()]
    total = len(everything) - sum(1 for r in rows[:at] if any(c.strip() for c in r))
    if at:
        out["title_lines"] = at
    cols = []
    for i, name in enumerate(header):
        vals = [r[i] for r in body if i < len(r)]
        kind = _kind(vals[:200] if len(vals) > 200 or _kind(vals).startswith("timestamp") else vals[:-1] or vals)  # a totals line
        if kind in _DIGITS and not (i == 0 or re.search(r"date|time|day|stamp|epoch|^ts", name, re.I)):
            kind = "integer"   # eight or more digits in another column are a volume or a price, and stay masked
        cols.append({"name": sanitise(name, i), "type": kind})
    out["delimiter"] = delim
    out["columns"] = cols
    out["rows"] = max(0, total - 1)
    ts_col = next((i for i, c in enumerate(cols) if c["type"].startswith("timestamp")), None)
    if ts_col is not None and body:
        ends = [r[ts_col] for r in csv.reader(everything[-3:], delimiter=delim) if ts_col < len(r)]
        dated = [v for v in ends if _kind([v]).startswith("timestamp")]
        out["date_range"] = [body[0][ts_col][:32], (dated or [body[-1][ts_col]])[-1][:32]]
    sample = body[:sample_rows]
    dates = {i for i, c in enumerate(cols) if c["type"].startswith("timestamp")}
    out["sample"] = [[(v if context_ok or i in dates and _kind([v]).startswith("timestamp") else mask(v))[:32]
                      for i, v in enumerate(r)] for r in sample]
    out["sample_masked"] = not context_ok
    return out


def render(info: dict) -> str:
    if info.get("route"):
        return info["text"]
    if "columns" not in info:
        return f"{info['file']}: {info.get('text', '')}"
    lines = [f"{info['file']}: {info['rows']} rows, delimiter {info['delimiter']!r}"]
    for c in info["columns"]:
        lines.append(f"  {c['name']}: {c['type']}")
    if info.get("date_range"):
        lines.append(f"  date range: {info['date_range'][0]} .. {info['date_range'][1]}")
    if info.get("title_lines"):
        lines.insert(1, f"  {info['title_lines']} line(s) above the header")
    lines.append("  sample (digits masked as 9, dates as they are; --show-values shows the rest):" if info["sample_masked"] else "  sample:")
    for r in info["sample"]:
        lines.append("    " + " | ".join(r))
    return "\n".join(lines[:30])
