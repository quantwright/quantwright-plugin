# SPDX-License-Identifier: MIT
"""Corporate actions from the user's own table.

The contract takes unadjusted prices plus a corporate-actions table beside them; qwk builds the adjusted series itself.
Columns (CSV or Parquet): `ex_date` (YYYY-MM-DD), `type` (split | dividend), `ratio` (a split's new shares per old:
2 for 2-for-1, 1.5 for 3-for-2; "2-for-1" is read too) and `amount` (a cash dividend per share). Ratio adjustment: every price before an
ex-date is multiplied by 1/ratio for a split, and by (1 - amount / the last close before the ex-date) for a dividend;
volume before a split is multiplied by the ratio. `splits` adjusts splits only (dividends stay unknown); `total`
adjusts both. Without a table, nothing is adjusted and the card says "dividends unknown".
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from ..util import Refused
from . import calendars as cal
from . import contract

NS = cal.NS
DIVIDENDS_UNKNOWN = "dividends unknown: no corporate-actions table"
SPLIT_RATIOS = (2.0, 1.5, 4 / 3, 3.0, 4.0, 5.0, 10.0)


def _ratio(given, row: int) -> float:
    """A split's new shares per old: 4 or "4-for-1". "4:1" is refused: people write it for both directions."""
    text = str(given if given is not None else "").strip().lower()
    pair = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(:|/|-?\s*for\s*-?)\s*(\d+(?:\.\d+)?)", text)
    try:
        r = float(pair[1]) / float(pair[3]) if pair else float(text)
    except (ValueError, ZeroDivisionError):
        r = 0.0
    if not 0 < r < float("inf"):
        raise Refused(f"Row {row}: a split needs a ratio above 0: the new shares per old one, 4 for a 4-for-1 split. Nothing was adjusted.")
    if pair and "for" not in pair[2] and r != 1:
        n = max(r, 1 / r)
        raise Refused(f"Row {row}: {text} is written for both directions. If one old share became {n:g}, write {n:g}; if {n:g} old shares became "
                      f"one, write {1 / n:g}. The prices before and after the day show which. Nothing was adjusted.")
    return r


def read_actions(path: Path) -> list[dict]:
    t = contract.read_table(Path(path))
    need = {"ex_date", "type"}
    if not need <= set(t.column_names):
        raise Refused("The corporate-actions table needs `ex_date` and `type` columns, with `ratio` for splits and "
                      "`amount` for dividends (DATA-CONTRACT.md). Your file has "
                      + ", ".join(f"`{c}`" for c in t.column_names) + ": rename them in a copy. Nothing was adjusted.")
    cols = {c: t.column(c).to_pylist() for c in t.column_names}
    out = []
    for i in range(t.num_rows):
        kind = str(cols["type"][i]).strip().lower()
        try:
            ex = np.datetime64(str(cols["ex_date"][i])[:10], "D")
        except ValueError:
            raise Refused(f"Row {i + 1}: ex_date must be YYYY-MM-DD. Nothing was adjusted.")
        if kind == "split":
            r = _ratio(cols.get("ratio", [None] * t.num_rows)[i], i + 1)
            out.append({"ex_date": ex, "type": "split", "ratio": r})
        elif kind == "dividend":
            amt = cols.get("amount", [None] * t.num_rows)[i]
            if amt is None or float(amt) < 0:
                raise Refused(f"Row {i + 1}: a dividend needs an amount of 0 or more. Nothing was adjusted.")
            out.append({"ex_date": ex, "type": "dividend", "amount": float(amt)})
        else:
            raise Refused(f"Row {i + 1}: type must be split or dividend. Nothing was adjusted.")
    out.sort(key=lambda a: a["ex_date"])
    return out


def bar_dates(a: dict) -> np.ndarray:
    """The session date of each bar: session_date for daily bars, the US Eastern date for intraday bars."""
    if "session_date" in a:
        return a["session_date"].astype("datetime64[D]")
    _, _, days = cal._local(a["ts"], cal.ET)
    return days.astype("datetime64[D]")


def factors(a: dict, actions: list[dict], mode: str) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(price factor, volume factor, notes) per bar."""
    if mode not in ("splits", "total"):
        raise Refused("--mode is splits or total.")
    d = bar_dates(a)
    pf, vf = np.ones(len(d)), np.ones(len(d))
    notes = []
    for act in actions:
        if act["type"] != "split" and mode == "splits":
            continue
        before = d < act["ex_date"]
        if not before.any() or before.all():
            notes.append(f"{act['type']} on {act['ex_date']} is outside the bars: not applied")
            continue
        if act["type"] == "split":
            pf[before] /= act["ratio"]
            vf[before] *= act["ratio"]
        else:
            prev_close = float(a["close"][np.where(before)[0][-1]])  # unadjusted: the last close before ex-date
            if act["amount"] >= prev_close:
                raise Refused(f"The dividend on {act['ex_date']} ({act['amount']:g}) is not below the close before it "
                              f"({prev_close:g}). Nothing was adjusted.")
            pf[before] *= 1 - act["amount"] / prev_close
    return pf, vf, notes


def adjust(a: dict, actions: list[dict], mode: str) -> tuple[dict, list[str]]:
    pf, vf, notes = factors(a, actions, mode)
    out = dict(a)
    for k in ("open", "high", "low", "close"):
        out[k] = a[k] * pf
    out["volume"] = a["volume"] * vf
    return out, notes


def suspected_splits(a: dict) -> list[str]:
    """Overnight moves within 1% of a split ratio, together with a step in volume: 'YYYY-MM-DD (about N-for-1)'."""
    d = bar_dates(a)
    starts = np.concatenate([[0], np.where(d[1:] != d[:-1])[0] + 1])
    if len(starts) < 6:
        return []
    out = []
    day_close = np.array([a["close"][s - 1] for s in starts[1:]])
    day_open = np.array([a["open"][s] for s in starts[1:]])
    vol_day = np.add.reduceat(a["volume"], starts)
    for j, (c, o) in enumerate(zip(day_close, day_open)):
        if o <= 0 or c <= 0:
            continue
        ratio = c / o
        hit = next((r for r in SPLIT_RATIOS if abs(ratio / r - 1) <= 0.01), None)
        if hit is None:
            continue
        k = j + 1  # index into starts of the ex-date session
        prev = np.median(vol_day[max(0, k - 5):k])
        nxt = np.median(vol_day[k:k + 5])
        if prev > 0 and nxt / prev >= 1 + 0.5 * (hit - 1):
            out.append(f"{d[starts[k]]} (about {_ratio_text(hit)})")
    return out


def _ratio_text(r: float) -> str:
    for txt, v in (("3-for-2", 1.5), ("4-for-3", 4 / 3)):
        if abs(r - v) < 1e-9:
            return txt
    return f"{r:g}-for-1"
