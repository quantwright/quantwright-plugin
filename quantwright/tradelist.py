# SPDX-License-Identifier: MIT
"""A trade list as every command reads it (DATA-CONTRACT.md, `trades`): the words people write for a side, times in the shapes
people write them, thousands separators, and trades with no exit. What was decided is said in `notes`; what can't be told is a
message that names the cell, never a guess."""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import numpy as np

from .data import cells, contract
from .util import Refused

NS = 10**9
OPEN = 7_258_118_400 * NS  # the exit time of a trade whose exit is blank: 2200-01-01, after any tested date
NEED = ("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price")
MORE = ("pnl", "risk", "spread_entry", "spread_exit", "stop", "target")  # stop, target: the same-bar row
LONG = {"long", "buy", "b", "l", "1", "1.0", "+1", "bot", "bought", "buy to open", "bto", "long entry", "entry long", "enter long"}
SHORT = {"short", "sell", "s", "-1", "-1.0", "sld", "sold", "sell to open", "sto", "short entry", "entry short", "enter short",
         "sell short", "short sell", "ss"}
NO_ZONE = ("The times in the trade list name no time zone: read as UTC. If they are on another clock, write its offset into them, like "
           "2024-03-14 09:30-05:00.")
STILL_OPEN = ("{n} trade(s) in the list were still open when the test ended, so this figure leaves them out: it is of closed trades. "
              "`qwk card` values them.")
HALF = "{n} left out: {what}."
SAME_PRICE = 1e-6  # of the price: covers tiny rounding differences; coarser rounding can still split an entry
_ISO = re.compile(r"(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?)?)\s*(Z|[+-]\d{2}:?\d{2})?")


class Trades(dict):
    """The columns as arrays, with `notes` (what the reader has to be told), `kept` (the file's rows these are), and `every`: the
    times and exit prices of all the file's rows, those left out included (OPEN and nan where one can't be read), and in `doubt` whether a
    row's exit is before its entry or one of its times can't be read. `waiting`: the rows kept whose trade has another part that is still open
    or was left out, so the trade isn't whole. `left_out`: how many trades have a row left out."""
    notes: list[str]
    kept: np.ndarray
    waiting: np.ndarray
    left_out: int
    every: dict[str, np.ndarray]


def _blank(v) -> bool:
    return v is None or str(v).strip().lower() in ("", "nan", "nat", "none", "null", "-")


def _names(cells: list) -> list[str]:
    first: dict = {}  # nq and NQ are one name, written as it was first
    names = [first.setdefault(x.casefold(), x) for x in ("" if _blank(x) else str(x).strip() for x in cells)]
    only = set(names) - {""}
    return [*only] * len(names) if len(only) == 1 else names  # a blank cell is no name of its own


def sides(values) -> np.ndarray:
    """1.0 for long, -1.0 for short, nan for a word that is neither."""
    words = [" ".join(re.sub(r"[_\-](?=\D)", " ", str("" if v is None else v)).lower().split()) for v in values]
    return np.array([1.0 if w in LONG else -1.0 if w in SHORT else np.nan for w in words], dtype=float)


def _numbers(t) -> tuple[dict[str, np.ndarray], list[str], np.ndarray, str]:
    """The number columns, what to say about them, the rows with a cell that isn't a number, and the first such cell. A trade list is comma-separated, so in a column of text the point is the
    decimal mark (1,100 is eleven hundred) unless a cell proves the comma (4.512,25)."""
    got, text, notes, bad, first = {}, {}, [], np.zeros(t.num_rows, dtype=bool), ""
    for k in (*NEED[3:], *MORE):
        if k not in t.column_names:
            continue
        v = t.column(k).to_pylist()
        if any(isinstance(x, str) for x in v):
            text[k] = ["" if _blank(x) else str(x) for x in v]
        else:
            got[k] = np.array([np.nan if x is None else float(x) for x in v], dtype=float)
    if text:
        groups = {k: [x for c in names if c in text for x in text[c]] for k, names in (
            ("prices", ("entry_price", "exit_price", "stop", "target")), *((k, (k,)) for k in ("qty", "pnl", "risk", "spread_entry", "spread_exit")))}
        fmt, example = cells.number_formats(groups, plain_dot=True, prices=tuple(groups))
        if fmt is None:
            notes.append(f"The trade list writes {example}: read with the point as the decimal mark, so a comma separates thousands.")
            fmt, _ = cells.number_formats(groups, answer=cells.POINT)
        for k, v in text.items():
            got[k] = np.array([cells.number(x, fmt.get(k, fmt["prices"])) if x else np.nan for x in v], dtype=float)
            wrong = np.array([bool(x) for x in v], dtype=bool) & np.isnan(got[k])
            if wrong.any() and not first:
                first = f"trade {wrong.argmax() + 1}'s {k} is {v[wrong.argmax()]!r}"
            bad |= wrong
    return got, notes, bad, first


