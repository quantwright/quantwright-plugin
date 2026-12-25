# SPDX-License-Identifier: MIT
"""`qwk route <symbol> <bar> <dates>`: which of the user's own datasets covers a request.

Local only. The server's "served or not served" comes from the connector's `describe_data`; the agent passes it in
with `--served yes|no`. Without it the line says the server was not asked. Nothing leaves the machine."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from ..util import Refused
from . import catalog


def parse_dates(text: str) -> tuple[dt.date, dt.date]:
    """`2020-01-01..2020-03-31` (or `:`); a single date means that one day."""
    parts = text.replace(":", "..").split("..")
    try:
        d = [dt.date.fromisoformat(p.strip()) for p in parts]
    except ValueError:
        raise Refused(f"Dates not understood: {text!r}. Write 2020-01-01..2020-03-31. Nothing was checked.")
    if len(d) > 2 or d[0] > d[-1]:
        raise Refused(f"Dates not understood: {text!r}. Write 2020-01-01..2020-03-31. Nothing was checked.")
    return d[0], d[-1]


def _span(a: dict) -> tuple[dt.date, dt.date]:
    if "ts" in a:
        days = np.asarray(a["ts"], dtype="int64").astype("datetime64[ns]").astype("datetime64[D]")
    else:
        days = np.asarray(a["session_date"]).astype("datetime64[D]")
    return days.min().astype(object), days.max().astype(object)


def local(symbol: str, bar: str, dates: str, home: Path | None = None) -> dict:
    """The newest version of each catalogued dataset with this symbol and bar; full cover wins, then partial."""
    lo, hi = parse_dates(dates)
    best = None
    for ds in catalog.ids(home):
        vs = catalog.versions(ds, home)
        if not vs:
            continue
        m = vs[-1]
        if m["symbol"].lower() != symbol.lower() or m["bar"] != bar:
            continue
        a, _ = catalog.load(ds, home=home)
        first, last = _span(a)
        cover = "full" if first <= lo and last >= hi else ("partial" if first <= hi and last >= lo else None)
        if cover and (best is None or (cover == "full" and best["cover"] != "full")):
            best = {"ds_id": ds, "version": m["version"], "cover": cover, "first": first.isoformat(),
                    "last": last.isoformat()}
    return best or {}


def line(symbol: str, bar: str, dates: str, served: str | None = None, home: Path | None = None) -> str:
    if served not in (None, "yes", "no"):
        raise Refused("--served is yes or no, as describe_data says. Nothing was checked.")
    got = local(symbol, bar, dates, home)
    if not got:
        mine = f"local: none for {symbol} {bar}"
    elif got["cover"] == "full":
        mine = f"local: {got['ds_id']} (yours)"
    else:
        mine = f"local: {got['ds_id']} (yours) covers only {got['first']}..{got['last']}"
    theirs = {"yes": "server: served", "no": "server: not served",
              None: "server: not asked (describe_data tells you)"}[served]
    return f"{mine} · {theirs}"
