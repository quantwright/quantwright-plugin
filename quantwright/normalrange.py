# SPDX-License-Identifier: MIT
"""What normal looks like for a frozen rule, from its own backtest, worked out the day it is frozen.

Most rules need years for a verdict, so for a long time the useful question is another one: is what I see
since the freeze ordinary for this rule? The range answers it with what a trader notices: how often it trades, how many losses come
in a row, and (where each trade's effect on the account is known) how far the account falls from a high. It is a description, never a
verdict, and says nothing about what to do. On your own data it stays on this machine: the freeze's local record holds it, and
`qwk forward-check run --freeze-id` compares the trades since with it.

The limits allow for looking every week for two years. Futures of 104 weeks are drawn from the backtest's own weeks, in runs of four
weeks on average, and the limits are the narrowest that 19 of 20 of those futures never leave. Before that the backtest's weeks are
drawn anew twice: a backtest is one draw of the rule itself, so its pace and its average are estimates, and a range that takes
them as known calls unchanged rules unusual. Measured on made-up rules that never change, about 1 in 10 still leaves the limits
at least once in the two years, about 3 in 10 when its trades come in bursts (STILL_UNCHANGED says it). The server's freezes have
the same maths (vectors/court/normal-range.json pins both)."""
from __future__ import annotations

import math

import numpy as np

from .court import iso_week, week_ordinal

SCHEMA = "qw.normal/1"
MIN_TRADES = 20
MIN_WEEKS = 13  # under this many trades or whole weeks a draw only repeats a handful of them: no range is said
PACE_WEEKS = (13, 26, 52)
NEXT_TRADES = (10, 30, 100)
PATHS = 1000
AHEAD = 104  # weeks
RUN_WEEKS = 4
MAY_LEAVE = PATHS // 20


def _futures(weeks: int, seed: int) -> list[list[int]]:
    """PATHS futures of AHEAD weeks, each a list of week numbers of the backtest."""
    state = seed & 0xFFFFFFFF

    def draw(n: int) -> list[int]:
        nonlocal state
        out, at = [], 0
        for t in range(n):
            state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
            if t == 0 or state * RUN_WEEKS < 4294967296:
                state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
                at = state * weeks >> 32
            else:
                at = (at + 1) % weeks
            out.append(at)
        return out

    out = []
    for _ in range(PATHS):
        once = draw(weeks)
        twice = [once[i] for i in draw(weeks)]
        out.append([twice[i] for i in draw(AHEAD)])
    return out


def losing_run(rets) -> int:
    """The longest run of trades that did not win."""
    run = most = 0
    for r in rets:
        run = 0 if r > 0 else run + 1
        most = max(most, run)
    return most


def fall(returns) -> float:
    """The deepest fall from a high, as a fraction, over trades compounded in order."""
    equity = high = 1.0
    worst = 0.0
    for r in returns:
        equity *= max(0.0, 1 + r)
        high = max(high, equity)
        worst = max(worst, 1 - equity / high)
    return worst


def _week(day: str) -> int:
    return week_ordinal(iso_week(day[:10]))


