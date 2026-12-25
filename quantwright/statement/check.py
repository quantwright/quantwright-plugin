# SPDX-License-Identifier: MIT
"""The statement maths: a Python port of /check's `analyse` (lib/statementCheck.ts), with its seeded reshuffle
(mulberry32, seed 20261109, 10,000 runs), so `qwk statement --json` gives /check's numbers.

Counts and plain facts against the limits the user stated; no advice, no forecast, no claim about a firm's own rule.
"""
from __future__ import annotations

from . import js
from .errors import KitError

RESHUFFLES = 10_000
PARTS_NOTE = ("The reshuffles count a trade closed in parts as one result on the day its last part closed, so they can miss a limit "
              "that one part reached, or show one that was never reached.")  # /check's sentence
MINUTES_NOTE = ("This file has no seconds. Trades closed in the same minute count together, so a loss, limit or target reached inside that "
                "minute can be missed.")
SEED = 20261109
EPS = 1e-6


def net(t: dict) -> float:
    return t["profit"] + t["commission"] + t["swap"] + t["taxes"]


def _sum(xs) -> float:
    s = 0
    for x in xs:
        s = s + x
    return s


def _mean(xs) -> float:
    return 0 if not xs else _sum(xs) / len(xs)


def _median(xs) -> float:
    s = sorted(xs)
    m = len(s) >> 1
    return s[m] if len(s) % 2 == 1 else (s[m - 1] + s[m]) / 2


def _day(t: str) -> str:
    return t[:10]


def steps_of(trades, clock=None) -> list[dict]:
    """The steps of the balance, in time order: {time, net, of (whose exits, by place in `trades`)}. Exits with the same time are one step, also
    of different trades: one order can close several, and nothing shows an order between them. `clock` is the statement's (text.clock_of):
    in a file with dates and no clock times each exit stays a step of its own, as one step a day would hide every loss inside a day."""
    steps: dict = {}
    for k, t in enumerate(trades):
        for i, c in enumerate(t["closes"]):
            at = (k, i) if clock == "dates" else c["time"]
            s = steps.get(at)
            if s is None:
                steps[at] = {"time": c["time"], "net": c["net"], "of": [k]}
            else:
                s["net"] += c["net"]
                s["of"].append(k)
    return sorted(steps.values(), key=lambda s: s["time"])


def minutes_note(statement: dict) -> str | None:
    """For a file that prints no seconds and has two exits in one minute: what the steps can't show then. None for every other file."""
    clock, trades = statement.get("clock"), statement["trades"]
    return MINUTES_NOTE if clock == "minutes" and len(steps_of(trades, clock)) < sum(len(t["closes"]) for t in trades) else None


def walk(nets, days, start, limits) -> str:
    balance, day_net = start, 0
    for i in range(len(nets)):
        if i > 0 and days[i] != days[i - 1]:
            day_net = 0
        balance += nets[i]
        day_net += nets[i]
        if limits["daily"] is not None and day_net <= EPS - limits["daily"]:
            return "daily"
        if limits["max"] is not None and balance <= start - limits["max"] + EPS:
            return "max"
        if limits["target"] is not None and balance >= start + limits["target"] - EPS:
            return "target"
    return "neither"


def reshuffle(nets, days, start, limits, seed=SEED, runs=RESHUFFLES) -> dict:
    """Reorders the results over the same day slots (Fisher-Yates, carried from run to run as /check does)."""
    rand = js.mulberry32(seed)
    order = list(nets)
    tally = {"runs": runs, "target": 0, "limit": 0, "neither": 0}
    for _ in range(runs):
        for i in range(len(order) - 1, 0, -1):
            j = int(rand() * (i + 1))
            order[i], order[j] = order[j], order[i]
        o = walk(order, days, start, limits)
        if o == "target":
            tally["target"] += 1
        elif o == "neither":
            tally["neither"] += 1
        else:
            tally["limit"] += 1
    return tally


def _planned_risk(t: dict):
    if t["stop"] is None:
        return "none"
    if t["openPrice"] is None or t["closePrice"] is None:
        return "unknown"
    direction = 1 if t["side"] == "buy" else -1
    distance = (t["openPrice"] - t["stop"]) * direction
    if distance <= 0:
        return "past"
    move = (t["closePrice"] - t["openPrice"]) * direction
    return (distance * t["profit"]) / move if move != 0 and t["profit"] / move > 0 else "unknown"


