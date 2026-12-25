# SPDX-License-Identifier: MIT
"""The CME session template for E-mini S&P 500 (ES) futures: RTH/ETH, the daily 17:00-18:00 ET halt, DST shifts,
holiday closes and early halts, and the quarterly roll calendar. Used by `qwk`; `write_pine()` generates the Pine table.

Rule-based (US federal holidays, Easter, third-Friday expiries). The cross-check against exchange_calendars and
pandas_market_calendars runs where those are installed; see tests/test_cme_session.py.
Times are America/New_York wall-clock. One-off exchange decisions (an unusual Good Friday session, a national day of
mourning) are listed in EXCEPTIONS by hand and never inferred.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
ETH = ("18:00", "17:00")      # Globex: 18:00 the evening before to 17:00
HALT = ("17:00", "18:00")     # the daily maintenance halt
RTH = ("09:30", "16:15")      # the regular (pit-hours) session for equity-index futures, as charts show it
EARLY_HALT_HOLIDAY = "13:00"  # 12:00 CT on US holidays that don't close the exchange
EARLY_CLOSE_HALF_DAY = "13:15"  # 12:15 CT on the day after Thanksgiving and on Christmas Eve
MONTH_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}
EXCEPTIONS: dict[dt.date, str] = {
    dt.date(2018, 12, 5): "early halt 09:30 (national day of mourning, President Bush)",
    dt.date(2025, 1, 9): "early halt 09:30 (national day of mourning, President Carter)",
}


def _nth_weekday(y: int, m: int, weekday: int, n: int) -> dt.date:
    d = dt.date(y, m, 1)
    d += dt.timedelta(days=(weekday - d.weekday()) % 7)
    return d + dt.timedelta(weeks=n - 1)


def _last_weekday(y: int, m: int, weekday: int) -> dt.date:
    d = dt.date(y, m + 1, 1) - dt.timedelta(days=1) if m < 12 else dt.date(y, 12, 31)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def _observed(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=1) if d.weekday() == 5 else d + dt.timedelta(days=1) if d.weekday() == 6 else d


def easter(y: int) -> dt.date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def holidays(y: int) -> dict[dt.date, str]:
    """Each holiday mapped to 'closed' or an early-halt time (ET)."""
    out: dict[dt.date, str] = {}
    ny = _observed(dt.date(y, 1, 1))
    if ny.year == y:
        out[ny] = "closed"
    out[easter(y) - dt.timedelta(days=2)] = "closed"
    out[_observed(dt.date(y, 12, 25))] = "closed"
    for d in (_nth_weekday(y, 1, 0, 3), _nth_weekday(y, 2, 0, 3), _last_weekday(y, 5, 0),
              _observed(dt.date(y, 7, 4)), _nth_weekday(y, 9, 0, 1), _nth_weekday(y, 11, 3, 4)):
        out[d] = EARLY_HALT_HOLIDAY
    if y >= 2022:
        out[_observed(dt.date(y, 6, 19))] = EARLY_HALT_HOLIDAY
    out[_nth_weekday(y, 11, 3, 4) + dt.timedelta(days=1)] = EARLY_CLOSE_HALF_DAY
    xmas_eve = dt.date(y, 12, 24)
    if xmas_eve.weekday() < 5 and xmas_eve not in out:
        out[xmas_eve] = EARLY_CLOSE_HALF_DAY
    for d, why in EXCEPTIONS.items():
        if d.year == y:
            out[d] = why
    return dict(sorted(out.items()))


def dst_changes(y: int) -> dict[str, dt.date]:
    """US and EU clock changes, and the weeks the two are out of step (the session moves in UTC and in Europe)."""
    us_on, us_off = _nth_weekday(y, 3, 6, 2), _nth_weekday(y, 11, 6, 1)
    eu_on, eu_off = _last_weekday(y, 3, 6), _last_weekday(y, 10, 6)
    return {"us_start": us_on, "us_end": us_off, "eu_start": eu_on, "eu_end": eu_off}


def halt_utc(day: dt.date) -> tuple[str, str]:
    """The 17:00-18:00 ET halt on `day`, in UTC (it moves with US DST)."""
    a = dt.datetime.combine(day, dt.time(17, 0), NY).astimezone(dt.timezone.utc)
    return a.strftime("%H:%M"), (a + dt.timedelta(hours=1)).strftime("%H:%M")


def is_business_day(d: dt.date) -> bool:
    return d.weekday() < 5 and holidays(d.year).get(d) != "closed"


def expiry(y: int, month: int) -> dt.date:
    """The third Friday; the business day before it if that Friday is a closed holiday."""
    d = _nth_weekday(y, month, 4, 3)
    while not is_business_day(d):
        d -= dt.timedelta(days=1)
    return d


def roll_calendar(y0: int, y1: int) -> list[dict]:
    """ES quarterly contracts: expiry and the roll date (the Thursday eight days before expiry, the date volume moves)."""
    rows = []
    for y in range(y0, y1 + 1):
        for m, code in MONTH_CODES.items():
            e = expiry(y, m)
            roll = _nth_weekday(y, m, 4, 3) - dt.timedelta(days=8)
            while not is_business_day(roll):
                roll -= dt.timedelta(days=1)
            rows.append({"contract": f"ES{code}{y % 100:02d}", "expiry": e, "roll": roll})
    return rows


def template(y0: int = 2015, y1: int = 2026) -> dict:
    return {"symbol_root": "ES", "timezone": "America/New_York", "eth": ETH, "rth": RTH, "halt": HALT,
            "holidays": {d: v for y in range(y0, y1 + 1) for d, v in holidays(y).items()},
            "dst": {y: dst_changes(y) for y in range(y0, y1 + 1)}, "rolls": roll_calendar(y0, y1)}


def write_pine(y0: int = 2015, y1: int = 2026) -> str:
    """The generated Pine table: closed days, early halts and roll dates as timestamps (America/New_York)."""
    t = template(y0, y1)
    ts = lambda d, hm="00:00": f'timestamp("America/New_York", {d.year}, {d.month}, {d.day}, {int(hm[:2])}, {int(hm[3:])})'  # noqa: E731
    closed = [d for d, v in t["holidays"].items() if v == "closed"]
    early = [(d, v) for d, v in t["holidays"].items() if v != "closed"]
    early_hm = [(d, v if len(v) == 5 else "09:30") for d, v in early]
    lines = [
        f"// CME equity-index session table, {y0}-{y1}. Generated by futures/cme_session.py; do not edit.",
        "// SPDX-License-Identifier: MIT",
        "// Copyright (c) 2026 The Lens authors",
        f'cme_rth = "{RTH[0].replace(":", "")}-{RTH[1].replace(":", "")}"',
        f'cme_eth = "{ETH[0].replace(":", "")}-{ETH[1].replace(":", "")}"',
        f'cme_halt = "{HALT[0].replace(":", "")}-{HALT[1].replace(":", "")}"',
        "var cme_closed_days = array.from(" + ", ".join(ts(d) for d in closed) + ")",
        "var cme_early_days = array.from(" + ", ".join(ts(d) for d, _ in early_hm) + ")",
        "var cme_early_halts = array.from(" + ", ".join(ts(d, hm) for d, hm in early_hm) + ")",
        "var cme_roll_dates = array.from(" + ", ".join(ts(r["roll"]) for r in t["rolls"]) + ")",
        "var cme_expiries = array.from(" + ", ".join(ts(r["expiry"]) for r in t["rolls"]) + ")",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import sys
    from pathlib import Path
    out = Path(__file__).with_name("cme-session.pine")
    text = write_pine()
    if "--check" in sys.argv:
        sys.exit(0 if out.read_text(encoding="utf-8") == text else 1)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