def _worst(trades: list[dict], per: list[int], first: int, seed: int, account: bool) -> tuple[list[int], list[int], dict]:
    """(pace windows, trade windows, {limit: each future's worst reading over its weekly looks}). A look reads the longest window there is by
    then, as normal_check does; "fewest" is kept negative, so that more is always worse."""
    weeks, futures = len(per), np.array(_futures(len(per), seed))
    counts = np.array(per)[futures]
    done = np.cumsum(counts, axis=1)
    pace = [h for h in PACE_WEEKS if weeks >= 2 * h]
    # A window of trades needs a look at it in at least half the futures. One that trades fast is past its 10th or 30th trade before the
    # first look, and a limit nothing was read for would stay at zero and call a single loss unusual.
    ahead: list[int] = []
    for h in reversed(NEXT_TRADES):
        seen = (counts > 0) & (done >= h) & ((done < ahead[0]) if ahead else True)
        if h <= len(trades) and 2 * int(seen.any(axis=1).sum()) >= PATHS:
            ahead.insert(0, h)
    worst: dict = {}
    since = np.concatenate([np.zeros((PATHS, 1), dtype=done.dtype), done], axis=1)
    for h, longer in zip(pace, [*pace[1:], AHEAD + 1]):
        looks = np.arange(h, longer)
        closed = since[:, looks] - since[:, looks - h]
        worst["fewest", h], worst["most", h] = -closed.min(axis=1), closed.max(axis=1)
    if not ahead:
        return pace, ahead, worst
    # Each future's trades in order; of a week with more trades than the longest window, only the last ones can be seen by a look
    of_week: list[list[int]] = [[] for _ in per]
    for k, t in enumerate(trades):
        w = _week(t["exit"]) - first
        if 0 <= w < weeks:
            of_week[w].append(k)
    lost = np.array([not t["ret"] > 0 for t in trades])
    left = np.array([max(0.0, 1 + t["account"]) for t in trades]) if account else None
    recent = np.zeros((PATHS, ahead[-1]), dtype=np.int64)  # the last trades of each future, the newest at the right
    for h in ahead:
        worst["losing_run", h] = np.zeros(PATHS)
        if account:
            worst["drop", h] = np.zeros(PATHS)
    for week in range(AHEAD):
        for w in np.unique(futures[:, week]):
            new = of_week[w][-ahead[-1]:]
            if new:
                at = futures[:, week] == w
                recent[at] = np.concatenate([recent[at][:, len(new):], np.tile(new, (int(at.sum()), 1))], axis=1)
        for h, longer in zip(ahead, [*ahead[1:], None]):
            at = np.flatnonzero((counts[:, week] > 0) & (done[:, week] >= h) & ((done[:, week] < longer) if longer else True))
            if not len(at):
                continue
            seen = recent[at][:, -h:]
            run = most = np.zeros(len(at))
            equity = high = np.ones(len(at))
            deepest = np.zeros(len(at))
            for k in range(h):
                run = np.where(lost[seen[:, k]], run + 1, 0)
                most = np.maximum(most, run)
                if account:
                    equity = equity * left[seen[:, k]]
                    high = np.maximum(high, equity)
                    deepest = np.maximum(deepest, 1 - equity / high)
            worst["losing_run", h][at] = np.maximum(worst["losing_run", h][at], most)
            if account:
                worst["drop", h][at] = np.maximum(worst["drop", h][at], deepest)
    return pace, ahead, worst


def _limits(worst: dict) -> dict:
    """The narrowest limits, all at the same depth, that at most MAY_LEAVE futures ever leave."""
    order = {k: np.sort(v)[::-1] for k, v in worst.items()}
    limits = {k: v[0] for k, v in order.items()}
    for depth in range(1, MAY_LEAVE + 1):
        closer = {k: v[depth] for k, v in order.items()}
        if int(np.any([worst[k] > closer[k] for k in worst], axis=0).sum()) > MAY_LEAVE:
            break
        limits = closer
    return limits


def normal_range(trades: list[dict], first: str, last: str, seed: int) -> dict | None:
    """The range of a backtest's closed trades ({"exit": ISO time, "ret": net return, "account": its return on the account or None})
    over the days it ran. `seed` (32 bits) fixes the draws. None when the backtest is too short for one."""
    trades = sorted(trades, key=lambda t: t["exit"])
    start = _week(first) + 1  # whole weeks only: the first and the last week of the window may be cut short
    weeks = max(0, _week(last) - start)
    if len(trades) < MIN_TRADES or weeks < MIN_WEEKS:
        return None
    per = [0] * weeks
    for t in trades:
        w = _week(t["exit"]) - start
        if 0 <= w < weeks:
            per[w] += 1
    account = all(t["account"] is not None for t in trades)
    pace, ahead, worst = _worst(trades, per, start, seed, account)
    if not worst:
        return None
    limit = _limits(worst)
    return {"schema": SCHEMA, "trades": len(trades), "weeks": weeks,
            "pace": [{"weeks": h, "fewest": -int(limit["fewest", h]), "most": int(limit["most", h])} for h in pace],
            "next": [{"trades": h, "losing_run": int(limit["losing_run", h]),
                      "drop_pct": max(1, math.ceil(100 * float(limit["drop", h]) - 1e-9)) if account else None} for h in ahead]}


