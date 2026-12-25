# SPDX-License-Identifier: MIT
"""The data contract and the `dataset.toml` sidecar. DATA-CONTRACT.md is the prose version.

Every dataset enters the catalogue only as contract-shaped data plus a sidecar, passed by the verifier.
"""
from __future__ import annotations

import datetime as dt
import re
import tomllib
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from ..util import Refused

CONTRACT = "qw-data-1"
KINDS = {"bars", "trades", "events", "fundamentals", "macro", "cot", "roll_table", "corporate_actions",
         "options_chain", "order_book"}
LAGGED = {"fundamentals", "macro", "cot"}  # available_at = as_of refused unless a source field is cited
BAR_SIZES = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "1d": 86400}
PRICE_UNITS = {"units", "dollars", "cents", "1e-9", "deci-cents"}  # units: whole units of the file's own currency
STAMPS = {"open", "close"}

SIDECAR_REQUIRED = {
    "bars": ("contract", "kind", "symbol", "source", "venue", "bar", "original_tz", "stamp", "price_units",
             "adjustment", "retrieved_at", "data"),
}
SIDECAR_COMMON = ("contract", "kind", "source", "retrieved_at", "data")
# The sidecar never declares the multiplier or the licence row.
NEVER_DECLARED = {"multiplier": "the multiplier comes from qwk's contract-spec table",
                  "point_value": "the multiplier comes from qwk's contract-spec table",
                  "licence": "the licence row is set by a recipe or by you, never by a converter",
                  "license": "the licence row is set by a recipe or by you, never by a converter",
                  "licence_row": "the licence row is set by a recipe or by you, never by a converter",
                  "context_ok": "the licence row is set by a recipe or by you, never by a converter",
                  "egress": "the licence row is set by a recipe or by you, never by a converter"}


def read_sidecar(path: Path) -> dict:
    try:
        sc = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"Couldn't read {Path(path).name}: {e}. Nothing was added.")
    sc["_ignored"] = []
    for k, why in NEVER_DECLARED.items():
        if k in sc:
            if "licence" in why:  # an agent-declared licence row becomes Unknown
                sc.pop(k)
                sc["_ignored"].append(f"`{k}` ignored: {why}; the row is Unknown")
            else:
                raise Refused(f"Refused: dataset.toml declares `{k}`, which it may not ({why}). Nothing was added.")
    if sc.get("contract") != CONTRACT:
        raise Refused(f"Refused: dataset.toml must say contract = \"{CONTRACT}\". Nothing was added.")
    kind = sc.get("kind")
    if kind not in KINDS:
        raise Refused(f"Refused: dataset.toml kind {kind!r} isn't one of {sorted(KINDS)}. Nothing was added.")
    for k in SIDECAR_REQUIRED.get(kind, SIDECAR_COMMON):
        if k not in sc:
            raise Refused(f"Refused: dataset.toml is missing `{k}`. Nothing was added.")
    if kind == "bars":
        if sc["bar"] not in BAR_SIZES:
            raise Refused(f"Refused: bar {sc['bar']!r} isn't one of {sorted(BAR_SIZES)}. Nothing was added.")
        if sc["stamp"] not in STAMPS:
            raise Refused("Refused: stamp must be \"open\" or \"close\". Nothing was added.")
        if sc["price_units"] not in PRICE_UNITS:
            raise Refused(f"Refused: price_units must be one of {sorted(PRICE_UNITS)}. Nothing was added.")
        if "currency" in sc and not re.fullmatch(r"[A-Z]{3}", str(sc["currency"])):
            raise Refused("Refused: currency must be a three-letter code (EUR, USD, GBP). Nothing was added.")
        if sc["adjustment"] != "none":
            raise Refused("Refused: the contract takes unadjusted data only (adjustment = \"none\"); qwk builds "
                          "back- or ratio-adjusted series itself from the roll table. Nothing was added.")
    return sc


def read_table(path: Path, text: tuple = ()) -> pa.Table:
    """`text`: the columns of a CSV to leave as they are written."""
    p = Path(path)
    try:
        if p.suffix == ".parquet":
            return pq.read_table(p)
        if p.suffix == ".csv":
            return pacsv.read_csv(p, convert_options=pacsv.ConvertOptions(column_types=dict.fromkeys(text, pa.string())))
    except (OSError, pa.ArrowException) as e:
        raise Refused(f"Couldn't read {p.name}: {e}. Nothing was added.")
    raise Refused(f"Couldn't read {p.name}: the contract takes .parquet or .csv. Nothing was added.")


_DATE_NAMES = ("session_date", "date", "day", "datetime", "date time", "timestamp", "time", "ts")


