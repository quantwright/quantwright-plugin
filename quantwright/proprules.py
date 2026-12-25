# SPDX-License-Identifier: MIT
"""A local twin of the server's prop-firm rules replay: one path of trading days through a firm's rules.

The days you give are walked, in order, through the rules you give: the drawdown floor (static, trailing at the end
of the day, trailing inside the day), the daily-loss limit (a fail, or a pause for the day), the profit target with its
minimum trading days and profitable days, and the best-day (consistency) cap. It reports where the path ended and why.

It is the same arithmetic as the server's `replayPropFirmRun`, checked against 20 cases the server answered
(`tests/skills7/prop_rules_sim_20.json`). It reads no network, writes no file and sends nothing. It is not
`propreplay.py`: that reshuffles closed trades 10,000 ways against dollar limits; this walks one given sequence of
days against percentage rules, day by day. The rules are the ones you give; check them with your firm.
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from .util import Refused

LABEL = ("The days you gave, walked through the rules you gave: a described path, not a forecast and not a size "
         "to trade. Check the rules with your firm.")
NEEDS = ("accountSize", "profitTargetPct", "maxDailyLossPct", "maxTrailingLossPct", "minTradingDays")
DD_TYPES = ("static", "trailing-eod", "trailing-intraday")
BREACH_TYPES = ("daily-loss", "trailing-dd", "static-dd", "intraday-dd", "consistency", "min-days", "target-hit",
                "time-expiry", "news", "session-flat", "position-size")
RULE_LABEL = {"daily-loss": "Daily loss limit", "trailing-dd": "Trailing drawdown", "static-dd": "Static drawdown",
              "intraday-dd": "Intraday drawdown", "consistency": "Consistency rule", "min-days": "Min trading days",
              "time-expiry": "Ran out of time", "target-hit": "Passed", "news": "News-trading rule",
              "session-flat": "Held past the firm's close", "position-size": "Maximum position size"}


def _fixed(x: float, nd: int) -> str:
    """JavaScript's Number.prototype.toFixed: exact decimal value, ties away from zero."""
    q = Decimal(1).scaleb(-nd)
    s = Decimal(abs(x)).quantize(q, rounding=ROUND_HALF_UP)
    return ("-" if x < 0 and s != 0 else "") + format(s, "f")


