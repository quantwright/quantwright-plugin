# SPDX-License-Identifier: MIT
"""`qwk data-audit`: facts about a local bar file. It reports; it changes nothing and writes nothing.

Checks: rows with no usable time, duplicate timestamps, time going backwards, gaps between bars, prices that are
zero, negative or missing, high under low and a close outside its bar, jumps between adjacent closes that look like a
split, and (when you name the venue) how many bars fall outside the venue's session and on how many of its trading days
there is no bar. Each finding is a count with the
first few places it was found. "None found" means none in what was checked; it never means the file is right.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from .data import calendars as cal
from .data import contract
from .util import Refused

NS = cal.NS
EXAMPLES = 5
JUMP = 0.30                  # an adjacent-close move this large is listed
SPLIT_RATIOS = (2, 3, 4, 5, 8, 10, 20)
SPLIT_TOL = 0.03             # within 3% of k or 1/k counts as split-like
SESSIONS = {"XNYS", "CME_GLOBEX"}
NOT_CHECKED_NOTE = "These checks read the file as it is. They do not tell you the prices are right."


def _when(t: int, daily: bool) -> str:
    if daily:
        return str(np.datetime64(int(t), "D"))
    return dt.datetime.fromtimestamp(t / NS, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _read(path: Path) -> tuple[dict, bool]:
    t = contract.bars_table(path)
    names = set(t.column_names)
    if "ts" in names:
        daily = False
        ts = np.asarray(t.column("ts").to_numpy(zero_copy_only=False))
        if not np.issubdtype(ts.dtype, np.integer):
            raise Refused("Not checked: `ts` must be int64 nanoseconds since 1970 UTC (DATA-CONTRACT.md).")
        key = ts.astype(np.int64)
    elif "session_date" in names:
        daily = True
        try:
            key = np.array([np.datetime64(str(x)[:10], "D").astype(np.int64) for x in t.column("session_date").to_pylist()],
                           dtype=np.int64)
        except ValueError:
            raise Refused("Not checked: session_date must be YYYY-MM-DD dates.")
    else:
        raise Refused("Not checked: the file has neither a `ts` column (UTC nanoseconds) nor a `session_date` column.")
    cols = {c: contract.col(t, c) for c in ("open", "high", "low", "close") if c in names}
    return {"key": key, **cols}, daily


def _examples(idx: np.ndarray, key: np.ndarray, daily: bool) -> list[str]:
    return [_when(int(key[i]), daily) for i in idx[:EXAMPLES]]


def audit(path: Path, venue: str | None = None, session: str = "rth", known: bool = True) -> dict:
    """`known`: the user named the venue, so one qwk doesn't know is refused; else (a dataset's own) that is only said."""
    if known and venue is not None and venue not in SESSIONS and cal.trading_days(venue, "2024-01-01", "2024-02-01") is None:
        raise Refused(f"No session rules for venue {venue}; session coverage knows {', '.join(sorted(SESSIONS))}, and missing days are checked for any "
                      "exchange by its four-letter code (XETR for Xetra, XLON for London). "
                      "Nothing was checked.")
    a, daily = _read(Path(path))
    key = a["key"]
    n = len(key)
    out: dict = {"file": Path(path).name, "rows": n, "kind": "daily" if daily else "intraday", "note": NOT_CHECKED_NOTE}
    if n == 0:
        raise Refused("Not checked: the file has no rows.")
    out["first"], out["last"] = _when(int(key.min()), daily), _when(int(key.max()), daily)
    d = np.diff(key)

    # Time order and duplicates.
    back = np.where(d < 0)[0] + 1
    # A repeat is any time that appears more than once, wherever it sits; the count is the extra rows.
    uniq, first_at, counts = np.unique(key, return_index=True, return_counts=True)
    rep = uniq[counts > 1]
    out["duplicate_timestamps"] = {"count": int(n - len(uniq)), "first": [_when(int(t), daily) for t in rep[:EXAMPLES]]}
    out["time_goes_backwards"] = {"count": int(len(back)), "first": _examples(back, key, daily)}

    # Gaps are read on the sorted, de-duplicated times, so they do not depend on the two findings above.
    u = np.unique(key)
    ud = np.diff(u)
    unit = 86400 if daily else NS
    out["gaps"] = _gaps(u, ud, unit, daily)
    out["trading_days"], holes = _trading_days(u, daily, venue)
    if daily and (said := cal.rows_while_shut(venue, _dates(u, daily, venue))):
        out["trading_days"]["rows_while_shut"] = said

    # Prices.
    px = {c: a[c] for c in ("open", "high", "low", "close") if c in a}
    missing_cols = [c for c in ("open", "high", "low", "close") if c not in px]
    out["price_columns_missing"] = missing_cols
    bad: dict = {}
    if px:
        stack = np.vstack(list(px.values()))
        nonfinite = ~np.isfinite(stack).all(axis=0)
        nonpos = (np.where(np.isfinite(stack), stack, 1.0) <= 0).any(axis=0)
        bad["missing_or_nan"] = {"count": int(nonfinite.sum()), "first": _examples(np.where(nonfinite)[0], key, daily)}
        bad["zero_or_negative"] = {"count": int(nonpos.sum()), "first": _examples(np.where(nonpos)[0], key, daily)}
        if "high" in px and "low" in px:
            hl = np.where(np.isfinite(px["high"]) & np.isfinite(px["low"]) & (px["high"] < px["low"]))[0]
            bad["high_under_low"] = {"count": int(len(hl)), "first": _examples(hl, key, daily)}
        if {"high", "low", "close"} <= set(px):
            ok = np.isfinite(px["close"]) & np.isfinite(px["high"]) & np.isfinite(px["low"])
            outside = np.where(ok & ((px["close"] > px["high"]) | (px["close"] < px["low"])))[0]
            bad["close_outside_bar"] = {"count": int(len(outside)), "first": _examples(outside, key, daily)}
    out["prices"] = bad

    # Split-like jumps: adjacent closes, in time order.
    out["jumps"] = _jumps(key, a.get("close"), daily)

    # Session coverage.
    if venue not in SESSIONS and not daily:
        out["session_coverage"] = {"checked": False, "why": "name a venue (--venue XNYS or CME_GLOBEX) to check it"}
    elif daily:
        out["session_coverage"] = {"checked": False, "why": "daily bars carry a date, not a time; nothing to place in a session"}
    else:
        inside = cal.in_session(venue, key, session)
        outs = np.where(~inside)[0]
        days = key // NS // 86400
        per_day = np.bincount((days - days.min()).astype(np.int64))
        seen = per_day[per_day > 0]
        med = float(np.median(seen))
        thin = int((seen < 0.5 * med).sum())
        out["session_coverage"] = {"checked": True, "venue": venue, "session": session if venue == "XNYS" else "globex",
                                   "bars_outside_session": int(len(outs)), "share_outside": float(len(outs) / n),
                                   "first_outside": _examples(outs, key, daily), "days_with_bars": int(len(seen)),
                                   "median_bars_per_day": med, "days_under_half_the_median": thin,
                                   "note": "Hours only: a holiday only removes bars."}
    flat = [("duplicate_timestamps", out["duplicate_timestamps"]["count"]), ("time_goes_backwards", out["time_goes_backwards"]["count"]),
            ("gaps", (out["gaps"]["within_a_day"]["count"] if "within_a_day" in out["gaps"] else 0) + holes),
            ("missing_days", out["trading_days"].get("missing", 0))]
    flat += [(k, v["count"]) for k, v in bad.items()] + [("jumps", out["jumps"]["count"])]
    if out["session_coverage"].get("checked"):
        flat.append(("outside_session", out["session_coverage"]["bars_outside_session"]))
    out["findings"] = {k: c for k, c in flat if c}
    return out


def _dates(u: np.ndarray, daily: bool, venue: str | None) -> np.ndarray:
    """The trading day of each bar."""
    return u.astype("datetime64[D]") if daily else cal.trading_day_of(venue, u)


def _trading_days(u: np.ndarray, daily: bool, venue: str | None) -> tuple[dict, int]:
    """(whole trading days with no bar, by the exchange's calendar, the longest stretch first; breaks that no usual holiday explains, counted
    only where the exchange isn't known)."""
    have = np.unique(_dates(u, daily, venue))
    due = cal.trading_days(venue, have[0], have[-1]) if venue else None
    if due is None:
        gone = [(a, b, len(cal.days_missing(None, a, b))) for a, b in zip(have, have[1:]) if (b - a).astype(int) > 5]
        gone = sorted((g for g in gone if g[2]), key=lambda g: -g[2])
        name = "name the exchange by its four-letter code, --venue XETR for Xetra or XNYS for US shares"
        why = (name if venue in (None, "", "unknown") else
               f"the calendar of {venue} doesn't hold all the days from {have[0]} to {have[-1]}" if cal.trading_days(venue, "2024-01-01", "2024-02-01") is not None
               else f"no calendar for venue {venue}: {name}")
        return {"checked": False, "why": why, **({"long_breaks": [f"{a} to {b}" for a, b, _ in gone[:EXAMPLES]]} if gone else {})}, len(gone)
    miss = np.setdiff1d(due, have)
    at = np.searchsorted(due, miss)  # neighbours in the calendar are one stretch
    runs = sorted(np.split(miss, np.flatnonzero(np.diff(at) > 1) + 1), key=len, reverse=True) if len(miss) else []
    return {"checked": True, "venue": venue, "missing": int(len(miss)),
            "longest": [str(r[0]) if len(r) == 1 else f"{r[0]} to {r[-1]} ({len(r)} days)" for r in runs[:EXAMPLES]]}, 0


def _gaps(u: np.ndarray, ud: np.ndarray, unit: int, daily: bool) -> dict:
    if len(u) < 3:
        return {"checked": False, "why": "fewer than 3 distinct times"}
    if daily:
        # A calendar gap of more than 4 days is listed; up to 4 is a weekend or a long weekend.
        big = np.where(ud > 4)[0]
        big = big[np.argsort(-ud[big], kind="stable")]  # the longest first
        return {"checked": True, "bar_size": "1 day", "within_a_day": {"count": 0},
                "longer_than_4_days": {"count": int(len(big)),
                                       "longest": [f"{_when(int(u[i]), True)} to {_when(int(u[i + 1]), True)}" for i in big[:EXAMPLES]]}}
    bar = max(int(np.median(ud)), 1)
    wide = np.where(ud > 1.5 * bar)[0]
    longer = wide[ud[wide] >= 20 * 3600 * NS]
    short = wide[ud[wide] < 20 * 3600 * NS]
    # A gap length that repeats on at least 3 days, and on a fifth of the days, is the session's own break (the
    # overnight gap of a day session, the hour off on futures); it is not listed as missing bars.
    ndays = max(len(np.unique(u // (86400 * NS))), 1)
    lengths, cnt = np.unique(ud[short], return_counts=True)
    regular = set(lengths[cnt >= max(3, 0.2 * ndays)].tolist())
    breaks = [i for i in short if int(ud[i]) in regular]
    short = np.array([i for i in short if int(ud[i]) not in regular], dtype=np.int64)
    order = short[np.argsort(-ud[short], kind="stable")] if len(short) else short
    return {"checked": True, "bar_size": f"{bar / (60 * NS):g} min", "within_a_day": {
                "count": int(len(short)), "missing_bars": int(sum(int(ud[i] // bar) - 1 for i in short)),
                "largest": [f"{_when(int(u[i]), False)} to {_when(int(u[i + 1]), False)}" for i in order[:EXAMPLES]]},
            "session_breaks": {"count": len(breaks), "note": "a gap length that repeats day after day is read as the session's own break"},
            "a_day_or_longer": {"count": int(len(longer)), "note": "nights, weekends and holidays are in here; not counted as findings"}}


def _near_split(ratio: float) -> str | None:
    for k in SPLIT_RATIOS:
        if abs(ratio * k - 1) <= SPLIT_TOL:
            return f"1 for {k}"
        if abs(ratio / k - 1) <= SPLIT_TOL:
            return f"{k} for 1"
    return None


def _jumps(key: np.ndarray, close: np.ndarray | None, daily: bool) -> dict:
    if close is None:
        return {"checked": False, "why": "no close column", "count": 0}
    o = np.argsort(key, kind="stable")
    c, k = close[o], key[o]
    ok = np.isfinite(c[1:]) & np.isfinite(c[:-1]) & (c[:-1] > 0) & (c[1:] > 0)
    r = np.where(ok, c[1:] / np.where(c[:-1] > 0, c[:-1], 1.0), 1.0)
    hit = np.where(np.abs(r - 1) >= JUMP)[0]
    rows = [{"at": _when(int(k[i + 1]), daily), "close_ratio": round(float(r[i]), 4), "near_split_ratio": _near_split(float(r[i]))}
            for i in hit[:EXAMPLES]]
    return {"checked": True, "threshold": f"{JUMP:.0%} between adjacent closes", "count": int(len(hit)), "first": rows,
            "note": "A jump can be a real move, a split, a roll or a bad print. This only lists where."}


def render(r: dict) -> str:
    """The same facts as the JSON, as lines for a person."""
    L = [f"{r['file']}: {r['rows']} {r['kind']} bars, {r['first']} to {r['last']}"]
    f = r["findings"]
    if not f and not r["trading_days"].get("rows_while_shut"):
        L.append("Found none of: duplicates, backwards time, gaps inside a day, bad prices, jumps, out-of-session bars "
                 "(in what was checked).")
    for k, c in f.items():
        L.append(f"- {k.replace('_', ' ')}: {c}")
    g = r["gaps"]
    if g.get("checked") and g.get("within_a_day", {}).get("count"):
        L.append(f"  largest gaps inside a day: {'; '.join(g['within_a_day']['largest'])}")
    td = r["trading_days"]
    if td.get("missing"):
        L.append(f"  trading days with no bar, longest stretch first: {'; '.join(td['longest'])}")
    if td.get("rows_while_shut"):
        L.append(f"  {td['rows_while_shut']}")
    if td.get("long_breaks"):
        L.append(f"  breaks that no usual holiday explains, longest first: {'; '.join(td['long_breaks'])}")
    if not td["checked"]:
        L.append(f"Missing trading days not checked: {td['why']}.")
    sc = r["session_coverage"]
    if not sc["checked"]:
        L.append(f"Session coverage not checked: {sc['why']}.")
    L.append(NOT_CHECKED_NOTE)
    return "\n".join(L)
