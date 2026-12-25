# SPDX-License-Identifier: MIT
"""The weekly debrief's numbers: a Python port of /check's lib/check/debrief.ts and adherence.ts,
for `qwk statement --json`. The skill narrates over these; the numbers come from here.

One week (trades, net, adherence to the user's own typed rules), this week minus last week, and "Am I inside my
band?": the limits the user typed, else a band drawn from at least 30 of their own trades (5th to 95th percentile of a
week's drawdown over 1,000 seeded resamples, mulberry32 seed 20261109). Words are descriptive, never a verdict.
The leak finder isn't run here; `leaks` is null.
"""
from __future__ import annotations

import math

from . import js
from .check import net, steps_of

BAND_RESAMPLES = 1000
BAND_SEED = 20261109
BAND_MIN_TRADES = 30
EPS = 1e-6
BAND_LABEL = "a band you set or we drew from your own trades: not a verdict"
NO_BAND_TEXT = "No band yet: type your limits, or drop at least 30 trades to draw one."
APART_TEXT = "Trades closed at the same time are counted one by one here, so this can be larger than the drawdown above."
ONE_WEEK_TEXT = "Only one week found, so there's nothing to compare yet. This week's leaks and adherence are below."
RULE_NAMES = ("maxTradesPerDay", "noEntryBefore", "noEntryAfter", "maxLots")


def adherence(trades: list, rules: dict) -> list:
    out = []
    by_open = sorted(range(len(trades)), key=lambda i: (trades[i]["openTime"], trades[i]["closeTime"], i))

    def days_of(hits):
        return sorted({trades[i]["openTime"][:10] for i in hits})
    if rules.get("maxTradesPerDay") is not None:
        per_day: dict = {}
        for i in by_open:
            d = trades[i]["openTime"][:10]
            per_day[d] = per_day.get(d, 0) + 1
        days = sorted(d for d, n in per_day.items() if n > rules["maxTradesPerDay"])
        out.append({"rule": "maxTradesPerDay", "count": len(days), "dates": days})
    for rule, broken in (("noEntryBefore", lambda c, at: c < at), ("noEntryAfter", lambda c, at: c > at)):
        if rules.get(rule) is not None:
            at = f"{rules[rule]}:00"
            hits = [i for i in by_open if broken(trades[i]["openTime"][11:19], at)]
            out.append({"rule": rule, "count": len(hits), "dates": days_of(hits)})
    if rules.get("maxLots") is not None:
        hits = [i for i in by_open if trades[i]["lots"] > rules["maxLots"] + 1e-9]
        out.append({"rule": "maxLots", "count": len(hits), "dates": days_of(hits)})
    return out


def _by_close(statement: dict) -> list:
    return sorted(statement["trades"], key=lambda t: t["closeTime"])


def week_nets(statement: dict) -> list:
    """What the exits made or lost, in time order, those of one second added up: the week's drawdown is read from it."""
    return [s["net"] for s in steps_of(statement["trades"], statement.get("clock"))]


def week_nets_apart(statement: dict) -> list:
    """As `week_nets`, but every trade on its own, those closed at the same time included: the drawn band is compared with it. Added up, the
    week would look calmer than the weeks the band draws."""
    clock = statement.get("clock")
    return [s["net"] for s in sorted((s for t in statement["trades"] for s in steps_of([t], clock)), key=lambda s: s["time"])]


def trade_nets(statement: dict) -> list:
    """Per trade, in close order, what each of its exits made or lost: the band draws whole trades from it."""
    return [[s["net"] for s in steps_of([t], statement.get("clock"))] for t in _by_close(statement)]


def week_of(statement: dict, rules: dict) -> dict:
    trades = statement["trades"]
    total = 0
    for t in trades:
        total += net(t)
    opens = sorted(t["openTime"][:10] for t in trades)
    closes = sorted(t["closeTime"][:10] for t in trades)
    return {"first": opens[0], "last": closes[-1], "trades": len(trades), "net": total, "leaks": None,
            "rules": {k: v for k, v in rules.items() if v is not None},
            "breaches": {b["rule"]: b["count"] for b in adherence(trades, rules)}}


def change_of(now: dict, before: dict) -> dict:
    breaches = {}
    for rule in now["breaches"]:
        was = before["breaches"].get(rule)
        breaches[rule] = None if was is None or before["rules"].get(rule) != now["rules"].get(rule) \
            else now["breaches"][rule] - was
    return {"trades": now["trades"] - before["trades"], "net": now["net"] - before["net"],
            "leaks": None if now["leaks"] is None or before["leaks"] is None else now["leaks"]["count"] - before["leaks"]["count"],
            "breaches": breaches}


def drawdown_of(nets) -> float:
    cum = peak = dd = 0
    for x in (x for t in nets for x in (t if isinstance(t, list) else [t])):
        cum += x
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    return dd


def worst_day_of(statement: dict) -> float:
    """The worst day at its lowest closed point: the day's running net after each exit, as the daily limit is checked. A day
    that went through the limit and recovered shows how deep it went."""
    days: dict = {}
    low = 0
    for c in steps_of(statement["trades"], statement.get("clock")):
        d = c["time"][:10]
        days[d] = days.get(d, 0) + c["net"]
        low = min(low, days[d])
    return low