def _check(profile: dict) -> None:
    if not isinstance(profile, dict):
        raise Refused("The rules must be a JSON object. Nothing was computed.")
    miss = [k for k in NEEDS if k not in profile]
    if miss:
        raise Refused(f"The rules lack {', '.join(miss)}. Nothing was computed.")
    for k in NEEDS:
        v = profile[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise Refused(f"The rule {k} must be a number of 0 or more. Nothing was computed.")
    if profile["accountSize"] <= 0:
        raise Refused("The rule accountSize must be above 0. Nothing was computed.")
    dd = profile.get("drawdownType", "trailing-eod")
    if dd not in DD_TYPES:
        raise Refused(f"drawdownType must be one of {', '.join(DD_TYPES)}. Nothing was computed.")


def replay(profile: dict, days: list, opened: list | None = None, breach_on: list | None = None,
           collect_curve: bool = False, collect_room: bool = False) -> dict:
    """Walk `days` (a list of lists of P&L in account currency, in the order the account moved) through `profile`
    (the server's field names: accountSize, profitTargetPct, maxDailyLossPct, maxTrailingLossPct, minTradingDays,
    drawdownType, hasDailyLossLimit, dailyLossFrom, dailyLossBreach, consistencyPct, consistencyAppliesTo,
    minProfitableDays, profitableDayMin, trailingLockAt)."""
    _check(profile)
    if not isinstance(days, list) or any(not isinstance(d, list) for d in days):
        raise Refused("The days must be a list of lists of numbers. Nothing was computed.")
    for d in days:
        for x in d:
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                raise Refused("Every trade in the days must be a finite number. Nothing was computed.")
    for name, arr in (("opened", opened), ("breachOn", breach_on)):
        if arr is not None and len(arr) != len(days):
            raise Refused(f"{name} must have one entry per day. Nothing was computed.")
    for b in breach_on or []:
        if b is not None and b not in BREACH_TYPES:
            raise Refused(f"breachOn takes {', '.join(BREACH_TYPES)} or null. Nothing was computed.")

    start = profile["accountSize"]
    target = start * profile["profitTargetPct"]
    daily_on_base = (profile.get("dailyLossFrom") or {}).get("amountOf") == "base"
    daily_fixed = start * profile["maxDailyLossPct"]
    max_dd = start * profile["maxTrailingLossPct"]
    dd_type = profile.get("drawdownType") or "trailing-eod"
    has_daily = profile.get("hasDailyLossLimit") is not False
    pauses = (profile.get("dailyLossBreach") or {}).get("action") == "pause-day"
    consistency = (profile.get("consistencyPct")
                   if (profile.get("consistencyAppliesTo") or "evaluation") == "evaluation" else None)
    min_prof_days = profile.get("minProfitableDays") or 0
    prof_day_min = profile.get("profitableDayMin") or 0
    profitable_days = 0
    traded_days = 0

    equity = peak = eod = trough = float(start)
    max_dd_frac = 0.0
    best = -math.inf
    worst = math.inf
    day_pnls: list[float] = []
    floor = start - max_dd
    locked = False
    lock_level = start + target if profile.get("trailingLockAt") == "target" and math.isfinite(target) else start
    violations: list[dict] = []
    blocked = False
    curve = [1.0] if collect_curve else None
    daily_used_max = 0.0
    loss_used_max = 0.0

    def loss_used(eq: float) -> float:
        return max(0.0, (floor + max_dd - eq) / max_dd) if max_dd > 0 else 0.0

    def finish(passed: bool, reason: str) -> dict:
        out = {"passed": passed, "terminalPnL": equity - start, "tradingDaysCompleted": len(day_pnls),
               "peakEquity": peak, "troughEquity": trough, "maxDrawdownFrac": max_dd_frac,
               "bestDayPnL": best if day_pnls else 0, "worstDayPnL": worst if day_pnls else 0,
               "profitableDays": profitable_days, "violations": violations, "passReason": reason}
        if curve is not None:
            out["equityMultiples"] = curve
        if collect_room:
            out["room"] = {"dailyLossUsedMax": max(0.0, daily_used_max) if has_daily else None,
                           "maxLossUsedNow": loss_used(equity), "maxLossUsedMax": max(loss_used_max, loss_used(equity))}
        return out

    for d, day in enumerate(days):
        day_start = equity
        daily_loss = day_start * profile["maxDailyLossPct"] if daily_on_base else daily_fixed
        day_pnl = 0.0
        if opened[d] is True if opened is not None else True:
            traded_days += 1
        for pnl in day:
            equity += pnl
            day_pnl += pnl
            if curve is not None:
                curve.append(equity / start)
            if equity > peak:
                peak = equity
            if equity < trough:
                trough = equity
            if peak > 0:
                dd = (peak - equity) / peak
                if dd > max_dd_frac:
                    max_dd_frac = dd
            if dd_type == "trailing-intraday" and not locked:
                f = peak - max_dd
                if f > floor:
                    floor = f
            if collect_room:
                loss_used_max = max(loss_used_max, loss_used(equity))
                if has_daily and daily_loss > 0:
                    daily_used_max = max(daily_used_max, (day_start - equity) / daily_loss)
            if equity < floor:
                kind = "static-dd" if dd_type == "static" else "trailing-dd" if dd_type == "trailing-eod" else "intraday-dd"
                label = "static" if kind == "static-dd" else "trailing" if kind == "trailing-dd" else "intraday trailing"
                violations.append({"day": d, "type": kind, "delta": floor - equity,
                                   "detail": f"Equity {_fixed(equity, 0)} fell below {label} floor {_fixed(floor, 0)}"})
                return finish(False, kind)
            if has_daily and day_start - equity >= daily_loss:
                if pauses:
                    break
                violations.append({"day": d, "type": "daily-loss", "delta": day_start - equity - daily_loss,
                                   "detail": f"Day loss {_fixed(day_start - equity, 0)} exceeds daily limit {_fixed(daily_loss, 0)}"})
                return finish(False, "daily-loss")

        day_pnls.append(day_pnl)
        if day_pnl > 0 and day_pnl >= prof_day_min:
            profitable_days += 1
        best = max(best, day_pnl)
        worst = min(worst, day_pnl)
        eod = equity

        broken = breach_on[d] if breach_on is not None else None
        if broken:
            violations.append({"day": d, "type": broken, "delta": 0,
                               "detail": f"{RULE_LABEL[broken]} — the firm's terms fail the account"})
            return finish(False, broken)

        if dd_type == "trailing-eod" and not locked:
            nf = eod - max_dd
            if nf > floor:
                floor = nf
            if eod >= lock_level + max_dd:
                floor = lock_level
                locked = True
        if collect_room:
            loss_used_max = max(loss_used_max, loss_used(eod))

        if eod < floor:
            kind = "static-dd" if dd_type == "static" else "trailing-dd"
            label = "static" if dd_type == "static" else "trailing"
            violations.append({"day": d, "type": kind, "delta": floor - eod,
                               "detail": f"End-of-day equity {_fixed(eod, 0)} below {label} floor {_fixed(floor, 0)}"})
            return finish(False, kind)

        total = equity - start
        if total >= target and traded_days >= profile["minTradingDays"] and profitable_days >= min_prof_days:
            if consistency is not None and best > consistency * total:
                blocked = True
                continue
            return finish(True, "target-hit")

    total = equity - start
    if total >= target and blocked and consistency is not None and best > consistency * total:
        violations.append({"day": len(days) - 1, "type": "consistency", "delta": best - consistency * total,
                           "detail": f"Best day ({_fixed(best, 0)}) is {_fixed(best / total * 100, 1)}% of total profit, "
                                     f"above the {_fixed(consistency * 100, 0)}% cap — kept trading but never diluted it "
                                     "within the horizon"})
        return finish(False, "consistency")
    if total >= target:
        if profitable_days < min_prof_days:
            plural = "" if profitable_days == 1 else "s"
            plus = f" of {prof_day_min}+" if prof_day_min > 0 else ""
            violations.append({"day": len(days) - 1, "type": "min-days", "delta": min_prof_days - profitable_days,
                               "detail": f"Target hit but only {profitable_days} profitable day{plural}{plus}; "
                                         f"{min_prof_days} required"})
            return finish(False, "min-days")
        violations.append({"day": len(days) - 1, "type": "min-days", "delta": profile["minTradingDays"] - traded_days,
                           "detail": f"Target hit but only {traded_days} days traded; {profile['minTradingDays']} required"})
        return finish(False, "min-days")
    return finish(False, "time-expiry")


def run_document(doc: dict) -> dict:
    """`{"profile": {...}, "days": [[...]], "opened": [...], "breachOn": [...]}` -> the replay and its label."""
    if not isinstance(doc, dict) or "profile" not in doc or "days" not in doc:
        raise Refused('The input must be a JSON object with "profile" and "days". Nothing was computed.')
    r = replay(doc["profile"], doc["days"], opened=doc.get("opened"), breach_on=doc.get("breachOn"),
               collect_curve=bool(doc.get("collectCurve")), collect_room=bool(doc.get("collectRoom")))
    return {"label": LABEL, "result": r}