def bars_table(path: Path, zone: str | None = None) -> pa.Table:
    """A bars file as every `--bars` reads it: the contract's columns, or a plain `Date,Open,High,Low,Close[,Volume]` file. A
    date with no time becomes `session_date`; a time that names its zone (`Z`, `+02:00`) becomes `ts`. A time without a zone is
    not guessed: `qwk data add` asks for it, unless the caller names the `zone` to try (`qwk session-align`, which measures the clock).
    Without a volume column the volume is 0."""
    try:
        t = read_table(path)
    except Refused:
        if Path(path).suffix != ".csv" or not Path(path).is_file() or b";" not in Path(path).read_bytes()[:65536].split(b"\n", 1)[0]:
            raise
        raise Refused(f"{Path(path).name} can't be read as it is: that takes columns separated by commas and a point in 0.5, not semicolons and "
                      f"0,5. `qwk data add {Path(path).name} --recipe auto` converts it and prints the path of the file to use here. Nothing was read.")
    if {"ts", "session_date"} & set(t.column_names):
        return t
    low = [c.strip().lower() for c in t.column_names]
    if len(set(low)) == len(low):
        t = t.rename_columns(low)
    name = next((c for c in _DATE_NAMES if c in t.column_names), None)
    if name is None:
        return t
    vals = [str(v).strip() for v in t.column(name).to_pylist()]
    i = t.column_names.index(name)
    try:
        if all(v[4:5] == "-" and not v[10:].strip("T0: ") for v in vals):
            t = t.set_column(i, "session_date", pa.array([dt.date.fromisoformat(v[:10]) for v in vals]))
        else:
            when = [dt.datetime.fromisoformat(v.replace("Z", "+00:00")) for v in vals]
            if zone and all(w.tzinfo is None for w in when):
                from .recipes import _wall_to_utc
                wall = np.array([w.replace(tzinfo=dt.timezone.utc).timestamp() for w in when], dtype=np.int64) * 10**9
                when = [dt.datetime.fromtimestamp(int(x) // 10**9, dt.timezone.utc) for x in _wall_to_utc(wall, zone)]
            if any(w.tzinfo is None for w in when):
                raise ValueError
            t = t.set_column(i, "ts", pa.array([int(w.timestamp()) * 10**9 + w.microsecond * 1000 for w in when], type=pa.int64()))
    except ValueError:
        raise Refused(f"{Path(path).name}: the times in `{name}` don't say their time zone, or aren't written year-month-day. "
                      f"`qwk data add {Path(path).name} --recipe auto` asks what is missing and prints the path of a file to use here. "
                      "Nothing was computed.")
    if "volume" not in t.column_names:
        t = t.append_column("volume", pa.array(np.zeros(t.num_rows)))
    return t


def price_bars(path: Path) -> pa.Table:
    """bars_table for what computes with the prices: a vendor's file in another shape is refused with the way to a file that works."""
    t = bars_table(path)
    if not ({"ts", "session_date"} & set(t.column_names) and {"open", "high", "low", "close"} <= set(t.column_names)):
        raise Refused(f"{Path(path).name} can't be used as bars as it is: that takes a date or time column and open, high, low and close, separated "
                      f"by commas. `qwk data add {Path(path).name} --recipe auto` converts it, asks what is missing and prints the path of the file "
                      "to use here. Versions already run on the original stay as they are and needn't run again. Nothing was computed.")
    return t


def col(t: pa.Table, name: str, dtype=float) -> np.ndarray:
    return np.asarray(t.column(name).to_numpy(zero_copy_only=False), dtype=dtype)


def bars_arrays(t: pa.Table, daily: bool) -> dict:
    need = (["session_date"] if daily else ["ts"]) + ["open", "high", "low", "close", "volume"]
    missing = [c for c in need if c not in t.column_names]
    if missing:
        raise Refused(f"Refused: the bars are missing column(s) {', '.join(missing)} (DATA-CONTRACT.md). "
                      "Nothing was added.")
    out = {c: col(t, c) for c in ("open", "high", "low", "close", "volume")}
    if "oi" in t.column_names:
        out["oi"] = col(t, "oi")
    if daily:
        if "ts" in t.column_names:
            raise Refused("Refused: daily bars carry `session_date` with no time, not `ts`. Nothing was added.")
        d = t.column("session_date").to_pylist()
        try:
            out["session_date"] = np.array([np.datetime64(str(x)[:10], "D") for x in d])
        except ValueError:
            raise Refused("Refused: session_date must be YYYY-MM-DD dates with no time. Nothing was added.")
        if any(len(str(x)) > 10 and str(x)[10:].strip("T0: ") for x in d):
            raise Refused("Refused: session_date must be a date with no time. Nothing was added.")
    else:
        ts = t.column("ts")
        if not pa.types.is_integer(ts.type):
            raise Refused("Refused: `ts` must be int64 nanoseconds since 1970 UTC (DATA-CONTRACT.md). "
                          "Nothing was added.")
        out["ts"] = col(t, "ts", np.int64)
    return out


def require_increasing(a: dict, daily: bool) -> dict:
    """Refuse bars that repeat or step back in time, naming the first one (the sidecar engine's rule, and the
    catalogue's: `qwk data add` already refuses both). Used by the readers of a bars file that skip the catalogue."""
    key = a["session_date"].astype("datetime64[D]").astype(np.int64) if daily else a["ts"]
    bad = np.flatnonzero(np.diff(key) <= 0)
    if bad.size:
        i = int(bad[0]) + 1
        when = str(a["session_date"][i]) if daily else str(np.datetime64(int(a["ts"][i]), "ns"))
        kind = "repeats the time of" if key[i] == key[i - 1] else "is earlier than"
        raise Refused(f"Refused: the bars must be in strictly increasing time order. Bar {i} ({when}) {kind} bar {i - 1}. "
                      "Remove the repeated or out-of-order rows and read the file again. Nothing was computed.")
    return a
