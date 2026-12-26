# SPDX-License-Identifier: MIT
"""The deterministic verifier. It never trusts the sidecar.

Every claim the data can confirm is checked: the time zone against the other candidates (with the DST
gap-week test), the session calendar, bar size, stamp convention, price units, the multiplier against
qwk's table, roll gaps against the roll table, and look-ahead rules. A mismatch refuses the import with
the reason. A claim the data can't confirm is reported as "declared, not verified" and never as a pass.
"""
from __future__ import annotations

import datetime as dt
import re

import numpy as np

from ..util import one_line, parse_iso
from . import calendars as cal
from . import specs
from .contract import BAR_SIZES, LAGGED

NS = cal.NS
TZ_OVERALL, TZ_WEEK = 0.999, 0.99


class Report:
    def __init__(self):
        self.refusals: list[str] = []
        self.checked: list[str] = []
        self.declared: list[str] = []
        self.warnings: list[str] = []
        self.derived: dict = {}
        self.qwk_dropped = 0

    @property
    def ok(self) -> bool:
        return not self.refusals

    def as_dict(self) -> dict:
        out = {"ok": self.ok, "refusals": self.refusals, "checked": self.checked,
               "declared_not_verified": self.declared, "derived": self.derived, "qwk_dropped": self.qwk_dropped}
        if self.warnings:  # a warning never refuses; the key appears only when there is one
            out["warnings"] = self.warnings
        return out


def _retrieved_ns(sc: dict) -> int:
    t = parse_iso(str(sc["retrieved_at"]))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp()) * NS


def verify_bars(a: dict, sc: dict, roll_table: dict | None = None, trades: dict | None = None,
                multiplier_override: float | None = None) -> tuple[Report, dict]:
    """Check contract bars against their sidecar. Returns the report and the bars qwk keeps."""
    r = Report()
    daily = sc["bar"] == "1d"
    bar_s = BAR_SIZES[sc["bar"]]
    sym = str(sc["symbol"])
    venue = str(sc["venue"])
    o, h, lo, c = a["open"], a["high"], a["low"], a["close"]
    n = len(c)
    if n == 0:
        r.refusals.append("The bars are empty.")
        return r, a
    if np.isnan(np.stack([o, h, lo, c])).any():
        r.refusals.append("Some bars have an empty price. Fill nothing silently: drop them in the converter "
                          "and log each drop.")
    broken = int(((h < np.maximum(o, c)) | (lo > np.minimum(o, c)) | (h < lo)).sum())
    if broken:
        r.refusals.append(f"{broken} bar(s) have a high below the open or close, or a low above them.")

    # ---- order, duplicates and retrieved_at ----
    key = a["session_date"].astype("datetime64[D]").astype(np.int64) if daily else a["ts"]
    d = np.diff(key)
    if (d == 0).any():
        r.refusals.append(f"{int((d == 0).sum())} duplicate timestamp(s). Dedupe in the converter and log it.")
    if (d < 0).any():
        r.refusals.append("The bars are not in time order.")
    ret = _retrieved_ns(sc)
    if daily:
        close_et = cal.SESSION_CLOSE_ET.get(venue, 24 * 60)
        avail = _daily_available_at(a["session_date"], close_et)
        keep = avail <= ret
        r.derived["available_at"] = f"session close from the {venue} calendar ({close_et // 60:02d}:{close_et % 60:02d} ET)" \
            if venue in cal.SESSION_CLOSE_ET else "end of the session date (venue close unknown)"
    else:
        keep = a["ts"] + bar_s * NS <= ret
    r.qwk_dropped = int((~keep).sum())
    if r.qwk_dropped:
        a = {k: v[keep] for k, v in a.items()}
        r.checked.append(f"qwk dropped {r.qwk_dropped} bar(s) that close after retrieved_at (no partial last bar)")
    if len(a["close"]) == 0:
        r.refusals.append("Every bar closes after retrieved_at.")
        return r, a

    # ---- time zone, calendar, bar size and stamp (intraday) ----
    if not daily:
        _check_time(r, a["ts"], sc, venue, bar_s)
    else:
        r.checked.append("daily bars use session_date with no time")

    # ---- units and multiplier ----
    _check_units(r, a, sc, sym)
    _check_volume(r, a, daily)
    if not specs.future(sym) and not sym.startswith(specs.SIM_PREFIX):  # splits and dividends
        from .actions import DIVIDENDS_UNKNOWN, suspected_splits
        for s in suspected_splits(a):
            r.declared.append(f"possible split on {s}: unadjusted prices need your corporate-actions table "
                              "(qwk data adjust)")
        r.declared.append(DIVIDENDS_UNKNOWN)
    _check_multiplier(r, sym, trades, multiplier_override)

    _check_adjustment(r, a, sc, sym, daily)
    _check_gaps(r, a, daily, venue, sym)

    # ---- rolls ----
    if sc.get("continuous"):
        if roll_table is None:
            r.refusals.append("A continuous futures series needs its roll table (DATA-CONTRACT.md).")
        else:
            _check_rolls(r, a, roll_table, sym, daily)
    elif roll_table is not None:
        _check_rolls(r, a, roll_table, sym, daily)
    return r, a


