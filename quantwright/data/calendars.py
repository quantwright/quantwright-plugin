# SPDX-License-Identifier: MIT
"""Venue session rules and the time-zone scorer (used as the verifier's evidence).

Times are checked in the venue's own zone with real DST rules (zoneinfo), so a file converted with a
fixed offset, or with Europe's DST dates instead of the US's, misfits in the DST gap weeks.
The hours don't model holidays: a holiday only removes bars, it never adds a bar outside the session. Whole missing days are read
against the exchange's own calendar (`trading_days`).
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import numpy as np

NS = 1_000_000_000
ET = ZoneInfo("America/New_York")


def _local(ts_ns: np.ndarray, tz) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """UTC ns -> (local minute of day, local weekday Mon=0, local date ordinal), per bar."""
    hours = ts_ns // (3600 * NS)
    uniq, inv = np.unique(hours, return_inverse=True)
    offs = np.array([int(dt.datetime.fromtimestamp(int(h) * 3600, tz).utcoffset().total_seconds())
                     for h in uniq], dtype=np.int64)
    local_s = ts_ns // NS + offs[inv]
    days = local_s // 86400
    minute = (local_s % 86400) // 60
    weekday = (days + 3) % 7  # 1970-01-01 was a Thursday
    return minute, weekday, days


def in_session(venue: str, ts_ns: np.ndarray, session: str = "rth") -> np.ndarray:
    """Boolean per bar-open timestamp: inside the venue's trading hours."""
    m, wd, _ = _local(ts_ns, ET)
    if venue == "CME_GLOBEX":
        # Sun 18:00 to Fri 17:00 ET, with the daily break 17:00-18:00 ET.
        brk = (m >= 17 * 60) & (m < 18 * 60)
        sat = wd == 5
        sun_early = (wd == 6) & (m < 18 * 60)
        fri_late = (wd == 4) & (m >= 17 * 60)
        return ~(brk | sat | sun_early | fri_late)
    if venue == "XNYS":
        lo, hi = (9 * 60 + 30, 16 * 60) if session == "rth" else (4 * 60, 20 * 60)
        return (wd < 5) & (m >= lo) & (m < hi)
    raise ValueError(f"no session rules for venue {venue}")


VERIFIABLE = {"CME_GLOBEX", "XNYS"}
UNVERIFIABLE = {"CRYPTO_24_7"}

# Session opens (ET minute of day) and the close that sets `available_at` for daily bars.
SESSION_OPEN_ET = {"CME_GLOBEX": 18 * 60, "XNYS": 9 * 60 + 30}
SESSION_CLOSE_ET = {"CME_GLOBEX": 17 * 60, "XNYS": 16 * 60}


# Which exchange calendar holds a venue's trading days. Any other four-letter exchange code (XETR, XLON, XTKS) is one by itself.
DAY_CALENDAR = {"CME_GLOBEX": "CMES", "CRYPTO_24_7": "24/7", "SIM": "24/5"}


def trading_days(venue: str | None, first, last) -> np.ndarray | None:
    """The venue's trading days from `first` to `last` (datetime64[D], both included), holidays left out; None when qwk has no calendar for it
    or for those years."""
    name = DAY_CALENDAR.get(str(venue), str(venue))
    if name not in DAY_CALENDAR.values() and not (len(name) == 4 and name.isalpha() and name.isupper()):
        return None
    import exchange_calendars as xc  # half a second to load, so only where it is asked for
    lo, hi = np.datetime64(first, "D"), np.datetime64(last, "D")
    try:  # a calendar wants more than a day or two: the ends are cut off again
        days = xc.get_calendar(name, start=str(lo - np.timedelta64(15, "D")), end=str(hi + np.timedelta64(15, "D"))).sessions.values.astype("datetime64[D]")
    except (xc.errors.CalendarError, ValueError):
        return None
    return days[(days >= lo) & (days <= hi)]


def trading_day_of(venue: str | None, ts_ns: np.ndarray) -> np.ndarray:
    """The trading day (datetime64[D]) each time belongs to: its date in the exchange's own zone, for a Globex evening the day after. A venue
    without a calendar is read in UTC."""
    name = DAY_CALENDAR.get(str(venue), str(venue))
    if venue == "CME_GLOBEX":
        return _local(ts_ns + 6 * 3600 * NS, ET)[2].astype("datetime64[D]")
    tz = ET if venue == "XNYS" else dt.timezone.utc
    if venue != "XNYS" and name not in DAY_CALENDAR.values() and trading_days(venue, "2024-01-01", "2024-02-01") is not None:
        import exchange_calendars as xc
        tz = xc.get_calendar(name, start="2024-01-01", end="2024-02-01").tz
    return _local(ts_ns, tz)[2].astype("datetime64[D]")


def closed_in_most_places(days: np.ndarray) -> np.ndarray:
    """Which of these days most exchanges are closed on: weekends, 24 to 26 and 31 December, New Year's Day, 1 May, Good Friday and Easter
    Monday. For a file whose exchange isn't known, so that a Christmas break isn't taken for a hole."""
    from dateutil.easter import easter
    out = ~np.is_busday(days)
    for i, d in enumerate(days.astype(object)):
        out[i] |= (d.month, d.day) in ((12, 24), (12, 25), (12, 26), (12, 31), (1, 1), (5, 1)) or (d - easter(d.year)).days in (-2, 1)
    return out


