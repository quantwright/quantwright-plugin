# SPDX-License-Identifier: MIT
"""The deterministic recipes: known file shapes into contract bars, no agent.

`qwk data add <file> --recipe auto` picks the shape from the shared fingerprints (formats.json, the file /check reads
too), parses it, settles what it can from the data itself and asks at most three questions about what it can't:

- the **time zone** of wall-clock bars is scored against the venue's session hours with real DST rules (the gap-week
  test); it is taken only when exactly one result fits (>= 99.9% of bars in session, every week >= 99%). Zones that give
  the same instants are one result. Anything else is a question, never a silent guess;
- the **stamp** (bar open or bar close) is read from where each session's first bar sits; bars are moved to bar-open;
- **units** (Databento 1e-9 fixed point, LEAN x10,000, cents on a listed future) are read from the values;
- the **bar size** is the commonest gap inside sessions.

The result still goes through the one gate: the verifier (verify.py) checks every claim again and refuses a mismatch.
Broker statements go to `qwk statement`; TradingView exports to `qwk import tv-csv`; neither is ever a recipe.
A file with no header row (Kibot's, FirstRate's, others') is read by its columns: `_head`. Naming the vendor with --recipe
sets the clock and the licence row; `auto` never guesses either from the shape.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import re
import zipfile
from pathlib import Path
from zoneinfo import available_timezones

import numpy as np

from ..util import Refused
from . import calendars as cal
from . import cells, peek, specs
from .contract import BAR_SIZES

NS = cal.NS
MAX_QUESTIONS = 3
ANSWERS = ("symbol", "venue", "tz", "stamp", "date_order", "decimal_mark", "price_units", "currency")  # every key --answer takes
FIT_ALL, FIT_WEEK = 0.999, 0.99
# formats.json shape id -> recipe. Shapes routed elsewhere are in ROUTED.
SHAPE_RECIPE = {"mt5_bars": "mt5_bars", "ninjatrader_bars": "ninjatrader_bars", "databento_csv": "databento_csv",
                "lean": "lean", "stooq": "stooq", "yahoo": "yahoo", "parquet": "generic", "excel": "excel",
                "kibot": "generic", "firstrate": "generic"}
ROUTED = {
    "tradingview_trade_list": "This is a TradingView export: `qwk import tv-csv <file>` reads it in place. Nothing was added.",
    "tradingview_chart": "These are the columns of a TradingView chart export, which is never catalogued. If the file isn't from "
                         "TradingView, add it with --recipe generic. Nothing was added.",
    "tradovate": "This is a broker statement: `qwk statement <file> --json` reads it. Nothing was added.",
    "ninjatrader_trades": "This is a broker statement: `qwk statement <file> --json` reads it. Nothing was added.",
    "ibkr_flex": "This is a broker statement: `qwk statement <file> --json` reads it. Nothing was added.",
    "mt4_statement": "This is a broker statement: `qwk statement <file> --json` reads it. Nothing was added.",
    "mt5_report": "This is a broker statement: `qwk statement <file> --json` reads it. Nothing was added.",
}
# Vendor and platform shapes that read only a file you already have (nothing here fetches data). Each is the generic
# reader plus what the vendor fixes: the clock, the date order, the stamp. `alphavantage` has no fingerprint of its own
# (its header is any file's): choose it with --recipe. The rest are found by their header (VENDOR_HEADERS).
VENDOR_RECIPES = ("alpaca", "polygon", "tiingo", "alphavantage", "dukascopy", "sierrachart", "tradestation", "kibot", "firstrate")
RECIPES = ("mt5_bars", "ninjatrader_bars", "databento_csv", "lean", "stooq", "yahoo", "generic", "excel") + VENDOR_RECIPES
# Header words (lower-cased, letters and digits only) that make a file one vendor's, checked before formats.json's shape
# because Tiingo's columns also fit Yahoo's. Every word must be a column of the first row.
VENDOR_HEADERS = {
    "alpaca": {"timestamp", "symbol", "tradecount", "vwap"},
    "polygon": {"ticker", "windowstart", "transactions"},
    "tiingo": {"date", "adjclose", "divcash", "splitfactor"},
    "dukascopy": {"gmttime", "open", "high", "low", "close"},
    "sierrachart": {"date", "time", "last", "numberoftrades"},
    "tradestation": {"date", "time", "close", "vol", "oi"},
}
NOT_TRADINGVIEW = {"tickvolume", "realvolume", "spread", "complete"}  # MetaTrader's and OANDA's own columns, beside time and OHLC
UTC_VENDOR = {"alpaca", "polygon", "dukascopy"}  # the vendor's file is on UTC/GMT
FORMAT_ORDER = {"dukascopy": "day-first", "tradestation": "month-first", "kibot": "month-first"}
# The licence row a recipe sets (licences.toml ids); everything else stays Unknown until you say where it's from.
LICENCE = {"stooq": "stooq", "yahoo": "yahoo", "databento_csv": "databento", "alpaca": "alpaca", "polygon": "massive",
           "tiingo": "tiingo_own", "kibot": "kibot", "firstrate": "firstrate"}
FORMAT_TZ = {"databento_csv": "UTC", "lean": "America/New_York", "alphavantage": "America/New_York", "kibot": "America/New_York",
             "firstrate": "America/New_York"}  # the format itself fixes the clock
DEFAULT_STAMP = {"ninjatrader_bars": "close", "mt5_bars": "open", "databento_csv": "open", "lean": "open",
                 "stooq": "open", "generic": "open", "alpaca": "open", "polygon": "open", "dukascopy": "open",
                 "alphavantage": "open", "sierrachart": "open", "tradestation": "close", "kibot": "open", "firstrate": "open"}
# HistData's files (DAT_NT_EURUSD_M1_202402.csv) have NinjaTrader's shape. Its page gives the clock: EST, no summer time (read 23 Dec 2026).
HISTDATA_NAME = re.compile(r"DAT_[A-Z]+_(?=[A-Z0-9]+_M1_)")
_HISTDATA_WHY = "HistData's page doesn't say which it writes; its example month begins at 00:00:00 on the 1st, which fits bar starts but doesn't prove them"
BAR_TIME = {
    "close": "each time was read as the end of its bar, as NinjaTrader writes it. HistData's files look the same, and nothing in this one "
             f"settles it. {_HISTDATA_WHY}. If this file is HistData's, add it with --answer stamp=open",
    "open": f"the file's name is HistData's, so each time was read as the start of its bar. {_HISTDATA_WHY}. If the times are bar ends, "
            "add it with --answer stamp=close"}
BAR_TIME_QUESTION = {"key": "stamp", "question": "Is each time the start (open) or the end (close) of its bar? NinjaTrader writes the end. "
                     f"HistData's files look the same, and nothing in this one settles it. {_HISTDATA_WHY}.", "choices": ["open", "close"]}
DBN_RTYPE_BAR = {32: "1s", 33: "1m", 34: "1h", 35: "1d"}


class Questions(Exception):
    """Exit 2 with the open questions as JSON (agent mode); answer with --answer key=value."""

    def __init__(self, questions: list[dict]):
        super().__init__("open questions")
        self.questions = questions[:MAX_QUESTIONS]


# ---------------------------------------------------------------- reading bytes


def _bytes(path: Path) -> tuple[bytes, str]:
    """The file's bytes, unpacked in memory from zip or gz, and the inner name."""
    b = Path(path).read_bytes()
    name = Path(path).name
    if b[:4] == b"PK\x03\x04" and zipfile.is_zipfile(io.BytesIO(b)):
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            inner = [n for n in z.namelist() if not n.endswith("/")]
            if len(inner) == 1 and not inner[0].lower().endswith((".xlsx", ".xml")) and "xl/" not in inner[0]:
                return z.read(inner[0]), inner[0]
            if any(n.startswith("xl/") for n in z.namelist()):
                return b, name
            raise Refused("The zip holds more than one file: add them one at a time. Nothing was added.")
    if b[:2] == b"\x1f\x8b":
        return gzip.decompress(b), name[:-3] if name.endswith(".gz") else name
    return b, name