GAP_DAYS = 5  # a longer stretch with no bars at all (a long holiday weekend is 4 days)


def _check_gaps(r: Report, a: dict, daily: bool, venue: str | None = None, symbol: str | None = None) -> None:
    """A dataset with a stretch of more than GAP_DAYS without bars is marked partial, never plain 'checked'; so is one in which the exchange's
    calendar, where there is one, has a trading day without a bar. A stretch in which the exchange was closed (Christmas, Easter) is no hole."""
    have = np.unique(a["session_date"].astype("datetime64[D]") if daily else cal.trading_day_of(venue, np.asarray(a["ts"], dtype=np.int64)))
    gaps = [(x, y) for x, y in zip(have, have[1:]) if (y - x).astype(int) > GAP_DAYS and len(cal.days_missing(venue, x, y))]
    due = cal.trading_days(venue, have[0], have[-1])
    miss = np.setdiff1d(due, have) if due is not None else have[:0]
    if daily and (said := cal.rows_while_shut(venue, have, symbol)):
        r.warnings.append(said)
    r.derived["coverage"] = "partial" if gaps or len(miss) else "complete"
    marked = ". The file may be partial: this dataset is marked partial, not complete."
    if gaps:
        gaps.sort(key=lambda g: g[0] - g[1])
        shown = "; ".join(f"{x} to {y} ({(y - x).astype(int)} days)" for x, y in gaps[:5])
        r.warnings.append(f"{len(gaps)} gap(s) of more than {GAP_DAYS} days with no bars: {shown}" + ("; more not shown" if len(gaps) > 5 else "") + marked)
    elif len(miss):
        r.warnings.append(f"{len(miss)} trading day(s) of the {venue} calendar have no bar: {', '.join(map(str, miss[:5]))}"
                          + (" and more" if len(miss) > 5 else "") + marked)


ADJUSTED_WORDS = re.compile(r"(?<![a-z])(back|ratio|panama|difference)[- _]?adjust|(?<![a-z])adjusted[- _]continuous|"
                            r"(?<![a-z])continuous[- _](contract|series)|(?<![a-z])rolled[- _]adjusted", re.I)
CONTINUOUS_TICKER = re.compile(r"\.[a-z]\.\d+$|\d!$|^@", re.I)  # ES.c.0 (Databento), ES1! (TradingView), @ES (TradeStation)
STITCH_DAYS = 120