def days_missing(venue: str | None, before, after) -> np.ndarray:
    """The days strictly between two bars on which a bar was due: the venue's trading days, else every day most places trade on."""
    between = np.arange(np.datetime64(before, "D"), np.datetime64(after, "D"))[1:]
    if not len(between):
        return between
    due = trading_days(venue, between[0], between[-1])
    return between[~closed_in_most_places(between)] if due is None else due


def rows_while_shut(venue: str | None, days: np.ndarray, symbol: str | None = None) -> str | None:
    """What to say of daily bars dated on days the exchange was shut, or None. By the exchange's calendar where it is known. Where it isn't, only
    of 25 December and 1 January, when nearly every stock exchange is shut, and not of a file with weekends, a future or a currency pair."""
    from . import specs
    days = np.unique(days.astype("datetime64[D]"))
    if not len(days) or str(symbol or "").upper().startswith(specs.SIM_PREFIX):
        return None
    due = trading_days(venue, days[0], days[-1])
    if due is not None:
        shut, whose, then = np.setdiff1d(days, due), f"days {venue} was shut", "No trade could be filled then"
    else:
        if (~np.is_busday(days)).any() or specs.future(symbol or "") or _is_pair(symbol):
            return None
        shut = np.array([d for d in days if (d.astype(object).month, d.astype(object).day) in ((12, 25), (1, 1))], dtype="datetime64[D]")
        whose, then = "25 December or 1 January, when nearly every stock exchange is shut", "If this one was too, no trade could be filled then"
    if not len(shut):
        return None
    named = ", ".join(map(str, shut[:3])) + (f" and {len(shut) - 3} more" if len(shut) > 3 else "")
    return (f"{len(shut)} daily price row{'s are' if len(shut) > 1 else ' is'} dated on {whose} ({named}). {then}, and "
            "each such row counts as a trading day in the figures.")


def _is_pair(symbol: str | None) -> bool:
    """Whether a name is two currency, metal or coin codes: EURUSD, XAU/USD, BTC-USD."""
    import re
    s = re.sub(r"[^A-Z]", "", str(symbol or "").upper().rpartition(":")[2])
    return len(s) >= 6 and s[-3:] in {"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "SEK", "NOK", "DKK", "SDT", "SDC", "BTC"}


class _Fixed(dt.tzinfo):
    def __init__(self, hours: int, name: str):
        self._o, self._n = dt.timedelta(hours=hours), name

    def utcoffset(self, d):
        return self._o

    def dst(self, d):
        return dt.timedelta(0)

    def tzname(self, d):
        return self._n


class _NYPlus7(dt.tzinfo):
    """Broker "New York close" server time: US Eastern plus 7 hours, so UTC+2 in winter and UTC+3 in
    summer on the US DST dates (common on MT5 servers)."""

    def utcoffset(self, d):
        ny = (d.replace(tzinfo=None) - dt.timedelta(hours=7)).replace(tzinfo=ET)
        return ny.utcoffset() + dt.timedelta(hours=7)

    def dst(self, d):
        return dt.timedelta(0)

    def tzname(self, d):
        return "NY+7"


def zone(name: str):
    if name == "UTC":
        return dt.timezone.utc
    if name == "NY+7":
        return _NYPlus7()
    if name.startswith("UTC+") or name.startswith("UTC-"):
        return _Fixed(int(name[3:]), name)
    return ZoneInfo(name)


# Candidates scored against every declaration: exchange zones, UTC, US Eastern and Central,
# broker server time (fixed UTC+2/+3 and Europe's EET with EU DST dates), London.
CANDIDATES = ["UTC", "America/New_York", "America/Chicago", "Europe/London", "Europe/Athens", "NY+7",
              "UTC+2", "UTC+3", "UTC-5", "UTC-6"]


def _off(z, u: dt.datetime) -> dt.timedelta:
    """UTC offset of zone `z` at the UTC instant `u`."""
    if isinstance(z, _Fixed):
        return z._o
    if isinstance(z, _NYPlus7):
        return u.astimezone(ET).utcoffset() + dt.timedelta(hours=7)
    return u.astimezone(z).utcoffset()


def _wall_off(z, wall: dt.datetime) -> dt.timedelta:
    """UTC offset of zone `z` for the naive wall time `wall`."""
    if isinstance(z, (_Fixed, _NYPlus7)):
        return z.utcoffset(wall)
    return wall.replace(tzinfo=z).utcoffset()


def reinterpret(ts_ns: np.ndarray, declared: str, candidate: str) -> np.ndarray:
    """Data made by reading wall times in `declared`; return the UTC it would be if they were `candidate`'s."""
    if declared == candidate:
        return ts_ns
    dz, cz = zone(declared), zone(candidate)
    hours = ts_ns // (3600 * NS)
    uniq, inv = np.unique(hours, return_inverse=True)
    shift = []
    for h in uniq:
        u = dt.datetime.fromtimestamp(int(h) * 3600, dt.timezone.utc)
        off = _off(dz, u)
        wall = (u + off).replace(tzinfo=None)
        shift.append(int((off - _wall_off(cz, wall)).total_seconds()))
    return ts_ns + np.array(shift, dtype=np.int64)[inv] * NS


def weekly_fit(venue: str, ts_ns: np.ndarray, session: str = "rth") -> dict[int, float]:
    ok = in_session(venue, ts_ns, session)
    week = (ts_ns // NS // 86400 + 3) // 7
    out = {}
    for w in np.unique(week):
        sel = week == w
        out[int(w)] = float(ok[sel].mean())
    return out


def week_label(week: int) -> str:
    monday = dt.date(1970, 1, 1) + dt.timedelta(days=int(week) * 7 - 3)
    return monday.isoformat()
