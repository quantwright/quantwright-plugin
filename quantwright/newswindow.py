# SPDX-License-Identifier: MIT
"""The news-window check on your own statement.

Which of your trades opened or closed near a scheduled US agency release (BLS, BEA, FOMC; public domain). The calendar
is a file of dated rows, each with its source URL and the date it was read; the window comes from your firm's dated
primary-source row (firm, account type, phase) or from minutes you type. Firms differ, so: "we checked US agency
releases; your firm's list decides". When the statement's clock zone is unknown, nothing is checked. Never on
TradingView data.

Calendar CSV: `at` (ISO time with its UTC offset, e.g. 2026-11-06T08:30:00-05:00), `agency` (BLS|BEA|FOMC), `event`,
`source_url`, `date_read`. The calendar shipped in data/us_agency_calendar.csv was read on 2026-11-27: FOMC meetings
2026-2027 (federalreserve.gov; 2027 dates tentative), BLS Employment Situation and CPI as its schedule pages list them
(only releases from Nov 2026 on; other BLS releases are not in it), BEA GDP and Personal Income and Outlays 2026-2027
(BEA's release_dates.json). Not the whole of any agency's calendar. Firm rule CSV: `firm`, `account`, `phase`, `minutes_before`, `minutes_after`, `source_url`,
`date_read` (the seven columns the server serves in /kit/news-calendar.json firm_rules).

The shipped firm rows (data/firm_news_rules.csv) are a made-up SAMPLE (Example Firm A to H, invented values) that shows the file's
shape; the real rows are not in this kit. Bring your own file with --firm-rules <your.csv>, typed from your firm's own page. They add `restricted` (yes, no or unknown), `restricts` (open-close:
no opening or closing in the window; open: no opening; flat: no position open in the window), `events` (fomc, nfp, cpi;
empty = the firm names no release, so every calendar row is checked and the firm's list decides) and a `note`. In your
own file, every row's source_url and date_read come from the firm's own page. A rule that is not recorded is `unknown` with a TODO; it is never guessed.
"""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

from .util import Refused

AGENCIES = {"BLS", "BEA", "FOMC"}
BUNDLED = Path(__file__).parent / "data" / "us_agency_calendar.csv"
BUNDLED_FIRMS = Path(__file__).parent / "data" / "firm_news_rules.csv"
# A firm's release names as its row writes them (events column, "|"-separated) -> the calendar rows they mean.
EVENT_KEYS = {"fomc": ("FOMC", ""), "nfp": ("BLS", "Employment Situation"), "cpi": ("BLS", "Consumer Price Index")}
COPY = "We checked US agency releases; your firm's list decides."
NOT_CHECKED = ("Not checked: the statement's clock zone is unknown. Say it with --statement-zone (an IANA zone such as "
               "Europe/Athens) or, for NinjaTrader, --utc-offset.")


def _rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def read_calendar(path: Path) -> list[dict]:
    out = []
    for i, r in enumerate(_rows(Path(path)), 2):
        agency = (r.get("agency") or "").strip().upper()
        if agency not in AGENCIES:
            raise Refused(f"Calendar line {i}: agency must be BLS, BEA or FOMC (US agency releases only). Nothing was checked.")
        if not (r.get("source_url") or "").startswith("https://") or not (r.get("date_read") or "").strip():
            raise Refused(f"Calendar line {i}: every row needs its source_url and the date_read. Nothing was checked.")
        try:
            at = dt.datetime.fromisoformat((r.get("at") or "").strip())
        except ValueError:
            at = None
        if at is None or at.tzinfo is None:
            raise Refused(f"Calendar line {i}: `at` needs a time with its UTC offset. Nothing was checked.")
        out.append({"at": at.astimezone(dt.timezone.utc), "agency": agency, "event": (r.get("event") or "").strip(),
                    "source_url": r["source_url"].strip(), "date_read": r["date_read"].strip()})
    return out


def firm_window(path: Path, firm: str, account: str, phase: str) -> dict:
    for r in _rows(Path(path)):
        if (r.get("firm"), r.get("account"), r.get("phase")) == (firm, account, phase):
            restricted = (r.get("restricted") or "yes").strip().lower()
            if restricted == "unknown":
                raise Refused(f"The news rule for {firm} / {account} / {phase} isn't recorded yet, and qwk doesn't guess "
                              "a firm's rule. Type --minutes-before and --minutes-after from your firm's page. "
                              "Nothing was checked.")
            if not (r.get("source_url") or "").startswith("https://") or not (r.get("date_read") or "").strip():
                raise Refused("That firm row has no source_url or date_read: it can't be used. Nothing was checked.")
            if restricted == "no":
                raise Refused(f"{firm} / {account} / {phase}: the firm's page states no news restriction ("
                              f"{r['source_url']}, read {r['date_read']}). Nothing to check against. "
                              "Your firm's list decides.")
            events = [e for e in (r.get("events") or "").split("|") if e]
            bad = [e for e in events if e not in EVENT_KEYS]
            if bad:
                raise Refused(f"That firm row names a release qwk doesn't know ({bad[0]}). Nothing was checked.")
            restricts = (r.get("restricts") or "open-close").strip()
            d = dt.date.fromisoformat(r["date_read"].strip())
            return {"before": float(r["minutes_before"]), "after": float(r["minutes_after"]),
                    "events": events, "restricts": restricts, "as_of": d.isoformat(),
                    "note": f"Firm rules as of {d.day} {d:%b %Y}; check your firm's current rules.",
                    "source": f"{firm} {account} {phase}: {r['source_url']} (read {r['date_read']})"}
    raise Refused(f"No row for {firm} / {account} / {phase} in the firm-rule file. Type --minutes-before and "
                  "--minutes-after instead. Nothing was checked.")


