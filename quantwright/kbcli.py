# SPDX-License-Identifier: MIT
"""Two `qwk` commands: `fills court` and `forward-check`.

cli.py holds one parser block and one dispatch line for these; everything else is here.
"""
from __future__ import annotations

import json
from pathlib import Path

from .statement.generic import DATE_ORDER_FLAG
from .util import NOT_CHECKED, OK, Refused, loads_refusing_duplicates


def add_parsers(sub) -> None:
    f = sub.add_parser("fills", help="the rule-vs-you weekly numbers from your own broker statement")
    fs = f.add_subparsers(dest="fcmd", required=True)
    k = fs.add_parser("court", help="your rule-vs-you weekly counts for the court, from your own statement")
    k.add_argument("--freeze-id", required=True)
    k.add_argument("--rule", required=True, help="your frozen rule, as the JSON the diff reads")
    k.add_argument("--statement", required=True)
    k.add_argument("--utc-offset", type=int, help="NinjaTrader: your PC's offset from UTC in minutes")
    k.add_argument(DATE_ORDER_FLAG, choices=["dmy", "mdy"], help="a generic CSV whose dates are all day 12 or less: dmy = day first, mdy = month first")
    k.add_argument("--from-week", help="first ISO week to cover (YYYY-Www); weeks with no numbers show as missing")
    k.add_argument("--to-week", help="last ISO week to cover")
    k.add_argument("--send", action="store_true", help="send the counts and sums (opt-in; never trades or prices)")
    k.add_argument("--licence-row", action="append", default=[], help="default: broker_statement")
    fc = sub.add_parser("forward-check", help="when the hold-out runs out: no second look; a forward check on new bars")
    fcs = fc.add_subparsers(dest="wcmd", required=True)
    h = fcs.add_parser("hidden-years", help="ask for hidden years: one look, then refused")
    h.add_argument("--window", required=True, help="which hidden years (a Sim is SIM-<seed>)")
    r = fcs.add_parser("run", help="your frozen rule's trades since you registered, with the number of looks")
    r.add_argument("--trades", required=True, help="a trade list (DATA-CONTRACT.md) from your rule on the new bars")
    r.add_argument("--registered-at", required=True, help="when you registered, e.g. 2026-11-02T14:30:00Z")
    r.add_argument("--bars", help="the bars file, to count the bars that arrived after registration")
    for x in (h, r):
        x.add_argument("--study", default="default")
        x.add_argument("--lab")


def run(a, deps) -> int:
    if a.cmd == "forward-check":
        from . import forwardcheck
        if a.wcmd == "hidden-years":
            print(forwardcheck.request_hidden_years(a.window, a.study, a.lab), file=deps.out)
            return OK
        res = forwardcheck.forward_check(Path(a.trades), a.registered_at, a.study, a.lab,
                                         Path(a.bars) if a.bars else None)
        print(json.dumps(res, indent=1), file=deps.out)
        return OK
    return _court(a, deps)


def _court(a, deps) -> int:
    from . import fillscourt
    from .data import peek
    from .statement import KitError, read
    from .statement.rules import detect_shape
    p = Path(a.statement)
    raw = p.read_bytes()
    if (detect_shape(raw) or {}).get("id", "").startswith("tradingview") or (peek.fingerprint(p) or "").startswith("tradingview"):
        raise Refused(fillscourt.courtintake.TV_REFUSED)
    try:
        statement = read(raw, a.utc_offset, a.date_order)
        rule = loads_refusing_duplicates(Path(a.rule).read_text(encoding="utf-8"))
    except KitError as e:
        raise Refused(e.text)
    except (OSError, ValueError) as e:
        raise Refused(f"Couldn't read the rule ({e.__class__.__name__}). Nothing was sent.")
    res = fillscourt.weekly_bodies(a.freeze_id, rule, statement, raw, a.from_week, a.to_week)
    print(fillscourt.summary(res), file=deps.out)
    if not a.send:
        print("Not sent. Add --send to send these counts and sums (never trades or prices).", file=deps.out)
        return OK
    rows = a.licence_row or ["broker_statement"]
    for b in res["bodies"]:
        msg = fillscourt.courtintake.send(b, rows, [statement.get("format") or ""], deps.court_server)
        print(msg, file=deps.out)
        if msg in (fillscourt.courtintake.UNREACHABLE, fillscourt.courtintake.NO_TOKEN):  # no server, no key
            return NOT_CHECKED
    return OK