def _text(b: bytes) -> str:
    return peek.decode(b)


def _rows(text: str) -> tuple[list[list[str]], str]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    sample = "\n".join(lines[:50])
    delim = max([",", ";", "\t", "|"], key=lambda d: sum(ln.count(d) for ln in lines[:50]))
    if not any(d in sample for d in ",;\t|"):
        delim = " "
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)], delim


_num = cells.number


# German column names, as Ariva, Onvista and banks write them. Where a file has both, `Stücke` is the volume and `Volumen` the turnover.
GERMAN = {"datum": "date", "datumzeit": "datetime", "zeit": "time", "uhrzeit": "time", "eröffnung": "open", "eroeffnung": "open",
          "eröffnungskurs": "open", "eroeffnungskurs": "open", "erster": "open", "hoch": "high", "tageshoch": "high", "tief": "low",
          "tagestief": "low", "schluss": "close", "schluß": "close", "schlusskurs": "close", "schlußkurs": "close", "stücke": "vol",
          "stuecke": "vol", "volumen": "volume"}


def _norm(s: str) -> str:
    name = re.sub(r"[\W_]", "", s.lower())
    return GERMAN.get(name) or re.sub(r"[^a-z0-9]", "", name)


# ---------------------------------------------------------------- shapes


def _date(s: str, order: str) -> tuple[int, int, int]:
    d = cells.date(s, order)
    if d is None:
        raise Refused(f"A date isn't in a shape qwk reads ({len(s.strip())} characters). Nothing was added.")
    return d