def _tally_instruments(trades) -> list[dict]:
    counts: dict = {}
    for t in trades:
        counts[t["instrument"]] = counts.get(t["instrument"], 0) + 1
    return sorted(({"name": k, "trades": n} for k, n in counts.items()), key=lambda x: -x["trades"])


def analyse(statement: dict, stated: dict, seed: int = SEED) -> dict:
    trades = statement["trades"]
    start = stated.get("balance")
    by_open = sorted(trades, key=lambda t: t["openTime"])
    by_close = sorted(trades, key=lambda t: t["closeTime"])
    ledger = sorted(({**c, "trade": k} for k, t in enumerate(trades) for c in t["closes"]), key=lambda e: e["time"])
    steps = steps_of(trades, statement.get("clock"))
    ident = {id(t): k for k, t in enumerate(trades)}

    def key(t):
        return ident[id(t)]

    result = _sum(net(t) for t in trades)
    instruments = _tally_instruments(trades)
    attempt = {"trades": len(trades), "firstDate": _day(by_open[0]["openTime"]),
               "lastDate": _day(by_close[-1]["closeTime"]), "instruments": instruments, "result": result,
               "resultPct": None if start is None else (result / start) * 100}

    before_close: dict = {}
    running = start if start is not None else 0
    for e in steps:
        for k in e["of"]:
            before_close.setdefault(k, running)
        running += e["net"]

    def balance_at_open(t):
        k = key(t)
        return (start or 0) + _sum(e["net"] for e in ledger if e["trade"] != k and e["time"] <= t["openTime"])

    losers = [t for t in trades if net(t) < 0]
    loss_pcts = [{"pct": js.div(-net(t), before_close[key(t)]) * 100, "on": _day(t["closeTime"])} for t in losers]
    largest = loss_pcts[0] if loss_pcts else None
    for b in loss_pcts:
        if b["pct"] > largest["pct"]:
            largest = b
    risks = [(t, _planned_risk(t)) for t in trades]
    measured = [{"money": r, "pct": js.div(r, balance_at_open(t)) * 100} for t, r in risks
                if isinstance(r, (int, float))]

    def count(kind):
        return sum(1 for _, r in risks if r == kind)

    third = len(trades) // 3
    first_third, last_third = by_open[:third], by_open[len(trades) - third:]
    after_loss, after_win = [], []
    for t in by_open:
        prev = [u for u in by_close if u is not t and u["closeTime"] <= t["openTime"]]
        p = prev[-1] if prev else None
        if p is not None and net(p) < 0:
            after_loss.append(t["lots"])
        if p is not None and net(p) > 0:
            after_win.append(t["lots"])

    def spans():
        out = []
        for x in instruments:
            own = [t for t in by_open if t["instrument"] == x["name"]]
            out.append({"name": x["name"], "first": _day(own[0]["openTime"]), "last": _day(own[-1]["openTime"])})
        return out
    loser_nets = [net(t) for t in losers]
    size = {
        "trades": len(trades), "losers": len(losers),
        "lossPct": None if start is None or not losers else {
            "median": _median([x["pct"] for x in loss_pcts]), "largest": largest["pct"], "on": largest["on"]},
        "lossMoney": None if not losers else {"median": _median(loser_nets), "largest": min(loser_nets)},
        "planned": {
            "measured": len(measured),
            "money": None if not measured else {"median": _median([m["money"] for m in measured]),
                                                "largest": max(m["money"] for m in measured)},
            "pct": None if start is None or not measured else {"median": _median([m["pct"] for m in measured]),
                                                               "largest": max(m["pct"] for m in measured)},
            "none": count("none"), "past": count("past"), "unknown": count("unknown"),
        },
        "lots": None if third == 0 else {
            "trades": third, "first": _mean([t["lots"] for t in first_third]),
            "last": _mean([t["lots"] for t in last_third]),
            "firstInstruments": _tally_instruments(first_third), "lastInstruments": _tally_instruments(last_third)},
        "afterLoss": {"trades": len(after_loss), "average": _mean(after_loss)},
        "afterWin": {"trades": len(after_win), "average": _mean(after_win)},
        "spans": spans(),
    }

    gross = _sum(p for p in (t["profit"] for t in trades) if p > 0)

    def cost_line(amount):
        return {"amount": amount, "share": (-amount / gross) * 100 if gross > 0 else None,
                "perTrade": amount / len(trades)}
    commission = _sum(t["commission"] for t in trades)
    swap = _sum(t["swap"] for t in trades)
    taxes = _sum(t["taxes"] for t in trades)
    costs = {"grossProfit": gross, "commission": cost_line(commission), "swap": cost_line(swap),
             "taxes": cost_line(taxes), "total": cost_line(commission + swap + taxes)}

    def lim(k):
        return None if start is None or stated.get(k) is None else (start * stated[k]) / 100
    limits = {"daily": lim("daily"), "max": lim("max"), "target": lim("target")}
    days: dict = {}
    balance = start if start is not None else 0
    peak = balance
    lowest = {"balance": balance, "on": attempt["firstDate"]}
    drawdown = {"amount": 0, "from": peak, "on": attempt["firstDate"]}
    reached = {"daily": None, "maxFromStart": None, "maxFromPeak": None, "target": None}
    s0 = start or 0
    for e in steps:
        on = _day(e["time"])
        d = days.get(on) or {"net": 0, "low": 0}
        balance += e["net"]
        d["net"] += e["net"]
        d["low"] = min(d["low"], d["net"])
        days[on] = d
        peak = max(peak, balance)
        if peak - balance > drawdown["amount"]:
            drawdown = {"amount": peak - balance, "from": peak, "on": on}
        if balance < lowest["balance"]:
            lowest = {"balance": balance, "on": on}
        if limits["daily"] is not None and d["net"] <= EPS - limits["daily"] and reached["daily"] is None:
            reached["daily"] = on
        if limits["max"] is not None and balance <= s0 - limits["max"] + EPS and reached["maxFromStart"] is None:
            reached["maxFromStart"] = on
        if limits["max"] is not None and peak - balance >= limits["max"] - EPS and reached["maxFromPeak"] is None:
            reached["maxFromPeak"] = on
        if limits["target"] is not None and balance >= s0 + limits["target"] - EPS and reached["target"] is None:
            reached["target"] = on
    day_list = [{"on": on, **d} for on, d in days.items()]
    worst = day_list[0]
    for b in day_list:
        if b["net"] < worst["net"]:
            worst = b
    deepest = day_list[0]
    for b in day_list:
        if b["low"] < deepest["low"]:
            deepest = b

    can = start is not None and limits["target"] is not None and (limits["daily"] is not None or limits["max"] is not None)
    luck = None
    if can:
        luck = {**reshuffle([net(t) for t in by_close], [_day(t["closeTime"]) for t in by_close], start, limits, seed),
                "real": walk([e["net"] for e in steps], [_day(e["time"]) for e in steps], start, limits)}
    return js.clean({
        "statement": statement, "stated": {k: v for k, v in stated.items() if v is not None}, "start": start,
        "attempt": attempt, "size": size, "costs": costs, "limits": limits, "reached": reached, "luck": luck,
        "worstDay": {"on": worst["on"], "net": worst["net"]}, "deepestDay": {"on": deepest["on"], "low": deepest["low"]},
        "drawdown": drawdown, "lowest": {**lowest, "below": max(0, s0 - lowest["balance"])},
    })


def _percent(label: str, raw):
    if raw is None:
        return None
    n = float(raw)
    if not (n == n and abs(n) != float("inf")) or n <= 0 or n > 100:
        raise KitError(f"The {label} is a % of the starting balance: a number above 0, up to 100.")
    return n


def stated_from(balance=None, daily=None, max_=None, target=None) -> dict:
    """The limits as typed, with /check's own checks and words. None is "not given"."""
    if balance is not None and not (balance == balance and balance > 0 and balance != float("inf")):
        raise KitError("The starting balance is a number above 0.")
    return {"balance": balance, "daily": _percent("daily loss limit", daily), "max": _percent("max loss limit", max_),
            "target": _percent("profit target", target)}
