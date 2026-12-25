# SPDX-License-Identifier: MIT
"""Contract shapes for the user's own options chains and order books.

Only server-side options data needs a licence; the user's own chains and books are theirs. These are checked, never
catalogued in this build (as events and fundamentals): the verifier names every row that breaks a rule, so an agent's
converter can't hand over a crossed book or a chain whose bid sits above its ask.

options_chain: `as_of` (ns UTC or ISO), `available_at`, `underlying`, `expiry` (YYYY-MM-DD), `strike`, `right` (C|P),
`bid`, `ask`; optional `last`, `volume`, `oi`, `iv`, `underlying_price`.
order_book (market by price, as Databento MBP-10): `ts` (ns UTC), `side` (B|A), `level` (0 = best), `price`, `size`.
"""
from __future__ import annotations

import numpy as np

from ..util import utc_ns
from .verify import Report

OPTIONS_COLS = ("as_of", "available_at", "underlying", "expiry", "strike", "right", "bid", "ask")
BOOK_COLS = ("ts", "side", "level", "price", "size")


def _ns(values) -> np.ndarray:
    out = []
    for v in values:
        if isinstance(v, (int, np.integer)):
            out.append(int(v))
        else:
            out.append(utc_ns(v))
    return np.array(out, dtype=np.int64)


def verify_options(cols: dict) -> Report:
    r = Report()
    miss = [c for c in OPTIONS_COLS if c not in cols]
    if miss:
        r.refusals.append(f"An options chain needs column(s) {', '.join(miss)} (DATA-CONTRACT.md).")
        return r
    as_of, avail = _ns(cols["as_of"]), _ns(cols["available_at"])
    strike = np.asarray(cols["strike"], dtype=float)
    bid, ask = np.asarray(cols["bid"], dtype=float), np.asarray(cols["ask"], dtype=float)
    right = [str(x).upper() for x in cols["right"]]
    expiry = np.array([np.datetime64(str(x)[:10], "D") for x in cols["expiry"]])
    day = as_of.astype("datetime64[ns]").astype("datetime64[D]")
    checks = [
        ((avail < as_of), "row(s) are available before their as_of time"),
        ((strike <= 0), "row(s) have a strike of 0 or less"),
        (np.array([x not in ("C", "P") for x in right]), "row(s) have a right other than C or P"),
        ((bid < 0) | (ask < 0), "row(s) have a negative bid or ask"),
        ((bid > ask), "row(s) have the bid above the ask (a crossed quote)"),
        ((expiry < day), "row(s) expired before their as_of date"),
    ]
    for mask, text in checks:
        if mask.any():
            r.refusals.append(f"{int(mask.sum())} {text}.")
    keys = list(zip(as_of, cols["underlying"], expiry, strike, right))
    dup = len(keys) - len(set(keys))
    if dup:
        r.refusals.append(f"{dup} duplicate quote(s) (same as_of, underlying, expiry, strike and right).")
    if not r.refusals:
        r.checked.append("options chain: rights, strikes, expiries, bid <= ask, no duplicates, available_at >= as_of")
        r.declared.append("implied volatility and greeks: declared, not verified (qwk doesn't price options)")
    return r


def verify_book(cols: dict) -> Report:
    r = Report()
    miss = [c for c in BOOK_COLS if c not in cols]
    if miss:
        r.refusals.append(f"An order book needs column(s) {', '.join(miss)} (DATA-CONTRACT.md).")
        return r
    ts = _ns(cols["ts"])
    side = np.array([str(x).upper()[:1] for x in cols["side"]])
    level = np.asarray(cols["level"], dtype=np.int64)
    price = np.asarray(cols["price"], dtype=float)
    size = np.asarray(cols["size"], dtype=float)
    if not set(side) <= {"B", "A"}:
        r.refusals.append("side must be B (bid) or A (ask).")
        return r
    if (size < 0).any():
        r.refusals.append(f"{int((size < 0).sum())} level(s) have a negative size.")
    if (np.diff(ts) < 0).any():
        r.refusals.append("The snapshots are not in time order.")
    crossed = disorder = 0
    for t in np.unique(ts):
        sel = ts == t
        b = sel & (side == "B")
        a = sel & (side == "A")
        bp = price[b][np.argsort(level[b])]
        ap = price[a][np.argsort(level[a])]
        if len(bp) and len(ap) and bp[0] >= ap[0]:
            crossed += 1
        if (np.diff(bp) > 0).any() or (np.diff(ap) < 0).any():
            disorder += 1
    if crossed:
        r.refusals.append(f"{crossed} snapshot(s) have the best bid at or above the best ask (a crossed book).")
    if disorder:
        r.refusals.append(f"{disorder} snapshot(s) have levels out of price order (bids must fall, asks rise).")
    if not r.refusals:
        r.checked.append("order book: no crossed snapshot, levels in price order, sizes >= 0, time order")
    return r