def _clock(s: str) -> tuple[int, int, int, int | None, str | None]:
    c = cells.clock(s)
    if c is None:
        raise Refused("A time isn't in a shape qwk reads. Nothing was added.")
    return c


def _number_formats(rows, prices: list[int], others: list[int], answers: dict, plain_dot: bool) -> dict[int, str]:
    """The number format of each column, one for the prices together; a question when nothing in the file settles it."""
    groups = {"prices": prices, **{i: [i] for i in others}}
    answer = answers.get("decimal_mark") if answers.get("decimal_mark") in (cells.POINT, cells.COMMA) else None
    fmt, example = cells.number_formats({k: [r[i] for r in rows for i in g if i < len(r)] for k, g in groups.items()}, plain_dot,
                                        ("prices",), answer)
    if fmt is None:
        raise Questions([{"key": "decimal_mark", "question": f"Is the decimal mark in this file a point or a comma? It holds {example}, and "
                          "nothing in it settles it.", "choices": [cells.POINT, cells.COMMA]}])
    return {i: fmt[k] for k, g in groups.items() for i in g}


def _head(row: list[str]) -> list[str] | None:
    """The columns of a file whose first line is already a bar, or None when that line is a header or another shape."""
    if any(re.search("[A-Za-z]", c) for c in row[1:]) or not re.match(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}|\d{8}(?!\d)", row[0]):
        return None
    when = ["Date", "Time"] if len(row) > 1 and ":" in row[1] else ["Timestamp"]
    head = when + ["Open", "High", "Low", "Close", "Volume"]
    return head[:len(row)] if len(row) in (len(head), len(head) - 1) else None


def _wall_ns(y, mo, d, h=0, mi=0, s=0) -> int:
    try:
        return int(dt.datetime(y, mo, d, h, mi, s, tzinfo=dt.timezone.utc).timestamp()) * NS
    except ValueError:
        raise Refused(f"The file holds a date that doesn't exist: year {y}, month {mo}, day {d}. Nothing was added.")