def _check_adjustment(r: Report, a: dict, sc: dict, sym: str, daily: bool) -> None:
    """The contract takes unadjusted prices only. A back-adjusted or continuous futures series can't be told from
    its prices alone, so the file's own words and a futures file too long to be one contract are not let through as
    "unadjusted"."""
    said = " ".join(str(sc.get(k, "")) for k in ("source", "symbol", "notes", "note", "description"))
    if ADJUSTED_WORDS.search(said) or CONTINUOUS_TICKER.search(str(sc.get("symbol", ""))):
        r.refusals.append("This looks like a back-adjusted or continuous series (from its source or symbol). The contract "
                          "takes unadjusted data only (DATA-CONTRACT.md): give the unadjusted bars with continuous = true "
                          "and the roll table, and qwk builds the adjusted series itself (`qwk data roll`). "
                          "Nothing was added.")
        return
    if not specs.future(sym) or str(sym).upper().startswith("SIM") or sc.get("continuous") or str(sym).upper() != specs.root_of(sym):
        return  # a stock, a simulation, a declared continuous series (the roll check runs) or one named contract
    key = a["session_date"].astype("datetime64[D]").astype(np.int64) * 86400 if daily else a["ts"] // NS
    if (int(key[-1]) - int(key[0])) / 86400 > STITCH_DAYS:
        r.refusals.append(f"{sym} runs for more than {STITCH_DAYS} days, which no single contract does, so it is a stitched "
                          "series, and a stitched series can be back-adjusted without saying so. Declare continuous = true "
                          "and give the roll table of the unadjusted series (DATA-CONTRACT.md), or give one contract "
                          "(for example ESZ4). Nothing was added.")


