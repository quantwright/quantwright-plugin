# SPDX-License-Identifier: MIT
"""When the hold-out runs out: no second look, and a forward check instead.

The same hidden years are looked at once. A second request for them is refused with a warning, and the first request
carries one. What you can do after that is a forward check: your frozen rule's trades on bars that arrived after you
registered, with the number of looks you have taken at them. Nothing here is a try: a look is a typed `keep` event
(counts nothing), and the hold-out request logs the look it always logged. No draw is inserted anywhere, so the count
that never drops doesn't move. Everything stays on this machine ("logged on your machine").
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

from . import records
from .lab import graph
from .tradelist import whole
from .util import Refused, iso, utcnow

BY = "qwk forward-check"
FIRST_WARNING = ("This is your one look at these hidden years. After it they are no longer a hold-out, and a second "
                 "request is refused. To go on, run a forward check on bars that arrive after you registered.")
SECOND_REFUSED = ("You already looked at these hidden years, so they are no longer a hold-out. Nothing was written. "
                  "Run a forward check on bars after you registered (qwk forward-check).")
NS = 10**9


def not_yet_normal(normal: dict, bars_given: bool) -> str:
    """What it takes before the trades can be compared with the range."""
    after = [f"{x['trades']} trades" for x in normal["next"][:1]] + [f"{x['weeks']} whole weeks{'' if bars_given else ' (with --bars)'}" for x in normal["pace"][:1]]
    return f"Too few trades and weeks yet to say whether it looks normal: that takes {' or '.join(after)} since the freeze."


def _same_window(e: dict, window: str) -> bool:
    return (e.get("kind") == "holdout_look"
            and ((e.get("params") or {}).get("window") == window or str(e.get("label", "")).endswith(f" on {window}")))


def hidden_years_looks(window: str, lab=None) -> int:
    return sum(1 for e in records.read(lab) if _same_window(e, window))


def request_hidden_years(window: str, study: str = "default", lab=None, log: bool = True) -> str:
    """The guard for a request for hidden years: the warning on the first, a refusal after. `window` names the years
    (a Sim is "SIM-<seed>"). Logs the one look when `log` is set (a caller that logs its own look passes False)."""
    if hidden_years_looks(window, lab):
        raise Refused(SECOND_REFUSED)
    if log:
        records.record(f"hold-out look 1 on {window}", study, params={"window": window}, lab=lab,
                       kind="holdout_look", mode=4)
    return FIRST_WARNING


def _utc_ns(stamp: str) -> int:
    try:
        t = _dt.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        raise Refused(f"{stamp!r} isn't a date and time (like 2026-11-02T14:30:00Z). Nothing was checked.")
    if t.tzinfo is None:
        t = t.replace(tzinfo=_dt.timezone.utc)
    return int(t.timestamp()) * NS


def _day(ns: int) -> str:
    return _dt.datetime.fromtimestamp(int(ns) // NS, _dt.timezone.utc).date().isoformat()


def _whole_weeks(since: int, last: int) -> tuple[int, int] | None:
    """The first and the last whole week after `since` that the bars cover to its Friday, or None."""
    from .court import iso_week, week_ordinal
    first = week_ordinal(iso_week(_day(since))) + 1
    end = _dt.date.fromisoformat(_day(last))
    until = week_ordinal(iso_week(end.isoformat())) - (0 if end.weekday() >= 4 else 1)
    return (first, until) if until >= first else None


def forward_looks(study: str, lab=None) -> int:
    root = records._root(lab)
    return sum(1 for e in graph.read(root) if e.get("type") == "keep" and e.get("by") == BY and e.get("study") == study)


def forward_check(trades: Path, registered_at: str, study: str = "default", lab=None, bars: Path | None = None,
                  freeze_id: str | None = None) -> dict:
    """Your frozen rule's trades that opened after registration, described. Earlier trades are left out and counted. With `freeze_id`
    they are compared with what normal looks like for that rule (normalrange.py); how often it trades needs `bars`.

    `net_pnl` is the list's own `pnl`, else side x price change x quantity x the contract's multiplier, before costs. Where the multiplier
    isn't known it is points times quantity; `net_unit`, for a list without `pnl`, says which: "money" or "points"."""
    import numpy as np

    from . import card, freeze, normalrange
    from .data import specs
    normal = freeze.find(freeze_id, lab).get("normal_range") if freeze_id else None
    tr = card.read_trades(Path(trades))
    t0 = _utc_ns(registered_at)
    names, given = sorted(set(tr["symbol"] or [""])), "pnl" in tr
    known = given or all(specs.future(n) for n in names)
    mult = np.array([specs.multiplier(n) for n in tr["symbol"]]) if known and tr["symbol"] else 1.0
    tr = whole(tr, tr["pnl"] if given else (tr["exit_price"] - tr["entry_price"]) * tr["side"] * tr["qty"] * mult)
    keep = tr["entry_ts"] > t0
    n, left_out = int(keep.sum()), int((~keep).sum())
    pnl = tr["net"][keep]
    bars_after = weeks = None
    if bars is not None:
        b = card.read_bars(Path(bars))
        bars_after = int((card._bar_ts(b) > t0).sum())
        weeks = _whole_weeks(t0, int(card._bar_ts(b)[-1]))
    if given:
        how = ""
    elif known:
        how = " before costs (" + ", ".join(f"{specs.multiplier(x):g} for each point of {x}" for x in names) + ")"
    else:
        of = ", ".join(x for x in names if x)
        how = (" points (price change times quantity, before costs: the list has no pnl column and qwk doesn't know what a point"
               f"{f' of {of}' if of else ''} is worth)")
    looks = forward_looks(study, lab) + 1
    try:
        graph.append(records._root(lab), "keep", {"by": BY, "study": study, "kind": "forward_look", "look": looks,
                                                  "registered_at": registered_at, "trades_after": n, "at": iso(utcnow())})
    except graph.LogError as e:
        raise Refused(f"Couldn't log this look in the lab's graph ({e.text}). Nothing was checked.")
    res = {"look": looks, "registered_at": registered_at, "trades_after_registration": n,
           "trades_left_out_before_registration": left_out, "net_pnl": round(float(pnl.sum()), 10) if n else None,
           **({} if given else {"net_unit": "money" if known else "points"}), "bars_after_registration": bars_after}
    head = f"Forward check, look {looks} (logged on your machine)."
    if n == 0:
        body = "No trades opened after you registered yet."
    else:
        body = f"{n} trade{'s' if n != 1 else ''} opened after you registered; net {res['net_pnl']:{'g' if given else '.10g'}}{how}."
    if left_out:
        body += f" {left_out} earlier trade{'s' if left_out != 1 else ''} left out."
    if freeze_id:
        since = [{"exit": _day(x), "ret": float(p), "account": None} for x, p in zip(tr["exit_ts"][keep], pnl)]
        check = normalrange.normal_check(normal, since, weeks) if normal else None
        res["normal_check"] = check
        body += " " + (normalrange.normal_check_text(normal, check) if check else not_yet_normal(normal, bars is not None) if normal else normalrange.NO_NORMAL_TEXT)
    res["text"] = f"{head} {body} Described, not a verdict; it adds no try."
    return res
