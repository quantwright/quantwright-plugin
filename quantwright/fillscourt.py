# SPDX-License-Identifier: MIT
"""The weeks since a freeze, for the registered court: the client half.

The registered court takes the user's own weekly numbers (courtintake.py). They are made here from a broker statement
(`ruleVsYou`, for a rule qwk can replay) or from a trade list on the new bars (`listWeeks`, for any frozen rule): sums, counts
and the file's hash leave, never a trade row or a price. The detail stays on this machine.

net_sum and baseline_sum are what the freeze measured, week by week: each trade in the freeze's own unit, and that minus its
matched random entries (courtfreeze.weekly_sums). The court asks whether the rule beats luck and random entries, so a trade is
never compared with the rule's own trade there; that comparison is `qwk rule-vs-you` and the four counts.

Both return:
  {"weeks": [{"iso_week", "net_sum", "k", "baseline_sum", "missed", "extra", "early", "late_fills", "long_holds"}, ...]}
(any other key in a week is detail and is dropped here). A week the diff doesn't report, one without bars too, is MISSING: it is
listed as missing, nothing is sent for it, and it is never turned into a zero row. Our server counts it missing from the calendar.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

import numpy as np

from . import court, courtintake
from .util import Refused, sha256_hex

AS_GIVEN = "The trades are taken as your list gives them: whether the frozen code made them isn't checked."
NO_BARS = "Give the bars of the rule's market with --bars (daily bars for a statement). Nothing was sent."
NO_PRICE = ("{w}: your statement doesn't show the entry price, exit price or direction of {n} closed that week, so the week's result "
            "can't be worked out (counted as missing)")
COUNT_KEYS = ("missed", "extra", "early", "late_fills")
WEEK_KEYS = ("iso_week", "net_sum", "k", "baseline_sum") + COUNT_KEYS + ("long_holds",)  # the nine sent


def _iso_week(day: str) -> str:
    y, w, _ = _dt.date.fromisoformat(day[:10]).isocalendar()
    return f"{y:04d}-W{w:02d}"


NO_WHOLE_WEEK = "No whole week has passed since the freeze in these bars. Nothing was sent."
TOLERANCE_BARS = 1  # a fill within one bar of the rule's is on time
COSTS_NONE = "none_in_statement"
COSTS_NOTE = "costs not in your statement"


def one_r(params: dict, entry: float) -> float:
    """1R as the freeze defined it: the entry-to-stop distance if the frozen rule has a stop, else r_pct percent of
    the entry price. It never changes after the freeze."""
    if params.get("stop"):
        return float(params["stop"])
    return entry * params["r_pct"] / 100.0


def _costs_in_r(t: dict, unit: float) -> float:
    """The commission, swap and taxes on a fill, in R. Money per price unit is read from the trade's own profit and
    price move; on a flat trade (no move to read it from) it is the lots. A trade closed in parts can come out flat
    up to the last digits of a sum: that is flat too."""
    cost = sum(float(t.get(k) or 0.0) for k in ("commission", "swap", "taxes"))
    if not cost:
        return 0.0
    move = t["closePrice"] - t["openPrice"]
    profit = float(t.get("profit") or 0.0)
    flat = abs(move) <= 1e-12 * abs(t["openPrice"]) or abs(profit) <= 1e-9
    per_unit = float(t.get("lots") or 1.0) if flat else abs(profit / move)
    return cost / (per_unit * unit)


def _day_ns(day: str) -> int:
    return int(np.datetime64(day[:10], "ns").astype(np.int64))


def _starts(rec: dict) -> int:
    """When the forward weeks of a freeze on our server start: the first Monday after its day. A trade opened before that isn't one of
    them, whatever it made later."""
    if not rec.get("server_freeze_id"):
        return -(1 << 63)
    d = _dt.date.fromisoformat(rec["frozen_at"][:10])
    return _day_ns((d + _dt.timedelta(days=7 - d.weekday())).isoformat())


def _as_freeze(u: dict, params: dict) -> dict:
    """A statement's trade as the freeze reads one (courtfreeze._freeze_trades): fractions of the entry price, after its costs."""
    entry, side = u["openPrice"], 1 if u["side"] == "buy" else -1
    unit = one_r(params, entry)
    cost = -_costs_in_r(u, unit) * unit / entry
    return {"entry": _day_ns(u["openTime"]), "exit": _day_ns(u["closeTime"]), "side": side,
            "ret": side * (u["closePrice"] / entry - 1) - cost, "risk": unit / entry, "cost": cost}