def _daily_available_at(dates: np.ndarray, close_minute_et: int) -> np.ndarray:
    out = []
    for dd in dates.astype("datetime64[D]").astype(object):
        if close_minute_et >= 24 * 60:  # venue close unknown: the end of the date, the latest it could be
            t = dt.datetime.combine(dd + dt.timedelta(days=1), dt.time(0, 0), cal.ET)
        else:
            t = dt.datetime.combine(dd, dt.time(close_minute_et // 60, close_minute_et % 60), cal.ET)
        out.append(int(t.timestamp()) * NS)
    return np.array(out, dtype=np.int64)


def _clock_switch(ts: np.ndarray, declared: str) -> tuple[str, str, str] | None:
    """Two exports on different clocks joined in one file. Each session's first bar, read on the declared clock,
    sits at one time of day, then at another from some date on (17:00, then 18:00). Returns (from, to, date) or None."""
    if len(ts) < 50:
        return None
    starts = np.concatenate([[0], np.where(np.diff(ts) > 30 * 60 * NS)[0] + 1])
    if len(starts) < 20:
        return None
    m, _, days = cal._local(ts[starts], cal.zone(declared))
    vals, counts = np.unique(m, return_counts=True)
    top = vals[np.argsort(-counts)[:2]]
    if len(top) < 2 or counts[np.argsort(-counts)[:2]].sum() < 0.9 * len(m) or counts[np.argsort(-counts)[1]] < 0.1 * len(m):
        return None
    lab = np.array([0 if x == top[0] else (1 if x == top[1] else -1) for x in m])
    seq = lab[lab >= 0]
    if (np.diff(seq) != 0).sum() != 1:
        return None
    first, second = int(seq[0]), int(seq[-1])
    i = int(np.flatnonzero(lab == second)[0])
    fmt = lambda v: f"{int(v) // 60:02d}:{int(v) % 60:02d}"  # noqa: E731
    return fmt(top[first]), fmt(top[second]), str(np.datetime64(int(days[i]), "D"))


def _check_time(r: Report, ts: np.ndarray, sc: dict, venue: str, bar_s: int) -> None:
    declared = str(sc["original_tz"])
    session = str(sc.get("session", "rth"))
    if venue in cal.UNVERIFIABLE:
        r.declared.append(f"time zone {declared}: declared, not verified ({venue} trades around the clock)")
        r.declared.append("session calendar: declared, not verified")
    elif venue not in cal.VERIFIABLE:
        r.declared.append(f"time zone {declared} and venue {venue}: declared, not verified (no session rules)")
        _warn_zone(r, ts, sc, declared)
    else:
        try:
            cal.zone(declared)
        except Exception:
            r.refusals.append(f"original_tz {declared!r} isn't a time zone qwk knows.")
            return
        fit = {c: float(cal.in_session(venue, cal.reinterpret(ts, declared, c), session).mean())
               for c in dict.fromkeys([declared] + cal.CANDIDATES)}
        weeks = cal.weekly_fit(venue, ts, session)
        bad_weeks = [w for w, f in weeks.items() if f < TZ_WEEK]
        best = max(fit, key=fit.get)
        shifted = float(cal.in_session(venue, ts - bar_s * NS, session).mean()) if bar_s < 3600 else 0.0
        sw = _clock_switch(ts, declared) if fit[declared] < TZ_OVERALL else None
        if sw:
            r.refusals.append(f"The session open shifts from {sw[0]} to {sw[1]} on {sw[2]}, as if two exports on different "
                              "clocks were joined. No single time zone fits the whole file. Nothing was added. "
                              f"Split it at {sw[2]}, or convert each part with its own zone.")
        elif fit[declared] < TZ_OVERALL and shifted >= TZ_OVERALL:
            r.refusals.append(f"The bars sit one bar late against {venue} hours ({shifted:.1%} fit when moved back "
                              f"one bar): they are close-stamped, but the contract is bar-open. Shift them in the "
                              f"converter (declared stamp = \"{sc['stamp']}\").")
        elif fit[declared] >= TZ_OVERALL and not bad_weeks:
            r.checked.append(f"time zone {declared}: checked against {len(fit) - 1} other zones and the DST gap weeks")
            r.checked.append(f"session calendar {venue}: checked")
        elif best != declared and fit[best] >= TZ_OVERALL:
            r.refusals.append(f"Declared time zone {declared}, but the bars fit {best} "
                              f"({fit[declared]:.1%} of bars inside {venue} hours as declared, {fit[best]:.1%} as {best}).")
        elif bad_weeks and fit[declared] >= 0.9:
            labels = ", ".join(cal.week_label(w) for w in sorted(bad_weeks)[:4])
            r.refusals.append(f"Declared time zone {declared}, but in the week(s) of {labels} bars fall outside "
                              f"{venue} hours: the DST gap-week test says the file used a fixed offset or "
                              f"another region's DST dates.")
        else:
            r.refusals.append(f"The bars don't fit {venue} hours in {declared} or any candidate zone "
                              f"(best {best}, {fit[best]:.1%}).")
    # bar size: the commonest gap inside a session
    gaps = np.diff(ts) // NS
    inside = gaps[(gaps > 0) & (gaps < 3600 * 2)]
    if len(inside):
        vals, counts = np.unique(inside, return_counts=True)
        mode = int(vals[np.argmax(counts)])
        if mode != bar_s:
            r.refusals.append(f"Declared bar {sc['bar']}, but the commonest gap between bars is {mode} seconds.")
        else:
            r.checked.append(f"bar size {sc['bar']}: checked")
    # stamp: each session's first bar should sit at the session open (bar-open convention)
    if venue in cal.SESSION_OPEN_ET and bar_s < 3600 and not r.refusals:
        starts = np.concatenate([[0], np.where(np.diff(ts) > 30 * 60 * NS)[0] + 1])
        m, _, _ = cal._local(ts[starts], cal.ET)
        op = cal.SESSION_OPEN_ET[venue]
        at_open = int((m == op).sum())
        one_late = int((m == op + bar_s // 60).sum())
        if one_late > at_open and one_late >= 0.5 * len(starts):
            r.refusals.append(f"Each session's first bar sits one bar after the open ({one_late} of {len(starts)} "
                              f"sessions): the bars are close-stamped, but the contract is bar-open. "
                              f"Shift them in the converter (declared stamp = \"{sc['stamp']}\").")
        elif at_open >= 0.5 * len(starts):
            r.checked.append("bar-open stamps: checked against the session open")
        else:
            r.declared.append(f"stamp convention {sc['stamp']}: declared, not verified (sessions start irregularly)")


def _warn_zone(r: Report, ts: np.ndarray, sc: dict, declared: str) -> None:
    """Where qwk has no session rules for the declared venue, the zone can't be proved, but it can be contradicted:
    a known futures contract should sit inside its own venue's hours, and no venue trades on a local Saturday.
    A warning, never a refusal."""
    sym = str(sc["symbol"])
    try:
        dz = cal.zone(declared)
    except Exception:
        return
    fut = specs.future(sym)
    ref = fut[2] if fut and fut[2] in cal.VERIFIABLE else None
    if ref:
        session = str(sc.get("session", "rth"))
        fit = {c: float(cal.in_session(ref, cal.reinterpret(ts, declared, c), session).mean())
               for c in dict.fromkeys([declared] + cal.CANDIDATES)}
        if fit[declared] < TZ_OVERALL:
            best = max(fit, key=fit.get)
            if fit[best] >= TZ_OVERALL:
                r.warnings.append(f"Declared time zone {declared}, but only {fit[declared]:.1%} of the bars sit inside "
                                  f"{specs.root_of(sym)}'s {ref} hours as declared; {fit[best]:.1%} do as {best}. "
                                  "The zone may be wrong; ask where the file's clock comes from.")
            else:
                r.warnings.append(f"Declared time zone {declared}, but only {fit[declared]:.1%} of the bars sit inside "
                                  f"{specs.root_of(sym)}'s {ref} hours, and no usual zone fits them better.")
        return
    _, wd, _ = cal._local(ts, dz)
    sat = float((wd == 5).mean())
    if sat > 0.02:
        r.warnings.append(f"Declared time zone {declared}, but {sat:.1%} of the bars fall on a Saturday there: "
                          "the zone may be wrong.")


def _check_units(r: Report, a: dict, sc: dict, sym: str) -> None:
    c = a["close"]
    med = float(np.median(c))
    fut = specs.future(sym)
    if fut:
        tick, _mult, _venue, (low, high), _ = fut
        if not (low <= med <= high):
            hint = ""
            for name, f in (("cents", 100), ("1e-9 fixed point", 1e9), ("x10,000 deci-cents", 1e4)):
                if low <= med / f <= high:
                    hint = f": it looks like {name}, not quote units"
            r.refusals.append(f"Prices for {specs.root_of(sym)} sit around {med:g}, outside its plausible band "
                              f"{low:g} to {high:g}{hint} (declared price_units = \"{sc['price_units']}\" before conversion).")
            return
        px = np.concatenate([a["open"], a["high"], a["low"], c])
        off = np.abs(px / tick - np.round(px / tick))
        share = float((off < 1e-6).mean())
        if share < 0.99:
            r.refusals.append(f"Only {share:.1%} of prices sit on {specs.root_of(sym)}'s tick grid ({tick:g}).")
        else:
            r.checked.append(f"price units: on the {tick:g} tick grid and inside the plausible band")
    else:
        px = np.concatenate([a["open"], a["high"], a["low"], c])
        if med > 1000 and np.all(px == np.round(px)):
            r.declared.append(f"price units: every price is a whole number around {med:g}, taken as they are. If the file writes "
                              "cents, add it again with --answer price_units=cents")
        else:
            r.declared.append("price units: declared, not verified (no contract-spec row for this symbol)")


VOLUME_STEP = 50.0  # a step of >= 50x or <= 1/50 between adjacent 20-day medians
VOLUME_WINDOW = 20


def _round2(x: float) -> str:
    return f"{float(f'{x:.2g}'):g}"


def _check_volume(r: Report, a: dict, daily: bool) -> None:
    """A warning, never a refusal. A day is the bar itself (daily) or the sum of its bars' volume, the day being
    the UTC date of the bar's time plus 2 hours (a Globex session opening the evening before is one day).
    Fewer than 2 x 20 days: no check. The contract table has no volume reference, so there is no table arm."""
    v = a["volume"]
    if not daily:
        day = (a["ts"] // NS + 7200) // 86400
        _, inv = np.unique(day, return_inverse=True)
        v = np.bincount(inv, weights=np.nan_to_num(v, nan=0.0))
    w = VOLUME_WINDOW
    if len(v) < 2 * w:
        return
    with np.errstate(all="ignore"):
        med = np.median(np.lib.stride_tricks.sliding_window_view(v, w), axis=1)  # med[j] = median of days j..j+19
        before, after = med[: len(med) - w], med[w:]
        ok = (before > 0) & (after > 0)
        ratio = np.where(ok, after / np.where(before > 0, before, 1.0), 1.0)
    hit = (ratio >= VOLUME_STEP) | (ratio <= 1.0 / VOLUME_STEP)
    if hit.any():
        worst = int(np.argmax(np.where(hit, np.abs(np.log(ratio)), 0.0)))
        r.warnings.append(f"volume looks scaled by ~{_round2(float(ratio[worst]))}\u00d7: check the unit")


def _check_multiplier(r: Report, sym: str, trades: dict | None, override: float | None) -> None:
    mult = specs.multiplier(sym)
    if override is not None:
        r.derived["multiplier"] = float(override)
        r.derived["multiplier_source"] = "override (typed by you)"
    else:
        r.derived["multiplier"] = mult
        r.derived["multiplier_source"] = "qwk's contract-spec table" if specs.future(sym) else "1 (not a listed future)"
    if trades is not None and "pnl" in trades:
        move = (trades["exit_price"] - trades["entry_price"]) * trades["side"] * trades["qty"]
        ok = np.abs(move) > 0
        if ok.any():
            implied = float(np.median(trades["pnl"][ok] / move[ok]))
            use = r.derived["multiplier"]
            if abs(implied - use) > 1e-6 * max(1.0, use):
                r.refusals.append(f"The trades imply a multiplier of {implied:g}, but {specs.root_of(sym)} has {use:g} "
                                  f"in qwk's table. Is this the micro or the full contract?")
            else:
                r.checked.append(f"multiplier {use:g}: matches the trades' P&L")


def _check_rolls(r: Report, a: dict, rt: dict, sym: str, daily: bool) -> None:
    """Unadjusted continuous data jumps by the roll gap at each roll; adjusted data doesn't."""
    key = a["session_date"].astype("datetime64[D]").astype(np.int64) * 86400 * NS if daily else a["ts"]
    c, o = a["close"], a["open"]
    jumps = o[1:] - c[:-1]
    scale = float(np.median(np.abs(np.diff(c)))) or (specs.tick_size(sym) or 0.01)
    big = np.abs(jumps) > 20 * scale
    tol_tick = 4 * (specs.tick_size(sym) or scale)
    explained = np.zeros(len(jumps), dtype=bool)
    matched = 0
    for when, gap in zip(rt["at_ns"], rt["gap"]):
        i = int(np.searchsorted(key, when))  # first bar at or after the roll
        if i <= 0 or i >= len(c):
            r.refusals.append(f"The roll on {_d(when)} is outside the bars, which run from {_d(key[0])} to {_d(key[-1])} "
                              "(the file may be partial: check you gave every file for the period; or the roll table may list other dates).")
            continue
        j = jumps[i - 1]
        explained[i - 1] = True
        if abs(j - gap) <= max(tol_tick, 0.25 * abs(gap)):
            matched += 1
        elif abs(gap) > 20 * scale and abs(j) < 0.25 * abs(gap):
            r.refusals.append(f"The roll table lists a gap of {gap:g} on {_d(when)}, but the data shows {j:g}: "
                              "the series looks adjusted. The contract takes unadjusted data only.")
        else:
            r.refusals.append(f"The roll table lists a gap of {gap:g} on {_d(when)}, but the data shows {j:g}.")
    stray = np.where(big & ~explained)[0]
    for i in stray[:3]:
        days = (int(key[i + 1]) - int(key[i])) / (86400 * NS)
        if days > GAP_DAYS:  # the jump is the hole in the file, not a roll the table forgot
            r.refusals.append(f"A jump of {jumps[i]:g} on {_d(key[i + 1])} follows a gap in the data of {days:.0f} days "
                              f"with no bars (from {_d(key[i])}). The file may be partial: if a stretch is missing, add it.")
        else:
            r.refusals.append(f"A jump of {jumps[i]:g} on {_d(key[i + 1])} isn't in the roll table "
                              "(a missing roll, or a bad tick).")
    if not r.refusals:
        r.checked.append(f"roll gaps: {matched} roll(s) match the roll table; no unexplained jump")


def _d(ns: int) -> str:
    return dt.datetime.fromtimestamp(int(ns) // NS, dt.timezone.utc).strftime("%Y-%m-%d")


def verify_lagged(t_cols: dict, sc: dict) -> Report:
    """events / fundamentals / macro / COT: as_of plus a mandatory available_at, no look-ahead."""
    r = Report()
    if "as_of" not in t_cols or "available_at" not in t_cols:
        r.refusals.append("Rows need both `as_of` and `available_at` (DATA-CONTRACT.md).")
        return r
    as_of, avail = t_cols["as_of"], t_cols["available_at"]
    if (avail < as_of).any():
        r.refusals.append(f"{int((avail < as_of).sum())} row(s) are available before their as_of date.")
    same = int((avail == as_of).sum())
    if sc["kind"] in LAGGED and same and not sc.get("available_at_source"):
        r.refusals.append(f"{same} {sc['kind']} row(s) have available_at = as_of. These are released with a lag: "
                          "use the filing or release date, or cite the source field in available_at_source.")
    if not r.refusals:
        r.checked.append("available_at: never before as_of" +
                         ("; lag cited from " + sc["available_at_source"] if sc.get("available_at_source") else ""))
    return r


# ---------------------------------------------------------------- the quality report

QUALITY_CHECKS = ("duplicate_timestamps", "time_goes_backwards", "gaps", "missing_days", "missing_or_nan", "zero_or_negative",
                  "high_under_low", "close_outside_bar", "jumps", "outside_session")
CHECKS_FILE = "data-checks.toml"


def quality_allowances(lab_quant) -> tuple[dict, str | None]:
    """`.quant/data-checks.toml`: `[allow]` holds, per check, the most findings that still count as clean (default 0).
    Returns (allowances, the file's path or None). Raises Refused (exit 2) for a file qwk can't read."""
    import tomllib
    from pathlib import Path

    from ..util import Refused
    p = Path(lab_quant) / CHECKS_FILE
    if not p.exists():
        return {}, None
    try:
        doc = tomllib.loads(p.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"Not checked: {p} isn't readable TOML ({e}). Nothing was written.")
    allow = doc.get("allow", {})
    bad = [k for k in allow if k not in QUALITY_CHECKS] if isinstance(allow, dict) else ["[allow]"]
    if bad or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in allow.values()):
        raise Refused(f"Not checked: {p} [allow] takes whole numbers of 0 or more for {', '.join(QUALITY_CHECKS)}"
                      + (f" (not {', '.join(bad)})" if bad else "") + ". Nothing was written.")
    return dict(allow), str(p)


def quality(bars_file, manifest: dict, allow: dict, venue: str | None = None) -> dict:
    """The quality report of one catalogued version: the data-audit checks, read against the lab's allowances. `venue`: the exchange, where
    the dataset doesn't name one qwk knows. Exit 0 clean, 1 problems, 2 a check didn't run (never a pass)."""
    from .. import dataaudit
    audit = dataaudit.audit(bars_file, venue or manifest.get("venue"), known=bool(venue))
    found = audit["findings"]
    problems = {k: c for k, c in found.items() if c > allow.get(k, 0)}
    allowed = {k: c for k, c in found.items() if k not in problems}
    not_checked = [{"check": k, "why": audit[k]["why"]} for k in ("gaps", "jumps") if not audit[k].get("checked")]
    sc = audit["session_coverage"]
    if audit["kind"] == "daily" and not audit["trading_days"]["checked"]:
        not_checked.append({"check": "missing_days", "why": audit["trading_days"]["why"]})
    if audit["kind"] == "intraday" and not sc.get("checked"):
        not_checked.append({"check": "outside_session",
                            "why": f"no session rules for venue {manifest.get('venue') or 'unknown'}"})
    code = 1 if problems else 2 if not_checked else 0
    parts = [f"{one_line(manifest['symbol'])} {manifest['bar']}: " + (
        f"{len(problems)} problem(s) (" + ", ".join(f"{k} {c}" for k, c in problems.items()) + ")" if problems
        else "clean" if not not_checked else "nothing found in what was checked")]
    if allowed:
        parts.append(f"{len(allowed)} within your allowance (" + ", ".join(f"{k} {c}" for k, c in allowed.items()) + ")")
    if not_checked:
        parts.append("not checked: " + ", ".join(x["check"] for x in not_checked))
    parts.append(f"exit {code}")
    return {"ds_id": manifest["ds_id"], "version": manifest["version"], "symbol": manifest["symbol"],
            "bar": manifest["bar"], "allow": allow, "problems": problems, "within_allowance": allowed,
            "not_checked": not_checked, "exit": code, "line": " · ".join(parts), "audit": audit,
            "note": dataaudit.NOT_CHECKED_NOTE}