def _epoch(vals: list[float]) -> tuple[float, str]:
    top = max(abs(v) for v in vals)
    return next((u, n) for lim, u, n in ((1e11, NS, "seconds"), (1e14, 10**6, "milliseconds"), (1e17, 10**3, "microseconds"),
                                         (float("inf"), 1, "nanoseconds")) if top < lim)


def _instant(v, order: str) -> tuple[int, str]:
    """(ns UTC, 'zone' | 'none' | 'day')."""
    if isinstance(v, dt.date) and not isinstance(v, dt.datetime):
        return int(np.datetime64(v, "ns").astype(np.int64)), "day"
    if isinstance(v, dt.datetime):
        zone = v.tzinfo is not None
        ns = getattr(v, "nanosecond", 0)
        v = v.astimezone(dt.timezone.utc).replace(tzinfo=None) if zone else v
        t = int(np.datetime64(v.replace(tzinfo=None), "us").astype(np.int64)) * 1000 + ns
        return t, "zone" if zone else "none" if t % (86400 * NS) else "day"
    s = str(v).strip()
    iso = _ISO.fullmatch(s)
    if iso:
        t = int(np.datetime64(iso[1].replace(" ", "T"), "ns").astype(np.int64))
        if not iso[2]:
            return t, "none" if t % (86400 * NS) else "day"
        off = 0 if iso[2] == "Z" else cells.clock("00:00" + iso[2])[3]
        return t - off * NS, "zone"
    day, _, rest = re.sub(r"(?<=\d)T(?=\d)", " ", s, count=1).partition(" ")
    ymd, clock = cells.date(day, order), cells.clock(rest) if rest.strip() else (0, 0, 0, None, None)
    if ymd is None or clock is None or clock[4]:
        raise ValueError
    t = int(dt.datetime(*ymd, *clock[:3], tzinfo=dt.timezone.utc).timestamp()) * NS
    return t - (clock[3] or 0) * NS, "zone" if clock[3] is not None else "none" if t % (86400 * NS) else "day"


def _day_number(v) -> bool:
    return re.fullmatch(r"(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])", str(v)) is not None  # 20240314


def times(columns: list[list]) -> tuple[list[np.ndarray], list[str], np.ndarray, str]:
    """Entry and exit times as ns UTC, read one way for all of them (a blank is OPEN), what to say about them, the rows with a time
    that can't be read, and the first such time."""
    every = [(k, i, v) for k, c in enumerate(columns) for i, v in enumerate(c)]
    n, vals = len(columns[0]), [v for _, _, v in every if not _blank(v)]
    notes: list[str] = []
    plain = [v for v in vals if isinstance(v, (int, float, np.integer)) or re.fullmatch(r"\d{9,}(\.\d+)?", str(v).strip())]
    if len(plain) * 2 > len(vals) and not all(_day_number(v) for v in plain):
        unit, name = _epoch([float(v) for v in plain])
        if unit != 1:
            notes.append(f"The times in the trade list are numbers: read as {name} since 1970, UTC.")
        ways = [lambda v: (int(v) * unit if float(v) == int(float(v)) else round(float(v) * unit), "zone")]
    else:
        shown = cells.day_order(re.split(r"[ T]", str(v).strip())[0] for v in vals)
        ways = [lambda v, o=o: _instant(v, o) for o in (("day-first", "month-first") if shown in (None, "mixed") else (shown,))]
    tried = []
    for read in ways:
        out, kinds, bad = np.full((len(columns), n), OPEN, dtype=np.int64), set(), np.zeros(n, dtype=bool)
        first = ""
        for k, i, v in every:
            try:
                out[k, i], kind = (OPEN, "open") if _blank(v) else read(v)
                kinds.add(kind)
            except (ValueError, OverflowError):
                bad[i], first = True, first or f"trade {i + 1}'s {NEED[k]} is {str(v)!r}"
        tried.append((int(np.sum(bad | (out[1] < out[0]))), out, kinds, bad, first))
    tried.sort(key=lambda w: w[0])
    wrong, out, kinds, bad, first = tried[0]
    # Day first or month first: the reading that leaves out far fewer trades is the right one
    if len(tried) == 2 and tried[1][0] < max(1, 5 * wrong) and not np.array_equal(out, tried[1][1]):
        raise Refused("The dates in the trade list could be day first or month first, and none of them settles it. Write them year first, "
                      "like 2024-03-14. Nothing was made.")
    if 2 * bad.sum() > n:
        raise Refused(f"Most times in the trade list aren't ones qwk reads: {first}. Write them like 2024-03-14 09:30:00, with Z or an offset "
                      "when they aren't UTC. Nothing was made.")
    back, blank = int(np.sum(~bad & (out[1] < out[0]) & (out[0] < OPEN))), int(np.sum(~bad & (out[1] < out[0]) & (out[0] == OPEN)))
    if 2 * back > n:
        raise Refused(f"{back} of {n} trades exit before they enter, so the times were probably misread. Write them like 2024-03-14 09:30:00. "
                      "Nothing was made.")
    if 2 * blank > n:
        raise Refused(f"{blank} of {n} trades have no entry time. Give each one, written like 2024-03-14 09:30:00. Nothing was made.")
    if 2 * wrong > n:
        kinds = [f"{k} {what}" for k, what in ((int(bad.sum()), f"have one qwk doesn't read ({first})"), (back, "exit before they enter"),
                                               (blank, "have no entry time")) if k]
        raise Refused(f"{wrong} of {n} trades have times that can't be right: {' and '.join(kinds)}. Write them like 2024-03-14 09:30:00. "
                      "Nothing was made.")
    return list(out), notes + ([NO_ZONE] if "none" in kinds else []), bad, first