def _parse(shape: str, b: bytes, name: str, answers: dict) -> dict:
    """-> {'clock': 'wall'|'utc'|'date', 't': int64 ns (wall read as UTC, or UTC), ohlcv, 'symbol'?, 'bar'?, notes}"""
    plain_dot = shape != "generic"  # a named shape writes a decimal point, and so does a comma-separated file
    if shape == "generic" and b[:4] == b"PAR1":
        plain_dot = True
        import pyarrow.parquet as pq
        t = pq.read_table(io.BytesIO(b))
        rows = [t.column_names] + [[str(v) for v in r] for r in zip(*[t.column(c).to_pylist() for c in t.column_names])]
    elif shape == "excel":
        try:
            from python_calamine import CalamineWorkbook
        except ImportError:
            raise Refused("Reading Excel needs python-calamine (pip install python-calamine), or save the sheet as "
                          "CSV. Nothing was added.")
        wb = CalamineWorkbook.from_filelike(io.BytesIO(b))
        rows = [[str(c) for c in r] for r in wb.get_sheet_by_index(0).to_python()]
        shape = "generic"
    else:
        rows, delim = _rows(_text(b))
        plain_dot = plain_dot or delim == ","
        if rows and rows[0][0] == "<DATE>":  # MT5's own header, whatever the separator and with or without <TIME>
            shape, plain_dot = "mt5_bars", True
    out = {"notes": []}
    vendor = shape if shape in VENDOR_RECIPES else None
    if vendor:
        shape = "generic"
    if shape == "ninjatrader_bars":
        t, o = [], []
        for r in rows:
            m = re.fullmatch(r"(\d{8}) (\d{6})", r[0])
            if not m:
                continue
            d, c = m[1], m[2]
            t.append(_wall_ns(int(d[:4]), int(d[4:6]), int(d[6:]), int(c[:2]), int(c[2:4]), int(c[4:])))
            o.append(r[1:6])
        fmt = _number_formats(o, [0, 1, 2, 3], [4], answers, True)
        return _pack(out, "wall", t, [[_num(x, fmt[i]) for i, x in enumerate(r)] for r in o])
    if shape == "lean":
        m = re.match(r"(\d{8})_", name)
        if not m:
            raise Refused("A LEAN minute file needs its date in the name (YYYYMMDD_trade.csv inside the zip). "
                          "Nothing was added.")
        y, mo, d = int(m[1][:4]), int(m[1][4:6]), int(m[1][6:])
        base = _wall_ns(y, mo, d)
        t = [base + int(r[0]) * 1_000_000 for r in rows]
        o = [[_num(x) / 1e4 for x in r[1:5]] + [_num(r[5])] for r in rows]
        out["notes"].append("LEAN prices are x10,000: divided by 10,000")
        return _pack(out, "wall", t, o)
    head = _head(rows[0]) if shape == "generic" and rows else None
    if head:
        rows = [head, *rows]
        out["notes"].append(f"no header row: read as {', '.join(head).lower()}" + ("" if vendor else
                            ". If the file is Kibot's or FirstRate Data's, add it with --recipe kibot or --recipe firstrate: "
                            "that sets its licence row"))
    top = next((i for i, r in enumerate(rows[:20]) if {"open", "high", "low", "close"} <= {_norm(x) for x in r}), 0)
    if top:
        rows = rows[top:]
        out["notes"].append(f"{top} line(s) above the header left out")
    h = [_norm(x) for x in rows[0]]
    if h and h[0] == "price" and len(rows) > 1 and _norm(rows[1][0]) in ("ticker", "date"):  # yfinance's 3 header rows
        if len(rows) > 1 and _norm(rows[1][0]) == "ticker":
            out["symbol"] = next((x for x in rows[1][1:] if x), None)
        h = ["date"] + h[1:]
        rows = [rows[0]] + [r for r in rows[1:] if _norm(r[0]) not in ("ticker", "date")]
    col = {k: i for i, k in enumerate(h)}

    def find(*names):
        return next((col[n] for n in names if n in col), -1)
    ci = {k: find(*v) for k, v in {
        "ts": ("tsevent", "timestamp", "datetime", "ts", "gmttime", "localtime", "windowstart", "time"), "date": ("date", "sessiondate"), "clock": ("time",),
        "open": ("open", "o"), "high": ("high", "h"), "low": ("low", "l"), "close": ("close", "c", "last"),
        "volume": ("vol", "volume", "v"), "tickvol": ("tickvol",), "symbol": ("symbol", "ticker"),
        "rtype": ("rtype",)}.items()}
    if min(ci["open"], ci["high"], ci["low"], ci["close"]) < 0:
        raise Refused("The file has no open, high, low and close columns qwk can name. Use a converter "
                      "(the data skill). Nothing was added.")
    for i, r in enumerate(rows[1:], start=2):  # a header row again mid-file is two exports pasted together
        if len(r) == len(rows[0]) and [_norm(x) for x in r] == h:
            raise Refused(f"Line {i} repeats the header row. This looks like two exports joined together. Nothing was "
                          "added. A converter can drop the repeated header and keep one copy of the overlapping bars.")
    body = [r for r in rows[1:] if len(r) > ci["close"] and r[ci["close"]] not in ("", "null", "nan")]
    if len(body) < len(rows) - 1:
        out["notes"].append(f"{len(rows) - 1 - len(body)} line(s) with no close price left out")
    if ci["symbol"] >= 0 and body:
        out["symbol"] = body[0][ci["symbol"]]
    if shape == "databento_csv" and ci["rtype"] >= 0:
        out["bar"] = DBN_RTYPE_BAR.get(int(_num(body[0][ci["rtype"]])))
    prices, volumes = [ci[k] for k in ("open", "high", "low", "close")], [ci[k] for k in ("volume", "tickvol") if ci[k] >= 0]
    fmt = _number_formats(body, prices, volumes, answers, plain_dot)
    if fmt[prices[0]] == cells.COMMA:
        out["notes"].append("numbers read with a decimal comma: 1.234,5 is 1234.5")
    if shape == "mt5_bars" and ci["volume"] >= 0 and all(_num(x[ci["volume"]]) == 0 for x in body[:200]):
        volumes = [ci["tickvol"]] if ci["tickvol"] >= 0 else []
        out["notes"].append("volume is MT5 tick volume, not traded volume")
    o, without = [], []
    for r in body:
        read = [x for x in (_num(r[i], fmt[i]) for i in volumes if i < len(r)) if x == x]
        if volumes and not read:
            without.append(r[volumes[0]] if volumes[0] < len(r) else "")
        o.append([_num(r[i], fmt[i]) for i in prices] + [read[0] if read else 0.0])
    if without:
        first = next((x for x in without if x), None)
        out["notes"].append(f"{len(without)} bar(s) have no volume qwk can read{f' (the first says {first!r})' if first else ''}: stored as 0")
    # time
    if shape == "databento_csv":
        raw = [r[ci["ts"]] for r in body]
        if raw and re.fullmatch(r"\d{18,19}", raw[0]):
            t = [int(x) for x in raw]
        else:
            t = [int(np.datetime64(x.replace("Z", "").replace("+00:00", ""), "ns").astype(np.int64)) for x in raw]
        px = np.array([x[:4] for x in o])
        if np.nanmedian(px) > 1e6 and np.all(px == np.round(px)):
            o = [[v / 1e9 for v in x[:4]] + [x[4]] for x in o]
            out["notes"].append("Databento fixed-point prices (1e-9): divided by 1e9")
        return _pack(out, "utc", t, o)
    dcol = ci["date"] if ci["date"] >= 0 else ci["ts"]
    if dcol < 0:
        raise Refused("The file has no date or time column qwk can name. Use a converter (the data skill). "
                      "Nothing was added.")
    raw = [r[dcol].strip() for r in body]
    if raw and all(re.fullmatch(r"\d{10}|\d{13}|\d{19}", x) for x in raw[:200]):
        scale = {10: NS, 13: 1_000_000, 19: 1}[len(raw[0])]
        out["notes"].append("epoch timestamps: UTC")
        return _pack(out, "utc", [int(x) * scale for x in raw], o)
    dates = [r[dcol].split(" ")[0].split("T")[0] for r in body]
    shown, order = cells.day_order(dates), answers.get("date_order") or FORMAT_ORDER.get(vendor)
    if shown == "mixed":
        raise Refused("Some dates in the file can only be day first and others only month first. Nothing was added.")
    if order and shown in ("day-first", "month-first") and shown != order:
        out["notes"].append(f"the dates are {shown.replace('-', ' ')}: some can't be {order.replace('-', ' ')}, which is what "
                            f"{'you answered' if answers.get('date_order') else 'this recipe expects'}")
        order = shown
    order = order or shown
    if order is None:
        raise Questions([{"key": "date_order", "question": "Are the dates day first (31/01/2026) or month first "
                          "(01/31/2026)? No date in the file settles it.", "choices": ["day-first", "month-first"]}])
    t, offsets, names = [], [], set()
    column = [r[ci["clock"]] for r in body] if ci["clock"] >= 0 and ci["clock"] != dcol else []
    longest = max(map(len, column), default=0) if all(x.isdigit() for x in column) else 0
    digits = 6 if longest > 4 else 4 if longest > 2 else 0
    for r, ds in zip(body, dates):
        y, mo, d = _date(ds, order)
        clock, off = None, None
        if ci["clock"] >= 0 and ci["clock"] != dcol:
            clock = r[ci["clock"]]
            if digits and len(clock) < digits:  # a number lost its zeros: 0 is midnight, 500 beside 93000 is 00:05:00
                clock = clock.zfill(digits)
        elif " " in r[dcol].strip() or "T" in r[dcol]:
            clock = re.split(r"[ T]", r[dcol].strip(), maxsplit=1)[1]
        if clock:
            hh, mm, ss, off, name = _clock(clock)
            names |= {name} - {None}
            t.append(_wall_ns(y, mo, d, hh, mm, ss))
        else:
            t.append(_wall_ns(y, mo, d))
        offsets.append(off)
    daily = all(x % (86400 * NS) == 0 for x in t)
    if names and not daily:
        if len(names) == 1 and "/" in min(names) and min(names) in available_timezones():
            out["zone"] = min(names)
        else:
            out["notes"].append(f"the times are written with {', '.join(sorted(names))}: qwk doesn't read a zone from a short name")
    if not daily and any(x is not None for x in offsets):
        if None in offsets:
            raise Refused("Some times in the file name their zone (Z or an offset) and others don't. Nothing was added.")
        out["notes"].append("the times name their own zone (Z or an offset): read as written, stored in UTC" + (
            f". Your answer tz={answers['tz']} was not used" if answers.get("tz") not in (None, "UTC") else ""))
        return _pack(out, "utc", [x - off * NS for x, off in zip(t, offsets)], o)
    if vendor == "tiingo":
        out["notes"].append("Tiingo's close, high, low and open are as traded; the adj* columns are not used")
    if vendor in UTC_VENDOR and not daily:
        out["notes"].append(f"{vendor}'s file is on UTC: no time-zone question")
        return _pack(out, "utc", t, o)
    if shape == "yahoo":
        out["notes"].append("Yahoo's Close is already split-adjusted; an Adj Close column means dividends are in "
                            "a second series (dividend adjustment: see your corporate-actions table)")
    return _pack(out, "date" if daily else "wall", t, o)