def normal_check(r: dict, trades: list[dict], weeks: tuple[int, int] | None) -> dict | None:
    """The trades since the freeze against the range: the last 10, 30 or 100 trades (the most there are) and the last 13, 26 or
    52 whole weeks. `weeks`: the first and the last whole week since the freeze (court.week_ordinal), or None. None: too few to say."""
    trades = sorted(trades, key=lambda t: t["exit"])
    n = next((x for x in reversed(r["next"]) if x["trades"] <= len(trades)), None)
    p = next((x for x in reversed(r["pace"]) if x["weeks"] <= weeks[1] - weeks[0] + 1), None) if weeks else None
    if not n and not p:
        return None
    out: dict = {"pace": None, "next": None}
    if p:
        closed = sum(1 for t in trades if weeks[1] - p["weeks"] < _week(t["exit"]) <= weeks[1])
        out["pace"] = {"weeks": p["weeks"], "trades": "fewer" if closed < p["fewest"] else "more" if closed > p["most"] else "inside"}
    if n:
        lately = trades[-n["trades"]:]
        known = n["drop_pct"] is not None and all(t["account"] is not None for t in lately)
        out["next"] = {"trades": n["trades"], "losing_run": "outside" if losing_run(t["ret"] for t in lately) > n["losing_run"] else "inside",
                       "drop": ("outside" if 100 * fall(t["account"] for t in lately) > n["drop_pct"] else "inside") if known else None}
    return out


# ---------- the words (the server's own) ----------

NO_NORMAL_TEXT = "What normal looks like: not said, because the backtest has too few trades or too few weeks for it."


NOT_AN_EDGE = "That is about how often it trades, its losses in a row and its falls, not about whether it beats luck."
STILL_UNCHANGED = ("A rule that hasn't changed can get this sentence too: of the made-up rules in our tests about 1 in 10 did at least once within two "
                   "years, about 3 in 10 of those that trade in bursts, and more of the very active ones; over a longer time it happens more often. So it is a reason to look, not a verdict.")


def _s(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _of_pace(p: dict) -> str:
    return _s(p["most"], "trade", "trades") if p["fewest"] == p["most"] else f"{p['fewest']} to {_s(p['most'], 'trade', 'trades')}"


def normal_text(r: dict | None) -> str:
    """The range in words: the shortest pace window and 30 trades (the longest there is when shorter)."""
    if r is None:
        return NO_NORMAL_TEXT
    said = []
    if r["pace"]:
        said.append(f"{_of_pace(r['pace'][0])} in {r['pace'][0]['weeks']} weeks")
    if r["next"]:
        n = next((x for x in r["next"] if x["trades"] == 30), r["next"][-1])
        down = "" if n["drop_pct"] is None else f" and a fall of up to {n['drop_pct']}% from a high, counted at closed trades"
        said.append(f"among its last {n['trades']} trades, up to {_s(n['losing_run'], 'loss', 'losses')} in a row{down}")
    return (f"What normal looks like, from this rule's own {r['trades']} backtest trades: {'; '.join(said)}. "
            "These limits are wide because they allow for two years of looking every week and for how little one backtest shows.")


def normal_check_text(r: dict, c: dict) -> str:
    """The comparison in words. It never says what to do."""
    n = c["next"] and next(x for x in r["next"] if x["trades"] == c["next"]["trades"])
    p = c["pace"] and next(x for x in r["pace"] if x["weeks"] == c["pace"]["weeks"])
    odd = []
    if n and c["next"]["losing_run"] == "outside":
        odd.append(f"more than {_s(n['losing_run'], 'loss', 'losses')} in a row within its last {n['trades']} trades")
    if n and c["next"]["drop"] == "outside":
        odd.append(f"a fall of more than {n['drop_pct']}% from a high within its last {n['trades']} trades")
    if p and c["pace"]["trades"] == "fewer":
        odd.append(f"fewer than {_s(p['fewest'], 'trade', 'trades')} in its last {p['weeks']} weeks")
    if p and c["pace"]["trades"] == "more":
        odd.append(f"more than {_s(p['most'], 'trade', 'trades')} in its last {p['weeks']} weeks")
    over = " and ".join(([f"its last {n['trades']} trades"] if n else []) + ([f"its last {p['weeks']} weeks"] if p else []))
    if not odd:
        return f"Since the freeze it looks normal: {over} stayed inside those limits. {NOT_AN_EDGE}"
    return f"Since the freeze something is unusual for this rule: {'; '.join(odd)}. {STILL_UNCHANGED}"
