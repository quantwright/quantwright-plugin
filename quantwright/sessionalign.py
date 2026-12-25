# SPDX-License-Identifier: MIT
"""`qwk session-align`: is a bar file's clock on the exchange's clock?

Intraday bars carry UTC nanoseconds at bar open. A file converted with the wrong zone, a fixed offset in place of
daylight saving, or a broker server clock (US Eastern plus 7 hours, or Europe's switch dates) puts bars outside the
venue's session by whole hours. For each week this tries whole-hour corrections from -14 to +14 and keeps those
that put the most bars inside the session. It reports the correction per week, whether it is one constant, and the weeks
where it changes (a daylight-saving mismatch shows as a change of one hour in the weeks between the two switch dates).

Nothing is written unless `write_aligned` names a new file, and never over the input. Only whole hours are tried; a
half-hour zone is reported as "no good fit". A session has to be narrow enough to tell hours apart: a 24-hour
market with a one-hour break (CME Globex) is read on that break and the weekend, so a file without them is ambiguous.
"""
from __future__ import annotations

import datetime as dt
from itertools import groupby
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from .data import calendars as cal
from .data import contract
from .util import Refused

NS = cal.NS
HOUR = 3600 * NS
SHIFTS = list(range(-14, 15))
VENUES = cal.VERIFIABLE | {"FX"}
GOOD = 0.98          # a week fits when this share of its bars are inside the session
SAID = 5  # changes and stretches named one by one


def _inside(venue: str, ts: np.ndarray, session: str) -> np.ndarray:
    if venue == "FX":  # spot FX: Sunday 17:00 to Friday 17:00 New York, no daily break
        m, wd, _ = cal._local(ts, cal.ET)
        return ~((wd == 5) | (wd == 6) & (m < 17 * 60) | (wd == 4) & (m >= 17 * 60))
    return cal.in_session(venue, ts, session)