def read_trades(path: Path, open_ok: bool = False) -> Trades:
    """The trade list as arrays. A trade with a blank exit was still open when the test ended: with `open_ok` its exit
    time is OPEN and its exit price nan, for a caller that values it; the other checks are of closed trades only, so it is
    left out and stderr says so. A trade with only half an exit, no entry or no quantity is left out for every caller, and so is one whose
    side, time or number can't be read or whose exit is before its entry; when most have such times, the list is refused."""
    t = contract.read_table(path, text=(*NEED[3:], *MORE))
    miss = [c for c in NEED if c not in t.column_names]
    if miss:
        raise Refused(f"The trade list is missing column(s) {', '.join(miss)} (DATA-CONTRACT.md, trades). Nothing was made.")
    words = t.column("side").to_pylist()
    side = sides(words)
    num, said, bad, cell = _numbers(t)
    (t_in, t_out), notes, no_date, when = times([t.column("entry_ts").to_pylist(), t.column("exit_ts").to_pylist()])
    notes += said
    no_time, no_price = t_out == OPEN, np.isnan(num["exit_price"])
    n = len(side)
    drop = np.zeros(n, dtype=bool)
    named = t.column("symbol").to_pylist() if "symbol" in t.column_names else []
    whose = -1 - np.arange(n)  # the trade of each row; one whose side, entry time or entry price can't be read is a trade of its own
    here = np.flatnonzero(~np.isnan(side) & (t_in < OPEN) & ~np.isnan(num["entry_price"]))
    for j, ks in enumerate(by_trade({"symbol": _names([named[i] for i in here]) if named else None, "side": side[here], "entry_ts": t_in[here],
                                     "entry_price": num["entry_price"][here]})):
        whose[here[ks]] = j

    def count(hit) -> int:
        return len(set(whose[hit].tolist()))
    unread, back = np.isnan(side), ~no_date & (t_out < t_in) & (t_in < OPEN)
    doubt = no_date | back
    k = next(iter(np.flatnonzero(unread)), 0)
    word = "blank" if not n or _blank(words[k]) else repr(str(words[k]))
    for hit, what in ((unread, f"a side qwk doesn't read (trade {k + 1}'s is {word}; it reads long or short, also buy and sell, b and s, 1 and -1)"),
                      (bad, f"a cell that isn't a number ({cell})"),
                      (no_date, f"a time qwk doesn't read ({when}; write it like 2024-03-14 09:30:00)"),
                      (back, f"an exit before its entry (first in trade {back.argmax() + 1 if n else 0})"),
                      ((t_in == OPEN) | np.isnan(num["entry_price"]) | np.isnan(num["qty"]), "no entry time, entry price or quantity"),
                      (~no_time & no_price, "an exit time but no exit price"), (no_time & ~no_price, "an exit price but no exit time")):
        hit &= ~drop
        if hit.any():
            alone = (whose[hit] < 0).any()  # nothing says which trade such a row belongs to
            notes.append(HALF.format(n=f"{int(hit.sum())} row(s)" if alone else f"{count(hit)} trade(s)", what=what))
            drop |= hit
    still = no_time & no_price & ~drop
    if still.any() and not open_ok:
        notes.append(STILL_OPEN.format(n=count(still)))
        drop |= still
    if n and drop.all():
        raise Refused(" ".join(notes) + " No trade is left. Nothing was made.")
    odd = count((side > 0) & (num["qty"] < 0) & ~drop)
    if odd:
        notes.append(f"{odd} trade(s) say long with a negative quantity: read as long.")
    kept = np.flatnonzero(~drop)
    names = _names([named[i] for i in kept]) if named else []
    tr = Trades(entry_ts=t_in[kept], exit_ts=t_out[kept], side=side[kept], qty=np.abs(num["qty"][kept]), entry_price=num["entry_price"][kept],
                exit_price=num["exit_price"][kept], symbol=names if any(names) else None)
    for k in MORE:
        if k in num:
            tr[k] = num[k][kept]
    tr.waiting, tr.left_out = (~still & np.isin(whose, whose[drop | still]))[kept], count(drop)
    tr.notes, tr.kept, tr.every = notes, kept, {"entry_ts": t_in, "exit_ts": t_out, "exit_price": num["exit_price"], "doubt": doubt,
                                                 "side": side, "symbol": _names(named) if named else None}
    if not open_ok:
        for line in notes:
            print(line, file=sys.stderr)
    return tr