def _bars_apart(a: str, b: str) -> int:
    """Signed business days from a to b (positive when b is later)."""
    import numpy as np
    return int(np.busday_count(a[:10], b[:10]))


def ruleVsYou(frozen_rule: dict, statement: dict) -> dict:  # noqa: N802
    """The weekly rule-vs-you numbers per ISO week, from `rulevsyou`.

    `frozen_rule` is the freeze record (`freeze_id`, `rule`, `data_mode`, as `qwk rule-freeze` logged it) plus `bars`:
    the daily bars of the rule's market, a file path or the loaded dict (optional `instrument`, `tolerance_days`). With
    no `rule` in it the freeze is looked up by `freeze_id` in the lab (`lab`). `statement` is `qwk statement`'s read.

    A week is an ISO week; your trade belongs to the week it CLOSED in, a missed signal to the week of its signal date.
      net_sum      your trades closed that week, longs and shorts, summed in the freeze's unit, AFTER the commission, swap and
                   taxes on the fills (in R, 1R is the freeze's own: `one_r`);
      k            the number of those trades;
      baseline_sum the same trades, each minus its matched random entries on these bars;
      missed       signals dated in the week that none of your trades matched;
      extra        trades closed in the week that match no signal;
      early        fills (entry or exit) of trades closed in the week that came more than one bar before the rule's;
      late_fills   the same, more than one bar after the rule's (entries and exits);
      long_holds   your trades closed in the week and held longer than the freeze's block b (`block_weeks`, 1 on
                   older freezes): more than 7 b calendar days. A count only; the server keeps b from the freeze.
    Weeks: every ISO week that has bars, from the first week of your trades to the last. A quiet week (no signal, no
    fill) is a valid zero row (k = 0, sums 0). A week with no bars (a closed market, or a gap in the file) can't be told
    from a hidden one: it is left out of `weeks` and listed in `no_bars`. A week in which a trade of yours has no entry price, exit price or direction can't be summed: it is left out of
    `weeks` and listed in `no_price` ({ISO week: number of such trades}). `costs` is "none_in_statement" when no trade
    carries a cost. Only the nine week fields go to the court; mode 2 keeps aggregates only (no date inside a week, no price). The top-level `long_holds`
    ({ISO week: count}, weeks with any) is the same count by week, for the summary."""
    from . import card, courtfreeze, freeze, rulevsyou
    fr = dict(frozen_rule or {})
    rec = fr if "rule" in fr else freeze.find(fr.get("freeze_id"), fr.get("lab"))
    bars = fr.get("bars")
    if isinstance(bars, (str, Path)):
        bars = card.read_bars(Path(bars))
    if not isinstance(bars, dict) or "session_date" not in bars:
        raise Refused(NO_BARS)
    trades = statement["statement"]["trades"] if "statement" in statement else statement["trades"]
    if fr.get("instrument"):
        trades = [t for t in trades if str(fr["instrument"]).upper() in str(t.get("instrument", "")).upper()]
    tol = fr.get("tolerance_days", rulevsyou.TOLERANCE_DAYS)
    users, window, pairs, missed, extra, _ = rulevsyou.match(rec, bars, trades, tol)
    params = rec["rule"]["params"]
    barweeks = {_iso_week(str(d)) for d in bars["session_date"]}
    costs = COSTS_NONE if not any(float(t.get(k) or 0.0) for t in users for k in ("commission", "swap", "taxes")) else "in_statement"
    acc: dict[str, dict] = {}
    b = int(rec.get("block_weeks") or 1)
    long_holds: dict[str, int] = {}

    def held_long(u: dict) -> None:
        days = (_dt.date.fromisoformat(u["closeTime"][:10]) - _dt.date.fromisoformat(u["openTime"][:10])).days
        if days > 7 * b:
            w = _iso_week(u["closeTime"])
            long_holds[w] = long_holds.get(w, 0) + 1
            wk(w)["long_holds"] += 1

    def wk(w: str) -> dict:
        return acc.setdefault(w, {"iso_week": w, "net_sum": 0.0, "k": 0, "baseline_sum": 0.0, "missed": 0, "extra": 0,
                                  "early": 0, "late_fills": 0, "long_holds": 0})
    no_price: dict[str, int] = {}

    def unpriced(u: dict) -> bool:
        if u["openPrice"] is not None and u["closePrice"] is not None:
            return False
        w = _iso_week(u["closeTime"])
        no_price[w] = no_price.get(w, 0) + 1
        return True
    for u in trades:
        if u["side"] is None and u["closeTime"][:10] <= str(max(bars["session_date"])):
            unpriced(u)
    counted = []
    for s, u in [*pairs, *((None, u) for u in extra)]:
        if unpriced(u) or _day_ns(u["openTime"]) < _starts(rec):
            continue
        a = wk(_iso_week(u["closeTime"]))
        counted.append(_as_freeze(u, params))
        held_long(u)
        if s is None:
            a["extra"] += 1
            continue
        for d in (_bars_apart(s["signal"], u["openTime"]), _bars_apart(s["exit_date"], u["closeTime"])):
            a["early"] += d < -TOLERANCE_BARS
            a["late_fills"] += d > TOLERANCE_BARS
    for w, sums in courtfreeze.weekly_sums(rec, counted, bars).items():
        wk(w).update(sums)
    for s in missed:
        wk(_iso_week(s["signal"]))["missed"] += 1
    out, no_bars = [], []
    if window:
        d, last = _dt.date.fromisoformat(window[0]), _dt.date.fromisoformat(window[1])
        d -= _dt.timedelta(days=d.weekday())
        while d <= last:
            w = _iso_week(d.isoformat())
            if w not in barweeks:
                no_bars.append(w)
            elif w not in no_price:
                out.append(acc.get(w) or wk(w))
            d += _dt.timedelta(days=7)
    for w in acc:  # a missed signal can sit before the first trade's week
        if w in barweeks and w not in no_price and not any(o["iso_week"] == w for o in out):
            out.append(acc[w])
    out.sort(key=lambda o: o["iso_week"])
    return {"weeks": [{k: (v if k == "iso_week" else float(v) if k in ("net_sum", "baseline_sum") else int(v))
                       for k, v in o.items()} for o in out], "no_bars": no_bars, "no_price": no_price, "costs": costs,
            "block_weeks": b, "long_holds": long_holds}


