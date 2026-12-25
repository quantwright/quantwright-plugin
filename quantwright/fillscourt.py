# SPDX-License-Identifier: MIT
"""Rule vs you in the fills court: the client half.

The registered court takes the user's own weekly numbers (courtintake.py). This fills the four count fields from the
local rule-vs-you diff, plus the long-hold count, and sends them beside the net sums with the statement's
hash: counts, sums and a hash, never a trade row or a price. The detail stays on this machine. The court's verdicts are not shown here.

The diff is `ruleVsYou(frozen_rule, statement) -> dict`, the named boundary below, built on `rulevsyou`.
It returns:
  {"weeks": [{"iso_week", "net_sum", "k", "baseline_sum", "missed", "extra", "early", "late_fills", "long_holds"}, ...]}
(any other key in a week is detail and is dropped here). A week the diff doesn't report is MISSING: it is listed as
missing, nothing is sent for it, and it is never turned into a zero row. Our server counts it missing from the calendar.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

from . import court, courtintake
from .util import Refused, sha256_hex

NO_BARS = ("The rule is replayed on daily bars: give the rule file a \"bars\" path (a session_date column). "
           "Nothing was compared.")
NO_PRICE = ("{w}: your statement doesn't show the entry price, exit price or direction of {n} closed that week, so the week's result "
            "can't be worked out (counted as missing)")
COUNT_KEYS = ("missed", "extra", "early", "late_fills")
WEEK_KEYS = ("iso_week", "net_sum", "k", "baseline_sum") + COUNT_KEYS + ("long_holds",)  # the nine sent


def _iso_week(day: str) -> str:
    y, w, _ = _dt.date.fromisoformat(day[:10]).isocalendar()
    return f"{y:04d}-W{w:02d}"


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


def _in_r(t: dict, unit: float) -> float:
    """What the trade made in R after its costs: a short earns when the price falls."""
    side = 1 if t["side"] == "buy" else -1
    return (t["closePrice"] - t["openPrice"]) * side / unit + _costs_in_r(t, unit)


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
    1R is the freeze's own (`one_r`): the rule's entry for its trades, your entry for an extra trade.
      net_sum      your R on the trades closed that week, longs and shorts, summed, AFTER the commission, swap and taxes on the fills;
      k            the number of those trades;
      baseline_sum your R minus the rule's R on the matched signals; an extra trade counts in full; a missed signal
                   counts as minus the rule's R;
      missed       signals dated in the week that none of your trades matched;
      extra        trades closed in the week that match no signal;
      early        fills (entry or exit) of trades closed in the week that came more than one bar before the rule's;
      late_fills   the same, more than one bar after the rule's (entries and exits);
      long_holds   your trades closed in the week and held longer than the freeze's block b (`block_weeks`, 1 on
                   older freezes): more than 7 b calendar days. A count only; the server keeps b from the freeze.
    Weeks: every ISO week that has bars, from the first week of your trades to the last. A quiet week (no signal, no
    fill) is a valid zero row (k = 0, sums 0). A week with no bars (a holiday, a closed market) is not a week and is
    listed in `no_bars`. A week in which a trade of yours has no entry price, exit price or direction can't be summed: it is left out of
    `weeks` and listed in `no_price` ({ISO week: number of such trades}). `costs` is "none_in_statement" when no trade
    carries a cost. Only the nine week fields go to the court; mode 2 keeps aggregates only (no date inside a week, no price). The top-level `long_holds`
    ({ISO week: count}, weeks with any) is the same count by week, for the summary."""
    from . import card, freeze, rulevsyou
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
    for s, u in pairs:
        if unpriced(u):
            continue
        unit = one_r(params, s["entry"])
        a = wk(_iso_week(u["closeTime"]))
        yours = _in_r(u, unit)
        a["net_sum"] += yours
        a["baseline_sum"] += yours - (s["exit"] - s["entry"]) / unit
        a["k"] += 1
        held_long(u)
        for d in (_bars_apart(s["signal"], u["openTime"]), _bars_apart(s["exit_date"], u["closeTime"])):
            a["early"] += d < -TOLERANCE_BARS
            a["late_fills"] += d > TOLERANCE_BARS
    for u in extra:
        if unpriced(u):
            continue
        unit = one_r(params, u["openPrice"])
        a = wk(_iso_week(u["closeTime"]))
        r = _in_r(u, unit)
        a["net_sum"] += r
        a["baseline_sum"] += r
        a["k"] += 1
        a["extra"] += 1
        held_long(u)
    for s in missed:
        a = wk(_iso_week(s["signal"]))
        a["missed"] += 1
        a["baseline_sum"] -= (s["exit"] - s["entry"]) / one_r(params, s["entry"])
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
    no_bars = set((res or {}).get("no_bars") or [])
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
        if w is None and wk in no_bars:
            continue  # a week with no bars (a holiday, a closed market) is not a week
        if w is None:
            missing.append(wk)  # never skipped, never a zero row
            continue
        bodies.append(courtintake.make_body(freeze_id, wk, w["net_sum"], w["k"], w["baseline_sum"], sha,
                                            w["missed"], w["extra"], w["early"], w["late_fills"], w["long_holds"]))
    sent = {b["iso_week"] for b in bodies}
    long_holds = {b["iso_week"]: b["long_holds"] for b in bodies if b["long_holds"]}
    return {"bodies": bodies, "missing": missing, "no_price": no_price, "costs": (res or {}).get("costs"),
            "block_weeks": int((res or {}).get("block_weeks") or 1), "long_holds": long_holds}


def summary(res: dict) -> str:
    lines = []
    for b in res["bodies"]:
        lines.append(f"{b['iso_week']}: net {b['net_sum']:g}, {b['k']} trades; missed {b['missed']}, extra {b['extra']}, "
                     f"early {b['early']}, late fills {b['late_fills']}")
    for wk in res["missing"]:
        n = (res.get("no_price") or {}).get(wk)
        lines.append(NO_PRICE.format(w=wk, n="1 trade" if n == 1 else f"{n} trades") if n else f"{wk}: no numbers (counted as missing)")
    if res.get("costs") == COSTS_NONE:
        lines.append(f"Net sums: {COSTS_NOTE}.")
    b = res.get("block_weeks", 1)
    n_long, n = sum((res.get("long_holds") or {}).values()), sum(x["k"] for x in res["bodies"])
    if court.long_holds_capped(n_long, n):
        lines.append(court.long_hold_text(n_long, n, b))
    if b > 1:
        lines.append(court.BLOCK_TEXT.format(b=b))
    return "\n".join(lines)
