# SPDX-License-Identifier: MIT
"""Converter skeleton. Copy it next to the dataset, fill in DECLARED and the READ line, keep the drop log honest.

qwk runs it as `python -I converter.py <raw file> <out folder>`: the first argument is ONE raw file (not a folder), the
second is an empty folder to write into. It must write three things there:
  dataset.toml   the sidecar (DECLARED below, plus the name of the data file)
  bars.parquet   ts (int64 ns UTC, bar-open), open, high, low, close, volume; daily bars: session_date (a date) instead of ts
  drops.jsonl    one line per removal or addition: {"op": "drop|dedupe|merge|fill|split", "rows": n, "reason": "..."}
qwk counts the raw rows itself and checks that rows in, minus removed, plus added, equals the rows written.
If qwk cannot count your raw format (not CSV, TXT, JSON list or Parquet), declare `rows_in` in DECLARED; it is then shown as
"declared by the converter, not checked by qwk". If the raw file has more than one header line, set `header_rows`.
It never reads a key, never calls a network host and never imports a vendor package.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

DECLARED = {
    "symbol": "",            # one symbol per dataset, e.g. "ES" (the multiplier comes from qwk's table, never from here)
    "source": "",            # where the file came from, in your words
    "venue": "",             # e.g. CME_GLOBEX, XNYS, CRYPTO_24_7
    "bar": "",               # 1m 5m 15m 30m 1h 1d
    "original_tz": "",       # the clock the raw file's times are on, e.g. America/Chicago; convert to UTC in to_ns() below
    "price_units": "",       # units (of its currency), dollars, cents, 1e-9 or deci-cents: the raw file's units (qwk checks them against its table)
    "retrieved_at": "",      # when you got the file, ISO UTC, e.g. 2026-11-20T10:00:00Z; bars closing after it are dropped
    "stamp": "open",         # the raw file's convention, "open" or "close"; the bars you write must be bar-open
    "adjustment": "none",    # unadjusted only; qwk builds adjusted series itself
    "header_rows": 1,        # header lines in the raw file (qwk uses it to count the rows in)
    # "rows_in": 0,          # only when qwk cannot count the raw format
}


def to_ns(text: str, fmt: str) -> int:
    """Parse a timestamp that is already UTC. Convert other zones before this point."""
    dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) * 1_000_000_000


def convert(raw: Path, out_dir: Path) -> None:
    rows, drops, seen = [], [], set()
    # Daily bars: write "session_date" (datetime.strptime(text, fmt).date()) wherever "ts" stands below.
    with raw.open(newline="", encoding="utf-8-sig") as fh:
        for rec in csv.DictReader(fh):                          # READ: delimiter=";" for a European file, and 0,5 becomes 0.5 first
            ts = to_ns(rec["timestamp"], "%Y-%m-%d %H:%M:%S")   # READ: adjust the column names and the format
            if ts in seen:
                drops.append({"op": "dedupe", "rows": 1, "reason": "duplicate timestamp"})
                continue
            seen.add(ts)
            rows.append({"ts": ts, "open": float(rec["open"]), "high": float(rec["high"]),
                         "low": float(rec["low"]), "close": float(rec["close"]), "volume": float(rec["volume"])})
    rows.sort(key=lambda r: r["ts"])
    out_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({k: [r[k] for r in rows] for k in ("ts", "open", "high", "low", "close", "volume")}),
                   out_dir / "bars.parquet")
    (out_dir / "drops.jsonl").write_text("".join(json.dumps(d) + "\n" for d in drops), encoding="utf-8")
    side = {"contract": "qw-data-1", "kind": "bars", **DECLARED, "data": "bars.parquet", "drops": "drops.jsonl"}
    (out_dir / "dataset.toml").write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in side.items()), encoding="utf-8")


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