def _pack(out: dict, clock: str, t: list[int], o: list[list[float]]) -> dict:
    if not t:
        raise Refused("No bars found in the file. Nothing was added.")
    a = np.array(o, dtype=float)
    idx = np.argsort(np.array(t, dtype=np.int64), kind="stable")
    out.update(clock=clock, t=np.array(t, dtype=np.int64)[idx], open=a[idx, 0], high=a[idx, 1], low=a[idx, 2],
               close=a[idx, 3], volume=a[idx, 4])
    return out


# ---------------------------------------------------------------- settling what the data can show


def _bar_size(ts: np.ndarray) -> str:
    gaps = np.diff(ts) // NS
    inside = gaps[(gaps > 0) & (gaps < 7200)]
    if not len(inside):
        raise Refused("Not checked: too few bars to tell the bar size. Nothing was added.")
    vals, counts = np.unique(inside, return_counts=True)
    secs = int(vals[np.argmax(counts)])
    for k, v in BAR_SIZES.items():
        if v == secs:
            return k
    raise Refused(f"Bars {secs} seconds apart aren't a size the contract takes ({', '.join(BAR_SIZES)}). "
                  "Nothing was added.")


def _stamp_from_data(ts: np.ndarray, venue: str, bar_s: int) -> str | None:
    """'open' when sessions start at the open, 'close' when they start one bar later; None if it can't tell."""
    if venue not in cal.SESSION_OPEN_ET or bar_s >= 3600:
        return None
    starts = np.concatenate([[0], np.where(np.diff(ts) > 30 * 60 * NS)[0] + 1])
    m, _, _ = cal._local(ts[starts], cal.ET)
    op = cal.SESSION_OPEN_ET[venue]
    at_open, late = int((m == op).sum()), int((m == op + bar_s // 60).sum())
    if at_open >= 0.5 * len(starts) and at_open > late:
        return "open"
    if late >= 0.5 * len(starts) and late > at_open:
        return "close"
    return None


def _wall_to_utc(wall: np.ndarray, zone_name: str) -> np.ndarray:
    """Wall-clock times (read as if UTC) to UTC under a zone."""
    z = cal.zone(zone_name)
    hours = wall // (3600 * NS)
    uniq, inv = np.unique(hours, return_inverse=True)
    offs = []
    for hh in uniq:
        w = dt.datetime.fromtimestamp(int(hh) * 3600, dt.timezone.utc).replace(tzinfo=None)
        offs.append(int(cal._wall_off(z, w).total_seconds()))
    return wall - np.array(offs, dtype=np.int64)[inv] * NS


def _fits(ts: np.ndarray, venue: str) -> tuple[float, float]:
    ok = cal.in_session(venue, ts)
    week = (ts // NS // 86400 + 3) // 7
    worst = min(float(ok[week == w].mean()) for w in np.unique(week))
    return float(ok.mean()), worst


def settle_zone(wall: np.ndarray, venue: str, bar_s: int, stamp: str | None, first: str | None) -> dict:
    """Every candidate zone and stamp that fits the venue's hours; one distinct result is taken, else a question."""
    results = []
    for z in dict.fromkeys(([first] if first else []) + cal.CANDIDATES):
        utc = _wall_to_utc(wall, z)
        fits = []
        for st in ([stamp] if stamp else ["open", "close"]):
            u = utc - (bar_s * NS if st == "close" else 0)
            fit, worst = _fits(u, venue)
            sfd = None if stamp else _stamp_from_data(u, venue, bar_s)
            if fit >= FIT_ALL and worst >= FIT_WEEK and sfd != "close":
                fits.append((z, st, u, fit, sfd))
        if any(f[4] == "open" for f in fits):  # the stamp whose sessions start at the open wins for this zone
            fits = [f for f in fits if f[4] == "open"]
        results += [f[:4] for f in fits]
    distinct = []
    for z, st, u, fit in results:
        if not any(np.array_equal(u, d[2]) for d in distinct):
            distinct.append((z, st, u, fit))
    return {"distinct": distinct, "same_as": [r[0] for r in results]}


# ---------------------------------------------------------------- the recipe


def licence_of(path: Path) -> str | None:
    """The licence row of the vendor this file's shape is, or None: a file of the user's own, or one qwk can't place."""
    try:
        return LICENCE.get(detect(path))
    except (Refused, ValueError, OSError):
        return None


def detect(path: Path) -> str:
    from ..statement.rules import detect_shape
    b, name = _bytes(path)
    shape = (detect_shape(b) or {}).get("id")
    if b[:3] == b"DBN":
        raise Refused("A DBN file needs the databento package to read; fetch through `qwk data get` or save as CSV. "
                      "Nothing was added.")
    heads = set()
    if b[:4] != b"PAR1" and b[:2] != b"PK":
        rows = _rows(_text(b[:20000]))[0][:1]
        heads = {_norm(c) for c in rows[0]} if rows else set()
    for vendor, words in VENDOR_HEADERS.items():  # before formats.json: Tiingo fits Yahoo's, TradeStation TradingView's
        if words <= heads:
            return vendor
    if shape == "tradingview_chart" and heads & NOT_TRADINGVIEW:
        return "generic"
    if shape in ROUTED:
        raise Refused(ROUTED[shape])
    if shape == "kibot" and re.search(rb"[A-Za-z]", b.split(b"\n", 1)[0]):
        shape = None  # a Date,Time,Open,... header is any vendor's; Kibot's own files have no header
    if shape in SHAPE_RECIPE:
        return SHAPE_RECIPE[shape]
    return "generic"


def build(path: Path, recipe: str, answers: dict, out_dir: Path, retrieved_at: str | None = None,
          name: str | None = None) -> dict:
    """Parse, settle, and write contract bars plus dataset.toml into out_dir. Returns what was decided and why."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    if recipe == "auto":
        recipe = detect(path)
    if recipe not in RECIPES:
        raise Refused(f"No recipe {recipe!r}. Recipes: contract, {', '.join(RECIPES)}. Anything else: a converter.")
    b, inner = _bytes(path)
    if name is not None and inner == Path(path).name:
        inner = name  # a rebuild reads raw/<sha256>: the name it was added under
    p = _parse(recipe, b, inner, answers)
    questions = []
    symbol = answers.get("symbol") or p.get("symbol") or _symbol_from_name(name or Path(path).name) or \
        (_symbol_from_name(inner) if inner != (name or Path(path).name) else None)
    if not symbol:
        questions.append({"key": "symbol", "question": "Which symbol is in this file? The file doesn't say.",
                          "choices": None})
    fut = specs.future(symbol) if symbol else None
    venue = answers.get("venue") or (fut[2] if fut else ("XNYS" if recipe in ("lean", "alphavantage") else None))
    decided = {"recipe": recipe, "symbol": symbol, "notes": list(p["notes"]), "evidence": []}
    if recipe == "firstrate" and not re.search("unadj", name or Path(path).name, re.I):
        decided["notes"].append(
            "its name says the prices are adjusted. They are stored as they are, so they aren't the prices traded at the time: a price "
            "level, a stop in dollars or a share count from them is not real" if re.search("adj", name or Path(path).name, re.I) else
            "FirstRate sells the same bars adjusted and unadjusted, and nothing in this file says which: taken as unadjusted")
    t = p["t"]
    ninja, histdata = recipe == "ninjatrader_bars", any(HISTDATA_NAME.match(n) for n in (name or Path(path).name, inner))
    if p["clock"] == "date":
        bar, tz, stamp = "1d", "n/a (daily bars carry session_date)", "open"
        venue = venue or "unknown"
    else:
        bar = p.get("bar") or _bar_size(t)
        bar_s = BAR_SIZES[bar]
        if p["clock"] == "utc":
            tz = "UTC"
            venue = venue or "unknown"
            stamp = answers.get("stamp") or (_stamp_from_data(t, venue, bar_s) if venue in cal.VERIFIABLE and
                                             recipe == "generic" else None) or DEFAULT_STAMP.get(recipe, "open")
            decided["evidence"].append("time zone: UTC, fixed by the format")
            if stamp == "close":
                t = t - bar_s * NS
        else:
            zone_ans = answers.get("tz") or p.get("zone")
            fixed = FORMAT_TZ.get(recipe)
            if venue is None and not zone_ans and not fixed:
                questions.append({"key": "venue", "question": "Where does this trade? It sets the session hours that "
                                  "check the time zone.", "choices": ["CME_GLOBEX", "XNYS", "CRYPTO_24_7", "other"]})
            stamp_ans = answers.get("stamp")
            if zone_ans or (fixed and venue not in cal.VERIFIABLE):
                tz = zone_ans or fixed
                shown = _stamp_from_data(_wall_to_utc(t, tz), venue, bar_s) if venue in cal.VERIFIABLE else None
                stamp = stamp_ans or shown or ("open" if ninja and histdata else DEFAULT_STAMP.get(recipe, "open"))
                if ninja and not (stamp_ans or shown):
                    decided["notes"].append(BAR_TIME[stamp])
                venue = venue or "unknown"
                t = _wall_to_utc(t, tz) - (bar_s * NS if stamp == "close" else 0)
                decided["evidence"].append(f"time zone {tz}: {'your answer' if answers.get('tz') else 'named in the file' if zone_ans else 'fixed by the format'}")
            elif venue in cal.VERIFIABLE:
                res = settle_zone(t, venue, bar_s, stamp_ans, fixed)
                if len(res["distinct"]) == 1:
                    tz, stamp, t, fit = res["distinct"][0]
                    same = [z for z in res["same_as"] if z != tz]
                    decided["evidence"].append(
                        f"time zone {tz}, stamp {stamp}: {fit:.2%} of bars inside {venue} hours, every week >= "
                        f"{FIT_WEEK:.0%} (the DST gap-week test)" + (f"; the same instants under {', '.join(same)}"
                                                                     if same else ""))
                else:
                    zs = sorted({r[0] for r in res["distinct"]}) or ["none fits"]
                    questions.append({"key": "tz", "question": f"Which clock are these bars on? Fitting {venue} hours: "
                                      f"{', '.join(zs)}.", "choices": zs if res["distinct"] else None})
                    if ninja and len({r[1] for r in res["distinct"]}) > 1:
                        questions.append(BAR_TIME_QUESTION)
                    tz = stamp = None
            else:
                if venue is not None:
                    questions.append({"key": "tz", "question": f"Which time zone are the times in? {venue} hours can't "
                                      "check it." + (" HistData's files are on UTC-5 all year." if ninja else ""), "choices": None})
                    if ninja and not histdata and not stamp_ans:
                        questions.append(BAR_TIME_QUESTION)
                tz = stamp = None
    if questions:
        raise Questions(questions)
    a = {"open": p["open"], "high": p["high"], "low": p["low"], "close": p["close"], "volume": p["volume"]}
    units = answers.get("price_units")
    if units not in (None, "cents", "dollars"):
        decided["notes"].append(f"--answer price_units={units!r} isn't one qwk knows (cents or dollars): taken as not said")
        units = None
    if units == "cents":
        for k in ("open", "high", "low", "close"):
            a[k] = a[k] / 100
        decided["notes"].append("prices are in cents, by your answer: divided by 100")
    elif units is None and bar != "1d" and fut is not None:
        if specs.future(symbol) and not (fut[3][0] <= float(np.median(a["close"])) <= fut[3][1]) and \
                fut[3][0] <= float(np.median(a["close"])) / 100 <= fut[3][1] and np.all(a["close"] == np.round(a["close"])):
            for k in ("open", "high", "low", "close"):
                a[k] = a[k] / 100
            decided["notes"].append("prices are cents for this contract: divided by 100")
    cols = {k: pa.array(v) for k, v in a.items()}
    if bar == "1d":
        cols = {"session_date": pa.array(t.astype("datetime64[ns]").astype("datetime64[D]")), **cols}
    else:
        cols = {"ts": pa.array(t.astype(np.int64)), **cols}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(cols), out_dir / "bars.parquet")
    sc = {"contract": "qw-data-1", "kind": "bars", "symbol": symbol, "source": f"recipe {recipe}: {Path(path).name}",
          "venue": venue, "bar": bar, "original_tz": tz if bar != "1d" else "UTC", "stamp": "open",
          "price_units": "dollars" if units == "dollars" else "units", "adjustment": "none",
          "retrieved_at": retrieved_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
          "data": "bars.parquet"}
    if answers.get("currency"):
        sc["currency"] = str(answers["currency"]).strip().upper()
    if venue in cal.UNVERIFIABLE or (bar != "1d" and venue not in cal.VERIFIABLE):
        sc["venue"] = venue
    import json
    (out_dir / "dataset.toml").write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in sc.items()), encoding="utf-8")
    decided.update(bar=bar, tz=tz, stamp_in_file=stamp, venue=venue)
    return decided


def _symbol_from_name(name: str) -> str | None:
    m = re.match(r"([A-Z0-9]{1,6}(?:[FGHJKMNQUVXZ]\d{1,2})?)(?=$|[ _\-.])", HISTDATA_NAME.sub("", Path(name).name))
    return m[1] if m and not re.fullmatch(r"\d+", m[1]) else None
