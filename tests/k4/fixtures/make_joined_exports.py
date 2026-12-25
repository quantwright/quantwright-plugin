# SPDX-License-Identifier: MIT
"""Writes the two files beside it: `python3 make_joined_exports.py`. Every price is made up (seeded), at levels neither market
has had. Each file is two exports pasted together, as small as the checks in test_k3_import_faults.py allow.

- USDJPY_M15_mt5.csv: the second export starts with its header row again and repeats the last bars of the first.
- ES_5min_2023_merged.csv: two weeks on Chicago time (sessions open at 17:00), then two weeks on New York time (18:00). Each
  session has 5-minute bars in its first and last hours and thinner ones between, with no gap over 30 minutes: a longer gap
  would read as a new session.
"""
from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _bars(rng: random.Random, price: int, n: int):
    """n bars in whole ticks, each opening at the last close."""
    for _ in range(n):
        o, c = price, price + int(rng.random() * 7) - 3
        yield o, max(o, c) + int(rng.random() * 3), min(o, c) - int(rng.random() * 3), c, 100 + int(rng.random() * 900)
        price = c


def usdjpy() -> str:
    head = "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"
    start, rows = dt.datetime(2024, 1, 2), []
    for i, (o, h, l, c, v) in enumerate(_bars(random.Random(1), 5000, 20)):
        rows.append(f"{start + dt.timedelta(minutes=15 * i):%Y.%m.%d\t%H:%M:%S}\t"
                    + "\t".join(f"{x / 1000:.3f}" for x in (o, h, l, c)) + f"\t{v}\t0\t10")
    return "\n".join([head, *rows[:12], head, *rows[8:]]) + "\n"


def es() -> str:
    minutes = [*range(0, 120, 5), *range(120, 1260, 30), *range(1260, 1380, 5)]  # a session is 23 hours
    days = [d for w in range(4) for d in (dt.datetime(2023, 10, 1) + dt.timedelta(days=7 * w + k) for k in range(5))]  # Sunday to Thursday
    bars, rows = _bars(random.Random(2), 200, len(minutes) * len(days)), []
    for i, day in enumerate(days):
        opens = day.replace(hour=17 if i < len(days) // 2 else 18)
        for m in minutes:
            o, h, l, c, v = next(bars)
            rows.append(f"{opens + dt.timedelta(minutes=m):%m/%d/%Y,%H:%M}," + ",".join(f"{x / 4:.2f}" for x in (o, h, l, c)) + f",{v}")
    return "\n".join(["Date,Time,Open,High,Low,Close,Volume", *rows]) + "\n"


FILES = {"USDJPY_M15_mt5.csv": usdjpy, "ES_5min_2023_merged.csv": es}

if __name__ == "__main__":
    for name, make in FILES.items():
        (HERE / name).write_text(make(), encoding="utf-8", newline="\n")
