# SPDX-License-Identifier: MIT
"""Synthetic bar files for the SKILLS7 tests. No real vendor data: made-up prices on real calendar dates."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

NS = 10**9
ET = ZoneInfo("America/New_York")


def rth_utc_ns(start: str, end: str, step_min: int = 30) -> np.ndarray:
    """Regular-hours bar opens (9:30 to 16:00 ET) on weekdays between the dates, as true UTC nanoseconds."""
    out, d, last = [], dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    while d <= last:
        if d.weekday() < 5:
            for m in range(9 * 60 + 30, 16 * 60, step_min):
                w = dt.datetime(d.year, d.month, d.day, m // 60, m % 60, tzinfo=ET)
                out.append(int(w.timestamp()) * NS)
        d += dt.timedelta(days=1)
    return np.array(out, dtype=np.int64)


def wall_as_utc_ns(true_ns: np.ndarray, fixed_hours: int | None = None) -> np.ndarray:
    """What a file holds if the ET wall time was written as if it were UTC (fixed_hours None), or if a fixed
    UTC-`fixed_hours` offset was used to turn ET wall times into UTC (so summer is an hour out)."""
    out = []
    for t in true_ns:
        wall = dt.datetime.fromtimestamp(int(t) // NS, ET).replace(tzinfo=None)
        if fixed_hours is None:
            out.append(int(wall.replace(tzinfo=dt.timezone.utc).timestamp()) * NS)
        else:
            out.append(int((wall + dt.timedelta(hours=fixed_hours)).replace(tzinfo=dt.timezone.utc).timestamp()) * NS)
    return np.array(out, dtype=np.int64)


def bars(ts: np.ndarray, base: float = 100.0) -> dict:
    n = len(ts)
    c = base + np.round(np.sin(np.arange(n) / 7.0), 3)
    return {"ts": ts, "open": c - 0.1, "high": c + 0.5, "low": c - 0.5, "close": c, "volume": np.full(n, 100.0)}


def write(path: Path, cols: dict) -> Path:
    t = pa.table({k: pa.array(v) for k, v in cols.items()})
    (pq.write_table if path.suffix == ".parquet" else pacsv.write_csv)(t, path)
    return path