def listWeeks(rec: dict, trades_path: Path, bars: dict, today: str) -> dict:  # noqa: N802
    """The weeks since the freeze from a trade list of the frozen rule on the new bars: any rule, your own code included. A list has no
    missed, extra, early or late trades to count. Every whole week since the freeze that the bars cover gets a row, a quiet one too."""
    from . import card, courtfreeze
    b = int(rec.get("block_weeks") or 1)
    listed = card.read_trades(Path(trades_path))
    every = courtfreeze.trades_of(listed, bars) if len(listed["entry_ts"]) else []
    start = _starts(rec)
    trades = [t for t in every if t["entry"] >= start]
    sums = courtfreeze.weekly_sums(rec, trades, bars)
    days = sorted({courtfreeze._iso_day(int(v)) for v in card._bar_ts(bars)})
    last = _dt.date.fromisoformat(days[-1])
    ends = min(last if last.weekday() >= 4 else last - _dt.timedelta(days=last.weekday() + 1),
               _dt.date.fromisoformat(today) - _dt.timedelta(days=_dt.date.fromisoformat(today).weekday() + 1))
    barweeks = {_iso_week(d) for d in days}
    long_holds: dict[str, int] = {}
    for t in trades:
        if t["exit"] - t["entry"] > 7 * b * courtfreeze.DAY_NS:
            w = _iso_week(courtfreeze._iso_day(t["exit"]))
            long_holds[w] = long_holds.get(w, 0) + 1
    first = max(courtfreeze._iso_day(start), days[0]) if rec.get("server_freeze_id") else days[0]
    between = _weeks_between(_iso_week(first), _iso_week(ends.isoformat())) if first <= ends.isoformat() else []
    if not between:
        raise Refused(NO_WHOLE_WEEK)
    return {"weeks": [{"iso_week": w, "net_sum": 0.0, "k": 0, "baseline_sum": 0.0, "missed": 0, "extra": 0, "early": 0, "late_fills": 0,
                       **sums.get(w, {}), "long_holds": long_holds.get(w, 0)} for w in between if w in barweeks],
            "no_bars": [w for w in between if w not in barweeks], "no_price": {}, "costs": "in_list", "block_weeks": b,
            "long_holds": long_holds, "left_out": len(every) - len(trades)}