def quantile(s: list, p: float) -> float:
    n = len(s)
    h = (n - 1) * p
    lo = math.floor(h)
    hi = min(lo + 1, n - 1)
    return s[lo] + (h - lo) * (s[hi] - s[lo])


def drawn_band(pool: list, size: int, seed: int = BAND_SEED, resamples: int = BAND_RESAMPLES) -> dict:
    rand = js.mulberry32(seed)
    dds = []
    for _ in range(resamples):
        dds.append(drawdown_of([pool[math.floor(rand() * len(pool))] for _ in range(size)]))
    dds.sort()
    return {"lo": quantile(dds, 0.05), "hi": quantile(dds, 0.95)}


def _money(x: float) -> str:
    return f"{'−' if x < 0 else ''}{js.to_fixed(abs(x), 2)}"


def band_line(week: list, worst_day: float, pool: list, max_loss=None, daily_loss=None,
              seed: int = BAND_SEED, resamples: int = BAND_RESAMPLES, trades: int | None = None, apart: list | None = None,
              long: bool = False) -> dict:
    """`week` is the week's exits (`week_nets`), `apart` the same with every trade on its own (`week_nets_apart`),
    `trades` how many trades they are, `pool` one entry per trade (`trade_nets`). `long`: the file holds more than a week."""
    dd = drawdown_of(week)
    if max_loss is not None or daily_loss is not None:
        inside = (max_loss is None or dd > EPS - max_loss) and (daily_loss is None or worst_day > EPS - daily_loss)
        limits = ", ".join(([f"max loss {_money(-max_loss)}"] if max_loss is not None else []) +
                           ([f"daily loss {_money(-daily_loss)}"] if daily_loss is not None else []))
        return {"kind": "typed", "inside": inside,
                "text": f"{'In this file' if long else 'This week'}, your record shows a drawdown of {_money(dd)} and a worst day of {_money(worst_day)} "
                        f"at its lowest point, closed trades: "
                        f"{'inside your band' if inside else 'outside your band'} (the limits you typed: {limits})."}
    if len(pool) >= BAND_MIN_TRADES and week:
        b = drawn_band(pool, len(week) if trades is None else trades, seed, resamples)
        single = dd if apart is None else drawdown_of(apart)
        inside = b["lo"] - EPS <= single <= b["hi"] + EPS
        whose = "The drawdown of this file" if long else "This week's drawdown"
        how, more = (" with every trade counted on its own", " " + APART_TEXT) if abs(single - dd) > EPS else ("", "")
        return {"kind": "drawn", "inside": inside,
                "text": f"{whose}{how}, {_money(single)}, is {'inside your band' if inside else 'outside your band'} "
                        f"({_money(b['lo'])} to {_money(b['hi'])}, from {resamples:,} resamples of your own trades).{more}"}
    return {"kind": "none", "inside": None, "text": NO_BAND_TEXT}


def in_words(name: str, doc: dict) -> str:
    """The result in a few lines, the net after costs first: a page's own profit column often leaves the commission out."""
    s, costs, week = doc["read"]["statement"], doc["check"]["costs"], doc["week"]
    nets, has = [sum(x) if isinstance(x, list) else x for x in trade_nets(s)], s["has"]
    if not nets:
        return f"{name}: no closed trade in it."

    def m(x):
        return f"{x:+,.2f}".replace("-", "\u2212")
    parts = [f"{k} {m(costs[k]['amount'])}" for k in ("commission", "swap", "taxes") if has.get(k)]
    flags = doc["read"].get("flags") or []  # what the reader already says about the file's columns
    absent = [k for k in ("commission", "swap") if not has.get(k)] if not flags else []
    markets = ", ".join(f"{i['name']} ({i['trades']})" for i in doc["check"]["attempt"]["instruments"])
    L = [f"{name}: {len(nets)} closed trade{'s' if len(nets) != 1 else ''}, {week['first']} to {week['last']}: {markets}.",
         f"Net result {m(sum(nets))}" + (f", after {', '.join(parts)}; before them {m(sum(nets) - costs['total']['amount'])}" if parts else "") + "."
         + (f" The file shows no {' and no '.join(absent)}." if absent else ""),
         f"{sum(x > 0 for x in nets)} won and {sum(x < 0 for x in nets)} lost, by that result."]
    if flags:
        L.insert(2, f"How the file was read: {'; '.join(flags)}.")
    if doc["read"].get("skippedLine"):
        L.insert(1, doc["read"]["skippedLine"] + " The figures are of the rows read.")
    if doc["check"]["worstDay"]:
        L.append(f"Worst day {doc['check']['worstDay']['on']}: {m(doc['check']['worstDay']['net'])}.")
    if doc["change"]:
        L.append(f"Against the file before: net {m(doc['change']['net'])}, {doc['change']['trades']:+d} trades.")
    if doc["band"]:
        L.append(doc["band"]["text"])
    L.append("`--json` gives every trade, and the limits and rules you state. " + doc["note"])
    return "\n".join(L)
