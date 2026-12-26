# SPDX-License-Identifier: MIT
"""`qwk rule-vs-you`: a frozen rule replayed over the dates of your own statement, against your fills. Local only: nothing is sent, nothing is saved.

The replay is the freeze's rule on daily bars (`ma_cross`: a signal on the bar where the fast average of the close
crosses above the slow one; the rule's entry and exit are that bar's close). Your long trades are matched to the
rule's signals one to one, nearest first, when you opened within `tolerance_days` business days of the signal date. Then:

  - a signal with no trade of yours: "signals not taken" (missed);
  - a trade of yours with no signal: "trades the rule didn't make" (extra);
  - for a matched pair, your exit date before, after or on the rule's: earlier, later or on time;
  - 1R is the freeze's `r_pct` percent of the rule's entry price. Slippage is in R, positive when it cost price:
    entry (yours minus the rule's) and exit (the rule's minus yours), averaged over matched pairs;
  - the R difference of a pair is (your exit - your entry) / 1R minus (the rule's exit - the rule's entry) / 1R.

Only counts and R differences come out. Where the rule's data was ours (mode 2) there is nothing else: no date and no
price of the rule. On your own data (mode 3) or Sim (mode 4) each matched pair also gets a row. "Size" is a field of
what you did ("2 contracts; your rule says 1"), never an instruction.

With `--signals`, any rule: whoever wrote it hands over the days on which it says enter, and this counts and lists which of
your trades opened on one of them (`against_signals`). Your own daily bars only; exits and prices are not compared.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import freeze
from .util import Refused

SCHEMA = "qw-rule-vs-you-1"
DATA_ENDS = "Your data ends {d}; fills after it were not compared."
NO_PRICE = ("Your statement has no entry or exit price for {n}: the result against the rule can't be worked out there. The slippage "
            "and R figures are of the prices it has.")
NO_SIDE = ("Your statement doesn't show whether {n} opened long or short: not compared with the rule, and not counted as a trade it "
           "didn't make.")
NOT_DAILY = "The rule is replayed on daily bars (a session_date column). Nothing was compared."
TOLERANCE_DAYS = 1


def _sma(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    if len(c) >= n:
        cs = np.cumsum(np.concatenate([[0.0], c]))
        out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def replay(rule: dict, bars: dict, open_too: bool = False) -> list[dict]:
    """The rule's closed round trips on daily bars: {signal, entry, exit_date, exit}; with `open_too`, the one still open at
    the last bar as well."""
    if "session_date" not in bars:
        raise Refused(NOT_DAILY)
    p = rule["params"]
    close = np.asarray(bars["close"], dtype=float)
    days = [str(d) for d in bars["session_date"]]
    on = _sma(close, p["fast"]) > _sma(close, p["slow"])  # nan compares False
    trades, entry = [], None
    for t in range(len(close)):
        if on[t] and entry is None:
            entry = t
        elif not on[t] and entry is not None:
            trades.append({"signal": days[entry], "entry": float(close[entry]), "exit_date": days[t],
                           "exit": float(close[t])})
            entry = None
    if open_too and entry is not None:
        trades.append({"signal": days[entry], "entry": float(close[entry]), "exit_date": days[-1], "exit": float(close[-1])})
    return trades


def differs_from(rule: dict, bars: dict, trades: dict) -> str | None:
    """Where a trade list is not this rule's, in words, or None. Every trade must be one of the rule's on these bars, entered
    and left within a bar of it (a fill on the next open is the same rule), and none may be missing in between. The first may
    start late and the last may end early: a test has a first and a last day."""
    if "session_date" not in bars:
        return None  # only daily bars can be replayed
    dates = np.asarray([str(d) for d in bars["session_date"]])
    row = {d: i for i, d in enumerate(dates)}

    def at(ts):
        return np.searchsorted(dates, [str(np.datetime64(int(v), "ns").astype("datetime64[D]")) for v in ts])
    start, end = at(trades["entry_ts"]), at(trades["exit_ts"])
    order = np.argsort(start, kind="stable")
    left = [(row[t["signal"]], row[t["exit_date"]]) for t in replay(rule, bars, open_too=True)]
    for i in order:
        a, b = int(start[i]), int(end[i])
        hit = next((w for w in left if trades["side"][i] > 0
                    and (0 <= a - w[0] <= 1 or i == order[0] and w[0] <= a < w[1])
                    and (0 <= b - w[1] <= 1 or i == order[-1] and a <= b <= w[1])), None)
        if hit is None:
            return f"the trade from {dates[min(a, len(dates) - 1)]} to {dates[min(b, len(dates) - 1)]} is not one of its trades"
        left.remove(hit)
    missing = [w for w in left if start.min() <= w[0] <= start.max()]
    return f"it also enters on {dates[missing[0][0]]}, which your list has not" if missing else None


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def match(rec: dict, bars: dict, trades: list[dict], tolerance_days: int = TOLERANCE_DAYS):
    """The matching behind `compare`: (users, window, pairs, missed, extra, notes). `pairs` are (signal, your trade);
    `users` is empty when none of your trades closed inside the data. Also used by the weekly bridge (fillscourt)."""
    rule = rec["rule"]
    if rule["family"] not in freeze.FAMILIES:
        raise Refused(freeze.OWN_NOT_REPLAYED.format(id=rec["freeze_id"], known=", ".join(freeze.FAMILIES)))
    notes = []
    data_end = max(str(d) for d in bars["session_date"])
    users = [t for t in trades if t["side"] is not None]
    if len(users) < len(trades):
        notes.append(NO_SIDE.format(n=_plural(len(trades) - len(users), "trade", "trades")))
    if not users:
        raise Refused(" ".join([*notes, "The statement has no trades to compare. Nothing was compared."]))
    late = [t for t in users if t["closeTime"][:10] > data_end]  # the rule's exit can't be read past the data
    if late:
        notes.append(DATA_ENDS.format(d=data_end))
    users = sorted((t for t in users if t["closeTime"][:10] <= data_end), key=lambda t: t["openTime"])
    if not users:
        return users, None, [], [], [], notes
    dated = [t for t in trades if t["closeTime"][:10] <= data_end]  # also those without a direction: the statement covers their days
    start = min(t["openTime"][:10] for t in dated)
    end = max(t["closeTime"][:10] for t in dated)
    first = str(np.busday_offset(start, -tolerance_days, roll="backward"))  # a fill can come after its signal
    sigs = [s for s in replay(rule, bars) if first <= s["signal"] <= end]
    used, pairs = set(), []
    for s in sigs:
        best = None
        for j, u in enumerate(users):
            if j in used or u["side"] != "buy":
                continue
            a, b = sorted((u["openTime"][:10], s["signal"]))
            d = int(np.busday_count(a, b))  # business days: a Friday signal filled on Monday is one day
            if d <= tolerance_days and (best is None or d < best[0]):
                best = (d, j)
        if best:
            used.add(best[1])
            pairs.append((s, users[best[1]]))
    matched_ids = {id(s) for s, _ in pairs}
    missed = [s for s in sigs if id(s) not in matched_ids]
    extra = [u for j, u in enumerate(users) if j not in used]
    return users, (start, end), pairs, missed, extra, notes


def compare(rec: dict, bars: dict, trades: list[dict], tolerance_days: int = TOLERANCE_DAYS) -> dict:
    """The diff as a dict. `rec` is a freeze record, `trades` a statement's round trips (qwk statement's shape)."""
    p = rec["rule"]["params"]
    aggregate_only = rec.get("data_mode") == 2
    users, window, pairs, missed, extra, notes = match(rec, bars, trades, tolerance_days)
    if not users:
        return _doc(rec, aggregate_only, None, [], notes, [], [], p)
    start, end = window
    rows = []

    def less(a, b, unit):
        return None if a is None or b is None else (a - b) / unit
    blank = sum(u["openPrice"] is None or u["closePrice"] is None for _, u in pairs)
    if blank:
        notes.append(NO_PRICE.format(n=_plural(blank, "matched trade", "matched trades")))
    for s, u in pairs:
        unit = s["entry"] * p["r_pct"] / 100.0
        e_slip = less(u["openPrice"], s["entry"], unit)
        x_slip = less(s["exit"], u["closePrice"], unit)
        timing = ("earlier" if u["closeTime"][:10] < s["exit_date"] else
                  "later" if u["closeTime"][:10] > s["exit_date"] else "on time")
        rows.append({"signal": s["signal"], "exit_date": s["exit_date"], "timing": timing, "entry_slip_r": e_slip,
                     "exit_slip_r": x_slip, "r_difference": None if e_slip is None or x_slip is None else -(e_slip + x_slip),
                     "exit_difference_r": less(u["closePrice"], s["exit"], unit), "lots": u["lots"]})
    return _doc(rec, aggregate_only, (start, end), rows, notes, missed, extra, p)


def _doc(rec, aggregate_only, window, rows, notes, missed, extra, p) -> dict:
    n = len(rows)
    early = [r for r in rows if r["timing"] == "earlier"]
    later = [r for r in rows if r["timing"] == "later"]

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None
    known = [r["r_difference"] for r in rows if r["r_difference"] is not None]
    sizes = sum(1 for r in rows if r["lots"] != p["qty"])
    doc = {"schema": SCHEMA, "freeze_id": rec["freeze_id"], "data_mode": rec.get("data_mode"),
           "window": None if window is None else {"from": window[0], "to": window[1]},
           "signals_not_taken": len(missed), "trades_the_rule_didnt_make": len(extra), "matched": n,
           "exits": {"earlier": len(early), "later": len(later), "on_time": n - len(early) - len(later)},
           "slippage_r": {"entry_mean": mean([r["entry_slip_r"] for r in rows]),
                          "exit_mean": mean([r["exit_slip_r"] for r in rows])},
           "r_difference": {"total": sum(known) if known else None if rows else 0.0,
                            "mean": mean(known)},
           "early_exit_difference_r_mean": mean([r["exit_difference_r"] for r in early]),
           "size_differs": sizes, "notes": notes}
    if not aggregate_only:
        doc["rows"] = [{"signal": r["signal"], "exit_date": r["exit_date"], "exit": r["timing"],
                        "entry_slip_r": r["entry_slip_r"], "exit_slip_r": r["exit_slip_r"],
                        "r_difference": r["r_difference"],
                        "size": f"{r['lots']:g} contracts; your rule says {p['qty']}" if r["lots"] != p["qty"] else None}
                       for r in rows]
        doc["signals_not_taken_on"] = [s["signal"] for s in missed]
        doc["trades_the_rule_didnt_make_on"] = [{"opened": u["openTime"][:10], "side": "long" if u["side"] == "buy" else "short"} for u in extra]
    doc["text"] = text(doc, aggregate_only)
    return doc


def _r(x) -> str:
    return "n/a" if x is None else f"{x:+.2f}R"


def text(doc: dict, aggregate_only: bool = False) -> str:
    """Your record shows ... : counts and R differences."""
    e = doc["exits"]
    s = (f"Your record shows: {_plural(doc['signals_not_taken'], 'signal', 'signals')} not taken, "
         f"{_plural(doc['trades_the_rule_didnt_make'], 'trade', 'trades')} the rule didn't make; "
         f"{_plural(e['earlier'], 'exit', 'exits')} earlier than the rule's, {e['later']} later")
    if doc["early_exit_difference_r_mean"] is not None:
        s += f"; the early exits differ from the rule's by {_r(doc['early_exit_difference_r_mean'])} on average"
    if doc["matched"]:
        sl = doc["slippage_r"]
        s += (f"; slippage {_r(sl['entry_mean'])} on entries and {_r(sl['exit_mean'])} on exits on average; "
              f"{_r(doc['r_difference']['total'])} in all, yours minus the rule's")
        if doc["size_differs"]:
            s += f"; your size differs from the rule's on {_plural(doc['size_differs'], 'trade', 'trades')}"
    s += "."
    if doc.get("trades_the_rule_didnt_make_on"):
        s += " Trades the rule didn't make, by the day they opened: " + ", ".join(
            x["opened"] + (" (short)" if x["side"] == "short" else "") for x in doc["trades_the_rule_didnt_make_on"]) + "."
    if doc.get("signals_not_taken_on"):
        s += f" Signals not taken: {', '.join(doc['signals_not_taken_on'])}."
    if aggregate_only:
        s += " The rule ran on our data, so only these totals are shown."
    return " ".join([s] + doc["notes"])


def run(freeze_id: str | None, statement_trades: list[dict], bars: dict, lab=None,
        tolerance_days: int = TOLERANCE_DAYS, instrument: str | None = None) -> dict:
    rec = freeze.find(freeze_id, lab)
    if instrument:
        statement_trades = [t for t in statement_trades if instrument.upper() in str(t.get("instrument", "")).upper()]
    return compare(rec, bars, statement_trades, tolerance_days)


# ---- any rule, by its signal days ----
SIDES = {"long": "buy", "buy": "buy", "1": "buy", "1.0": "buy", "short": "sell", "sell": "sell", "-1": "sell", "-1.0": "sell"}


def own_list(path: Path) -> tuple[list[dict], list[str]] | None:
    """A DATA-CONTRACT.md trade list in the shape of a statement's trades with what its reader has to say, or None if the file isn't one. One entry with
    several exits is one trade, as on the card; one still open counts, for it was entered."""
    from . import card, tradelist
    from .data import contract
    try:
        if not {"entry_ts", "exit_ts", "side"} <= set(contract.read_table(path).column_names):
            return None
    except Exception:  # a broker's page or workbook: the statement reader's
        return None
    t = card.read_trades(path, open_ok=True)

    def day(ts):
        return str(np.datetime64(int(ts), "ns").astype("datetime64[s]")).replace("T", " ")
    return [{"openTime": day(t["entry_ts"][ks[0]]), "closeTime": day(max(t["exit_ts"][k] for k in ks)), "side": "buy" if t["side"][ks[0]] > 0 else "sell",
             "instrument": t["symbol"][ks[0]] if t.get("symbol") else ""} for ks in tradelist.by_trade(t)], t.notes


def read_signals(path: Path) -> list[tuple[str, str]]:
    """(day, buy or sell) for each row."""
    from .data import contract
    t = contract.read_table(path)
    if "session_date" not in t.column_names:
        raise Refused("The signals need a session_date column, one row per day on which the rule says enter. Nothing was compared.")
    rows = t.to_pylist()
    out = []
    for r in rows:
        side = SIDES.get(str(r.get("side", "long")).strip().lower())
        if side is None:
            raise Refused(f"A signal's side is long or short, not {r['side']!r}. Nothing was compared.")
        out.append((str(r["session_date"])[:10], side))
    return sorted(set(out))


def against_signals(bars: dict, signals: list[tuple[str, str]], trades: list[dict], enter: str = "next", instrument: str | None = None,
                    notes=()) -> dict:
    """Which trades opened where the rule says enter: on the session after a signal (`next`) or on its own day (`same`)."""
    if "session_date" not in bars:
        raise Refused(NOT_DAILY)
    days = [str(d)[:10] for d in bars["session_date"]]
    row = {d: i for i, d in enumerate(days)}
    if strange := [d for d, _ in signals if d not in row]:
        raise Refused(f"{_plural(len(strange), 'signal is', 'signals are')} on a day the bars don't have (first: {strange[0]}). Nothing was compared.")
    if instrument:
        trades = [t for t in trades if instrument.upper() in str(t.get("instrument", "")).upper()]
    users = sorted((t for t in trades if t["side"] is not None), key=lambda t: t["openTime"])
    notes = [*notes, *([NO_SIDE.format(n=_plural(len(trades) - len(users), "trade", "trades"))] if len(users) < len(trades) else [])]
    outside = [t for t in users if t["openTime"][:10] not in row]
    if outside:
        notes.append(f"Not compared, because the bars have no such day: {_plural(len(outside), 'trade', 'trades')} "
                     f"({', '.join(t['openTime'][:10] for t in outside)}). The day is the one written in the trade's time.")
    users = [t for t in users if t["openTime"][:10] in row]
    if not users:
        raise Refused(" ".join([*notes, "There is no trade to compare. Nothing was compared."]))
    says = {(row[d], side) for d, side in signals}

    def follows(t, lag):
        return (row[t["openTime"][:10]] - lag, t["side"]) in says
    lag, other = (1, 0) if enter == "next" else (0, 1)
    follow, against = ([t for t in users if follows(t, lag) is yes] for yes in (True, False))
    first, last = users[0]["openTime"][:10], users[-1]["openTime"][:10]
    enters = {d: days[row[d] + lag] if row[d] + lag < len(days) else "9999" for d, _ in signals}  # a signal on the last bar enters after it
    beside = sum(not first <= enters[d] <= last for d, _ in signals)
    missed = [(d, side) for d, side in signals if first <= enters[d] <= last
              and not any(t["openTime"][:10] <= enters[d] <= t["closeTime"][:10] for t in users)]
    # Of these, the ones a trade did follow when the entry is counted the other way: a trade that follows its own signal already is not that of another.
    otherwise = [d for d, side in missed if any(t["side"] == side and row[t["openTime"][:10]] - other == row[d] for t in against)]
    missed = [d for d, _ in missed]

    def since(t):
        i = row[t["openTime"][:10]]
        before = [k for k, side in says if side == t["side"] and k <= i - lag]
        return i - lag - max(before) if before else None

    def why(t):
        if follows(t, other):
            return "on the signal's own day" if enter == "next" else "on the session after the signal"
        n = since(t)
        return "no signal before it" if n is None else f"{_plural(n, 'session', 'sessions')} late"
    doc = {"schema": "qw-rule-signals-1", "trades": len(users), "signals": len(signals), "enter": enter, "follow": len(follow), "dont_follow": len(against),
           "follow_on": [t["openTime"][:10] for t in follow],
           "dont_follow_on": [{"opened": t["openTime"][:10], "side": t["side"], "sessions_since_a_signal": since(t), "why": why(t)} for t in against],
           "signals_not_taken_while_flat": missed, "of_those_taken_if_other_entry": otherwise, "signals_before_or_after_your_trades": beside, "follow_if_other_entry": sum(follows(t, other) for t in users), "notes": notes}
    where = {"next": "on the session after a signal", "same": "on the signal's own day"}
    alt = "same" if enter == "next" else "next"
    L = [f"{doc['follow']} of {len(users)} trades {'follows' if len(follow) == 1 else 'follow'} the rule: opened {where[enter]}. {len(against)} "
         f"{'does' if len(against) == 1 else 'do'} not."]
    if follow:
        L.append("Follow it, by the day they opened: " + ", ".join(doc["follow_on"]) + ".")
    if against:
        L.append("Don't: " + ", ".join(f"{x['opened']} ({x['why']})" for x in doc["dont_follow_on"]) + ".")
    L.append(f"Signals not taken between your first and last entry, while no trade was open: {len(missed)}" + (f" ({', '.join(missed)})" if missed else "") + "."
             + (f" But {len(otherwise)} of them {'was' if len(otherwise) == 1 else 'were'} entered {'on the session after the signal' if alt == 'next' else 'on the day of the signal'}"
                + (f": the other {len(missed) - len(otherwise)} had no trade of their own." if len(missed) > len(otherwise) else ".") if otherwise else "")
             + (f" {_plural(beside, 'more signal lies', 'more signals lie')} before or after those entries and {'is' if beside == 1 else 'are'} not judged." if beside else ""))
    L.append(f"The same {_plural(len(users), 'trade', 'trades')} counted the other way, as opened {where[alt]} (`--enter {alt}`): {doc['follow_if_other_entry']} of "
             f"{len(users)}, instead of the {len(follow)} and not in addition to them. The signal days are as given; exits and prices were not compared.")
    doc["text"] = "\n".join(L + notes)
    return doc