APART = 100  # days: every agency's releases here come at least once a quarter, so a longer break is a hole in the calendar


def coverage(calendar: list[dict]) -> dict:
    """{agency: [(first, last release on file), ...]}: the stretches whose releases are on file. Outside them the calendar says nothing."""
    out: dict = {}
    for ev in sorted(calendar, key=lambda ev: ev["at"]):
        spans, day = out.setdefault(ev["agency"], []), ev["at"].date()
        if spans and (day - spans[-1][1]).days <= APART:
            spans[-1] = (spans[-1][0], day)
        else:
            spans.append((day, day))
    return dict(sorted(out.items()))


OUTSIDE = ("Not checked: your trades run from {a} to {b}, and no release of those days is on file ({spans}). Look up the release dates of that time "
           "and give them with --calendar <file.csv>, with the columns at (such as 2025-06-06T08:30:00-04:00), agency (BLS, BEA or FOMC), event, "
           "source_url and date_read.")
PARTLY = ("Some trades lie outside the releases on file ({spans}), so nothing was checked for them there: {left}. Give the missing releases with "
          "--calendar.")


def _wanted(ev: dict, events: list[str] | None) -> bool:
    if not events:
        return True
    return any(ev["agency"] == EVENT_KEYS[e][0] and EVENT_KEYS[e][1] in ev["event"] for e in events)


def _utc(stamp: str, zone: str | None, offset_minutes: int | None) -> dt.datetime:
    t = dt.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    if offset_minutes is not None:
        return t.replace(tzinfo=dt.timezone.utc)  # the reader already moved these times to UTC
    return t.replace(tzinfo=ZoneInfo(zone)).astimezone(dt.timezone.utc)


def check(statement_read: dict, calendar: list[dict], before: float, after: float, *, zone: str | None,
          offset_minutes: int | None, window_source: str, events: list[str] | None = None,
          restricts: str = "open-close") -> dict:
    fmt = statement_read.get("format")
    if fmt != "ninjatrader":
        offset_minutes = None  # only the NinjaTrader reader moves times to UTC
    if zone is None and offset_minutes is None:
        return {"checked": False, "text": NOT_CHECKED}
    if zone is not None:
        try:
            ZoneInfo(zone)
        except Exception:  # noqa: BLE001 - zoneinfo raises several kinds
            raise Refused(f"{zone!r} isn't a time zone qwk knows. Nothing was checked.")
    lo, hi = dt.timedelta(minutes=before), dt.timedelta(minutes=after)
    on_file, calendar = coverage(calendar), [ev for ev in calendar if _wanted(ev, events)]
    spans = {who: on_file[who] for who in sorted({ev["agency"] for ev in calendar})}  # an agency's schedule is on file as a whole
    trades = statement_read["statement"]["trades"]
    days = [(_utc(t["openTime"], zone, offset_minutes).date(), _utc(t["closeTime"], zone, offset_minutes).date()) for t in trades]
    held = {who: [[any(a <= d <= b for a, b in on) for d in oc] for oc in days] for who, on in spans.items()}  # per trade: its opening, its closing
    left = {who: n for who, got in held.items() if (n := sum(not all(oc) for oc in got))}
    said = "; ".join(f"{who}: {', '.join(f'{a} to {b}' for a, b in on)}" for who, on in spans.items()) or "none"
    shown = {who: [[str(a), str(b)] for a, b in on] for who, on in spans.items()}
    if days and not any(any(oc) for got in held.values() for oc in got):
        return {"checked": False, "trades": len(trades), "coverage": shown,
                "text": OUTSIDE.format(a=min(o for o, _ in days), b=max(c for _, c in days), spans=said)}
    hits = []
    for k, t in enumerate(statement_read["statement"]["trades"], 1):
        o, c = (_utc(t[s], zone, offset_minutes) for s in ("openTime", "closeTime"))
        for ev in calendar:
            a, b = ev["at"] - lo, ev["at"] + hi
            sides = [("opened", o)] + ([] if restricts == "open" else [("closed", c)])
            found = [w for w, u in sides if a <= u <= b]
            if restricts == "flat" and not found and o < a and c > b:
                found = ["open through"]  # held across the window: a flat rule is about positions, not just fills
            for when in found:
                hits.append({"trade": k, "when": when, "agency": ev["agency"], "event": ev["event"],
                             "release_utc": ev["at"].isoformat(), "source_url": ev["source_url"]})
    trades_hit = len({h["trade"] for h in hits})
    return {"checked": True, "trades": len(statement_read["statement"]["trades"]), "trades_near_a_release": trades_hit,
            "hits": hits, "window": {"minutes_before": before, "minutes_after": after, "source": window_source},
            "calendar_rows": len(calendar), "coverage": shown, "trades_not_covered": left,
            "text": " ".join([f"Your record shows {trades_hit} trade(s) opened or closed inside the window.",
                              *([PARTLY.format(spans=said, left=", ".join(f"{n} of {len(trades)} for {who}" for who, n in left.items()))] if left else []),
                              COPY])}


SERVED_COLUMNS = ("firm", "account", "phase", "minutes_before", "minutes_after", "source_url", "date_read")


def served_firm_rules(path: Path = BUNDLED_FIRMS) -> list[dict]:
    """The firm rows as the server's /kit/news-calendar.json `firm_rules` carries them (SRV): the seven columns
    only, and only rows that state a window with a source and a date. No-restriction and unknown rows stay out of it."""
    out = []
    for r in _rows(Path(path)):
        if (r.get("restricted") or "").strip().lower() == "yes" and (r.get("source_url") or "").startswith("https://") \
                and (r.get("date_read") or "").strip():
            out.append({k: r[k] for k in SERVED_COLUMNS})
    return out