def _weeks_between(first: str, last: str) -> list[str]:
    a, b = courtintake.week_monday(first), courtintake.week_monday(last)
    out, d = [], a
    while d <= b:
        y, w, _ = d.date().isocalendar()
        out.append(f"{y:04d}-W{w:02d}")
        d += courtintake._dt.timedelta(days=7)
    return out


def weekly_bodies(freeze_id: str, frozen_rule: dict, statement_read: dict, statement_bytes: bytes,
                  first_week: str | None = None, last_week: str | None = None, diff=None) -> dict:
    """{"bodies": [the eleven-field weekly bodies], "missing": [ISO weeks with no numbers]}, over first..last (or over
    the weeks the diff reports, gaps included)."""
    res = (diff or ruleVsYou)(frozen_rule, statement_read)
    no_price = (res or {}).get("no_price") or {}
    rows = {}
    for w in (res or {}).get("weeks") or []:
        if not isinstance(w, dict) or any(k not in w for k in WEEK_KEYS):
            raise Refused("The rule-vs-you diff gave a week without all its numbers. Nothing was sent.")
        rows[w["iso_week"]] = w
    if not rows and not no_price and not (first_week and last_week):
        raise Refused("The rule-vs-you diff found no weeks. Nothing was sent.")
    lo = first_week or min([*rows, *no_price])
    hi = last_week or max([*rows, *no_price])
    sha = sha256_hex(statement_bytes)
    bodies, missing = [], []
    for wk in _weeks_between(lo, hi):
        w = rows.get(wk)
        if w is None:
            missing.append(wk)  # never skipped, never a zero row
            continue
        bodies.append(courtintake.make_body(freeze_id, wk, w["net_sum"], w["k"], w["baseline_sum"], sha,
                                            w["missed"], w["extra"], w["early"], w["late_fills"], w["long_holds"]))
    sent = {b["iso_week"] for b in bodies}
    long_holds = {b["iso_week"]: b["long_holds"] for b in bodies if b["long_holds"]}
    return {"bodies": bodies, "missing": missing, "no_price": no_price, "no_bars": [w for w in missing if w in ((res or {}).get("no_bars") or [])], "costs": (res or {}).get("costs"),
            "block_weeks": int((res or {}).get("block_weeks") or 1), "long_holds": long_holds,
            "left_out": (res or {}).get("left_out", 0)}


def summary(res: dict) -> str:
    lines = []
    if res.get("left_out"):
        lines.append(f"{res['left_out']} trade{'s' if res['left_out'] != 1 else ''} opened before the forward weeks began: left out.")
    for b in res["bodies"]:
        lines.append(f"{b['iso_week']}: net {b['net_sum']:g}, {b['k']} trades, {b['baseline_sum']:g} beyond random entries; missed {b['missed']}, extra {b['extra']}, "
                     f"early {b['early']}, late fills {b['late_fills']}")
    for wk in res["missing"]:
        n = (res.get("no_price") or {}).get(wk)
        lines.append(NO_PRICE.format(w=wk, n="1 trade" if n == 1 else f"{n} trades") if n else
                     f"{wk}: no bars in your file (counted as missing)" if wk in (res.get("no_bars") or []) else f"{wk}: no numbers (counted as missing)")
    if res.get("costs") == COSTS_NONE:
        lines.append(f"Net sums: {COSTS_NOTE}.")
    b = res.get("block_weeks", 1)
    n_long, n = sum((res.get("long_holds") or {}).values()), sum(x["k"] for x in res["bodies"])
    if court.long_holds_capped(n_long, n):
        lines.append(court.long_hold_text(n_long, n, b))
    if b > 1:
        lines.append(court.BLOCK_TEXT.format(b=b))
    return "\n".join(lines)