def _week(ts: np.ndarray) -> np.ndarray:
    return (ts // NS // 86400 + 3) // 7


def _day(ts: int, clock) -> str:
    """The day a bar has in the file: on the clock its times were read with."""
    return dt.datetime.fromtimestamp(int(ts) // NS, clock).date().isoformat()


def detect(ts: np.ndarray, venue: str, session: str = "rth", clock=dt.timezone.utc) -> dict:
    if venue not in VENUES:
        raise Refused(f"No session rules for venue {venue}; session-align knows {', '.join(sorted(VENUES))}. "
                      "Nothing was checked.")
    if len(ts) < 2:
        raise Refused("Not checked: too few bars.")
    wk = _week(ts)
    fits = np.array([_inside(venue, ts + h * HOUR, session) for h in SHIFTS])   # (shift, bar)
    weeks = []
    for w in np.unique(wk):
        sel = wk == w
        share = fits[:, sel].mean(axis=1)
        best = float(share.max())
        tied = [SHIFTS[i] for i in np.where(share >= best - 1e-12)[0]]
        weeks.append({"week": cal.week_label(int(w)), "bars": int(sel.sum()), "best_share": best,
                      "first_day": _day(ts[sel].min(), clock), "last_day": _day(ts[sel].max(), clock),
                      "as_is_share": float(share[SHIFTS.index(0)]), "best_shifts_hours": tied, "_w": int(w)})
    # The file-wide correction: the shift that is among the best in the most weeks, then the smallest in size.
    votes = {h: sum(h in x["best_shifts_hours"] for x in weeks if x["best_share"] >= GOOD) for h in SHIFTS}
    good = [x for x in weeks if x["best_share"] >= GOOD]
    overall = max(SHIFTS, key=lambda h: (votes[h], -abs(h)))
    for x in weeks:
        x["correction_hours"] = (x["best_shifts_hours"][0] if len(x["best_shifts_hours"]) == 1
                                 else overall if overall in x["best_shifts_hours"] else None)
        if x["best_share"] < GOOD:
            x["correction_hours"] = None
    unfit = [x for x in weeks if x["best_share"] < GOOD]
    ambiguous = [x for x in good if len(x["best_shifts_hours"]) > 1]
    used = [x["correction_hours"] for x in weeks if x["correction_hours"] is not None]
    changes = [{"from_week": a["week"], "to_week": b["week"], "last_day": a["last_day"], "first_day": b["first_day"], "from_hours": a["correction_hours"], "to_hours": b["correction_hours"]}
               for a, b in zip(weeks, weeks[1:])
               if a["correction_hours"] is not None and b["correction_hours"] is not None
               and a["correction_hours"] != b["correction_hours"]]
    if not good:
        status = "no_good_fit"
    elif len(set(used)) == 1 and not unfit and not ambiguous:
        status = "constant"
    elif len(set(used)) == 1 and not unfit:
        status = "constant_but_some_weeks_ambiguous"
    elif changes:
        status = "switches"
    else:
        status = "mixed"
    for x in weeks:
        del x["_w"]
    all_in_as_is = float(_inside(venue, ts, session).mean())
    return {"venue": venue, "session": session, "status": status, "bars": int(len(ts)), "weeks": len(weeks),
            "share_in_session_as_is": all_in_as_is,
            "constant_correction_hours": overall if status.startswith("constant") else None,
            "changes": changes[:10], "weeks_changing": len(changes), "weeks_with_no_good_fit": len(unfit),
            "weeks_ambiguous": len(ambiguous), "per_week": weeks}


def _ahead(correction: int) -> str:
    return "right" if not correction else f"{abs(correction)} h {'ahead' if correction < 0 else 'behind'}"


def week_line(ts: np.ndarray) -> str | None:
    """For `qwk data add`, on intraday bars of a venue qwk has no hours for: what the clock looks like against the New York
    trading week, which FX, metals and index CFDs keep. None when neither form of it fits (the market keeps other hours)."""
    for venue, says in (("CME_GLOBEX", "closed 17:00 to 18:00 and at the weekend"), ("FX", "Sunday 17:00 to Friday 17:00")):
        r = detect(ts, venue)
        if r["weeks_ambiguous"] * 2 > r["weeks"]:   # hours that fit at several shifts say nothing about the clock
            continue
        c, more = r["constant_correction_hours"], f" (`qwk session-align <file> --venue {venue}` says more, and writes a corrected copy)"
        if r["status"] == "switches" and not r["weeks_with_no_good_fit"]:
            a = r["changes"][0]
            return (f"off. Against the New York trading week ({says}) the file's hours are {_ahead(a['from_hours'])}, and from the week of "
                    f"{a['to_week']} {_ahead(a['to_hours'])} ({r['weeks_changing']} change(s) in all): the file's clock and the time zone "
                    f"you gave change to summer time on other dates{more}.")
        if c is not None:
            return (f"fits the New York trading week ({says}) as it is." if c == 0 else
                    f"off. Against the New York trading week ({says}) the file's hours are {_ahead(c)}{more}.")
    return None


def apply(ts: np.ndarray, report: dict) -> np.ndarray:
    """The timestamps with each week's correction added. Refuses where a week has no single correction."""
    by_week = {w["week"]: w["correction_hours"] for w in report["per_week"]}
    wk = _week(ts)
    out = ts.copy()
    for w in np.unique(wk):
        c = by_week[cal.week_label(int(w))]
        if c is None:
            raise Refused(f"No aligned copy written: the week of {cal.week_label(int(w))} has no single fitting correction.")
        out[wk == w] += c * HOUR
    return out


def _cme_template():
    """futures/cme_session.py (the CME session template), from the kit's folder; None if it isn't there."""
    import importlib.util

    from .kitroot import KIT_ROOT
    path = KIT_ROOT / "futures" / "cme_session.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("qw_cme_session", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cme_trading_days(ts: np.ndarray) -> dict:
    """Each bar's CME trading day from the session template. Globex opens at 18:00 ET (17:00 CT) the
    evening before, so Sunday-evening bars belong to Monday's session; a closed holiday moves them to the next business
    day. Bars in the 17:00-18:00 ET halt are counted, not placed."""
    C = _cme_template()
    if C is None:
        return {"checked": False, "why": "the kit's futures/cme_session.py isn't installed"}
    hours = ts // HOUR
    uniq, inv = np.unique(hours, return_inverse=True)
    offs = np.array([int(dt.datetime.fromtimestamp(int(h) * 3600, C.NY).utcoffset().total_seconds()) for h in uniq],
                    dtype=np.int64)
    local_s = ts // NS + offs[inv]
    minute = (local_s % 86400) // 60
    halt = (minute >= 17 * 60) & (minute < 18 * 60)
    key = local_s // 86400 + (minute >= 18 * 60)
    days, kinv = np.unique(key, return_inverse=True)
    label = []
    for k in days:
        d = dt.date(1970, 1, 1) + dt.timedelta(days=int(k))
        while not C.is_business_day(d):
            d += dt.timedelta(days=1)
        label.append(d.isoformat())
    lab = np.array(label)[kinv]
    closed = np.array([not C.is_business_day(dt.date(1970, 1, 1) + dt.timedelta(days=int(k))) for k in days])[kinv]
    moved = int((closed & ~halt).sum())
    placed = ~halt
    sess, first_at, counts = np.unique(lab[placed], return_index=True, return_counts=True)
    first_ts = ts[placed][first_at]
    rows = [{"session": str(x), "first_bar": dt.datetime.fromtimestamp(int(t) // NS, dt.timezone.utc).strftime(
                 "%Y-%m-%d %H:%M UTC"), "bars": int(n)} for x, t, n in zip(sess, first_ts, counts)]
    return {"checked": True, "template": "futures/cme_session.py (ES: 18:00 ET open, 17:00-18:00 ET halt, holidays)",
            "count": len(rows), "first": rows[:5], "bars_in_halt": int(halt.sum()),
            "bars_moved_past_a_closed_day": moved}


def align_file(path: Path, venue: str, session: str = "rth", write_aligned: Path | None = None) -> dict:
    p = Path(path)
    try:
        t, assumed = contract.bars_table(p), False
    except Refused:  # times that name no zone: read them as New York's, so the correction found is what they are off by
        t, assumed = contract.bars_table(p, "America/New_York"), True
    if "ts" not in t.column_names:
        raise Refused("Not checked: session-align reads intraday bars with a `ts` column (UTC nanoseconds). "
                      "Daily bars carry a date and have no clock to align.")
    if not pa.types.is_integer(t.column("ts").type):
        raise Refused("Not checked: `ts` must be int64 nanoseconds since 1970 UTC (DATA-CONTRACT.md).")
    ts = contract.col(t, "ts", np.int64)
    rep = detect(ts, venue, session, cal.ET if assumed else dt.timezone.utc)
    rep["file"] = p.name
    rep["written"] = None
    rep["read_as"] = "America/New_York" if assumed else "UTC"
    if venue == "CME_GLOBEX":  # the trading day of each bar, on the corrected clock when there is one
        c = rep["constant_correction_hours"]
        rep["trading_days"] = cme_trading_days(ts + (c or 0) * HOUR)
    if write_aligned is not None:
        out = Path(write_aligned)
        if out.resolve() == p.resolve() or out.exists():
            raise Refused(f"No aligned copy written: {out} is the input or already exists. Pick a new file name; "
                          "the input is never changed.")
        if out.suffix != p.suffix:
            raise Refused(f"No aligned copy written: the copy must be a {p.suffix} file, like the input.")
        new = apply(ts, rep)
        i = t.column_names.index("ts")
        t2 = t.set_column(i, "ts", pa.array(new, type=pa.int64()))
        (pq.write_table if out.suffix == ".parquet" else pacsv.write_csv)(t2, out)
        rep["written"] = str(out)
    return rep


def _switches(year: int, zone) -> list[dt.date]:
    """The days on which this zone's clock changes in the year."""
    days = [dt.date(year, 1, 1) + dt.timedelta(i) for i in range(365)]
    off = [dt.datetime.combine(d, dt.time(12), zone).utcoffset() for d in days]
    return [b for b, x, y in zip(days[1:], off, off[1:]) if x != y]


def _between_switches(weeks: list) -> str | None:
    """What to say when the weeks an hour apart from the rest are exactly those in which New York has changed its clock and Europe has
    not, or the other way round. None when they aren't: then no cause is named."""
    known = [w for w in weeks if w["correction_hours"] is not None]
    gaps = []
    for year in sorted({int(w["week"][:4]) for w in known}):
        us, eu = _switches(year, cal.ET), _switches(year, ZoneInfo("Europe/Berlin"))
        if len(us) == len(eu) == 2:
            gaps += [("summer", us[0], eu[0]), ("winter", us[1], eu[1])]
    held = [(w, g) for w in known for g in gaps if min(g[1:]) < dt.date.fromisoformat(w["week"]) < max(g[1:])]
    inside = {w["correction_hours"] for w, _ in held}
    outside = {w["correction_hours"] for w in known if not any(w is x for x, _ in held)}
    if len(inside) != 1 or len(outside) != 1 or abs(inside.pop() - (usual := outside.pop())) != 1:
        return None
    seen = list(dict.fromkeys(g for _, g in held))
    says = "; ".join(f"to {to} time, New York changed on {us} and Europe on {eu}" for to, us, eu in seen[:2])
    return (f"These are the weeks between two clock changes: {says}{', and so on in the later years' if len(seen) > 2 else ''}. "
            + ("The file's clock changes on Europe's dates, not on New York's: it is probably in a European or a broker's time." if usual else
               "An hour's error in exactly these weeks usually means that a step on the way to this file used Europe's dates for New York's "
               "clock, or the other way round."))


def _off_weeks(weeks: list) -> str:
    """The weeks whose clock is off, each stretch by its first and last day: the reader need not work them out from the changes.
    Read from every week of the file; a week without one fitting correction ends a stretch and is counted elsewhere."""
    said = []
    for off, group in groupby(weeks, key=lambda w: w["correction_hours"]):
        w = list(group)
        if off:
            said.append(f"{len(w)} week{'s' if len(w) > 1 else ''}, {w[0]['first_day']} through {w[-1]['last_day']} "
                        f"(the file is {_ahead(off)}: add {off:+d} h)")
    more = len(said) - SAID
    return "; ".join(said[:SAID]) + (f"; and {more} more stretch{'es' if more > 1 else ''} (`--json` lists every week, "
                                     "`--write-aligned` writes a corrected copy)" if more > 0 else "")


def render(r: dict) -> str:
    L = [f"{r['file']}: {r['bars']} bars over {r['weeks']} weeks, read against {r['venue']} "
         f"({r['share_in_session_as_is']:.1%} inside the session as it is)."]
    if r.get("read_as") == "America/New_York":
        L.append("The file's times name no time zone, so they were read as New York time; an aligned copy holds them in UTC.")
    s = r["status"]
    if s.startswith("constant"):
        c = r["constant_correction_hours"]
        L.append("The clock fits as it is." if c == 0 else
                 f"One constant offset: adding {c:+d} h to every timestamp puts the bars inside the session.")
    elif s == "switches":
        L.append(f"The offset changes {r['weeks_changing']} time(s){', the first ' + str(SAID) if r['weeks_changing'] > SAID else ''}: " + "; ".join(
            f"{c['from_hours']:+d} h to {c['to_hours']:+d} h between {c['last_day']} and {c['first_day']}"
            for c in r["changes"][:SAID]) + ". " + (_between_switches(r["per_week"]) or
            "They don't match the weeks between New York's and Europe's clock changes, so the cause isn't known from the dates."))
        L.append(f"To correct: {_off_weeks(r['per_week'])}." + (" Days are in UTC." if r["read_as"] == "UTC" else " Days are the file's own."))
    elif s == "no_good_fit":
        L.append("No whole-hour correction puts most bars inside the session. A half-hour zone, a mixed file or the wrong venue "
                 "would look like this.")
    else:
        L.append("The file does not fit one reading; see the weeks.")
    if r["weeks_with_no_good_fit"]:
        L.append(f"{r['weeks_with_no_good_fit']} week(s) have no good fit.")
    if r["weeks_ambiguous"]:
        L.append(f"{r['weeks_ambiguous']} week(s) fit more than one whole-hour correction (too little of the session in the file to tell).")
    td = r.get("trading_days")
    if td and td["checked"]:
        L.append(f"CME trading days ({td['template']}): {td['count']}; bars from 18:00 ET count toward the next day's "
                 f"session (Sunday evening is Monday)" + (f"; {td['bars_in_halt']} bar(s) in the 17:00-18:00 ET halt"
                                                          if td["bars_in_halt"] else "") + ".")
    elif td:
        L.append(f"CME trading days not checked: {td['why']}.")
    L.append(f"Written: {r['written']}. Its times are in UTC, not in the file's old clock and not in the market's local time." if r["written"]
             else "Written: nothing (the file was not changed).")
    return "\n".join(L)