def by_trade(tr: dict, bar=None) -> list[list[int]]:
    """The rows of each trade, in the list's order. A list has a row for each exit; one entry with all its exits is one trade: the same
    symbol, side, entry time and entry price (within SAME_PRICE). A run of the server has no entry prices: there it is the same side and
    entry bar (`bar`), as in the app."""
    of: dict = {}
    names, px = tr.get("symbol") or [""] * len(tr["side"]), tr.get("entry_price")
    at = tr["entry_ts"] if px is not None else bar
    for k in range(len(at)):
        trades = of.setdefault((names[k], float(tr["side"][k]), int(at[k])), [])
        for ks in trades:
            if px is None or abs(px[k] - px[ks[0]]) <= SAME_PRICE * abs(px[ks[0]]):
                ks.append(k)
                break
        else:
            trades.append([k])
    return sorted(ks for trades in of.values() for ks in trades)


def shares(tr: dict, ks: list[int]) -> list[float]:
    """Each row's share of its trade's size; equal ones when a row has no size."""
    size = [float(tr["qty"][k]) for k in ks]
    size = size if all(q > 0 and np.isfinite(q) for q in size) and len(ks) > 1 else [1.0] * len(ks)
    return [q / sum(size) for q in size]


def whole(tr: dict, net, still=None) -> dict:
    """The list with one row for each closed trade (by_trade): money, size and risk are added up over its parts, prices
    are weighted by size, and it leaves with its last part. `net`: each row's profit or loss. A trade that isn't whole (`still`, else
    the reader's `waiting`) isn't in it. `rows`: each trade's rows; `parts`: the profit or loss of each, in the order they left. A list with
    one exit for each trade comes back as it is."""
    net = np.asarray(net)
    still = tr.waiting if still is None else still
    of = [ks for ks in by_trade(tr) if not any(still[k] for k in ks)]
    parts = [net[sorted(ks, key=lambda k: tr["exit_ts"][k])] for ks in of]
    if len(of) == len(net):
        return {**tr, "net": net, "rows": of, "parts": parts}
    first = [ks[0] for ks in of]
    out = {"rows": of, "parts": parts, "net": np.array([net[ks].sum() for ks in of], dtype=float), "side": tr["side"][first], "entry_ts": tr["entry_ts"][first],
           "exit_ts": np.array([tr["exit_ts"][ks].max() for ks in of], dtype=np.int64), "symbol": [tr["symbol"][k] for k in first] if tr["symbol"] else None}
    for k in ("entry_price", "exit_price"):
        out[k] = np.array([tr[k][ks[0]] if len(set(tr[k][ks])) == 1 else np.dot(shares(tr, ks), tr[k][ks]) for ks in of], dtype=float)
    return {**out, **{k: np.array([tr[k][ks].sum() for ks in of], dtype=float) for k in ("qty", "risk") if k in tr}}
