# SPDX-License-Identifier: MIT
"""Two `qwk` commands: `fills court` and `forward-check`.

cli.py holds one parser block and one dispatch line for these; everything else is here.
"""
from __future__ import annotations

import json
from pathlib import Path

from .statement.generic import DATE_ORDER_FLAG
from .util import NOT_CHECKED, OK, Refused, utcnow


def add_parsers(sub) -> None:
    f = sub.add_parser("fills", help="the weeks since a freeze, from your own trades")
    fs = f.add_subparsers(dest="fcmd", required=True)
    k = fs.add_parser("court", help="the weekly sums and counts for the court, from your statement or a trade list")
    k.add_argument("--freeze-id", required=True, help="the id `qwk rule-freeze` printed")
    k.add_argument("--bars", help="the bars of the rule's market, from a few months before the freeze on")
    src = k.add_mutually_exclusive_group(required=True)
    src.add_argument("--trades", help="a trade list of the frozen rule on these bars, made as for the freeze (any rule, your own code too)")
    src.add_argument("--statement", help="your broker statement, for a rule qwk can replay (ma_cross)")
    k.add_argument("--instrument", help="with --statement: only this instrument's trades")
    k.add_argument("--lab")
    k.add_argument("--utc-offset", type=int, help="NinjaTrader: your PC's offset from UTC in minutes")
    k.add_argument(DATE_ORDER_FLAG, choices=["dmy", "mdy"], help="a generic CSV whose dates are all day 12 or less: dmy = day first, mdy = month first")
    k.add_argument("--from-week", help="first ISO week to cover (YYYY-Www); weeks with no numbers show as missing")
    k.add_argument("--to-week", help="last ISO week to cover")
    k.add_argument("--send", action="store_true", help="send the counts and sums (opt-in; never trades or prices)")
    k.add_argument("--licence-row", action="append", default=[], help="where the numbers come from; with --statement the default is broker_statement")
    k.add_argument("--dataset", action="append", default=[], help="a catalogue dataset the numbers came from")
    fc = sub.add_parser("forward-check", help="when the hold-out runs out: no second look; a forward check on new bars")
    fcs = fc.add_subparsers(dest="wcmd", required=True)
    h = fcs.add_parser("hidden-years", help="ask for hidden years: one look, then refused")
    h.add_argument("--window", required=True, help="which hidden years (a Sim is SIM-<seed>)")
    r = fcs.add_parser("run", help="your frozen rule's trades since you registered, with the number of looks")
    r.add_argument("--trades", required=True, help="a trade list (DATA-CONTRACT.md) from your rule on the new bars")
    r.add_argument("--registered-at", required=True, help="when you registered, e.g. 2026-11-02T14:30:00Z")
    r.add_argument("--bars", help="the bars file, to count the bars that arrived after registration")
    r.add_argument("--freeze-id", help="the rule `qwk rule-freeze` froze: also says whether these trades look normal for it")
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
                                         Path(a.bars) if a.bars else None, a.freeze_id)
        print(json.dumps(res, indent=1), file=deps.out)
        return OK
    return _court(a, deps)


def _court(a, deps) -> int:
    from . import card, fillscourt, freeze
    from .data import catalog, peek
    from .statement import KitError, read
    from .statement.rules import detect_shape
    p = Path(a.statement or a.trades)
    try:
        raw = p.read_bytes()
    except OSError:
        raise Refused(f"Couldn't read {p}. Nothing was sent.")
    if (detect_shape(raw) or {}).get("id", "").startswith("tradingview") or (peek.fingerprint(p) or "").startswith("tradingview"):
        raise Refused(fillscourt.courtintake.TV_REFUSED)
    if not a.bars:
        raise Refused(fillscourt.NO_BARS)
    rec, bars, source = freeze.find(a.freeze_id, a.lab), card.read_bars(Path(a.bars)), ""
    if a.trades:
        def weeks(*_):
            return fillscourt.listWeeks(rec, p, bars, utcnow().date().isoformat())
        read_as = {}
    else:
        weeks = None
        try:
            read_as = read(raw, a.utc_offset, a.date_order)
        except KitError as e:
            raise Refused(e.text)
        source = read_as.get("format") or ""
    res = fillscourt.weekly_bodies(rec.get("server_freeze_id") or rec["freeze_id"], {**rec, "bars": bars, "instrument": a.instrument},
                                   read_as, raw, a.from_week, a.to_week, weeks)
    print(fillscourt.summary(res), file=deps.out)
    if a.trades:
        print(fillscourt.AS_GIVEN, file=deps.out)
    if not a.send:
        print("Not sent. Add --send to send these counts and sums (never trades or prices).", file=deps.out)
        return OK
    rows, sources = list(a.licence_row), [source]
    for x in a.dataset:
        m = catalog.load(x, home=deps.home)[1]
        rows.append(str(m.get("licence_row", "unknown")))
        sources.append(str(m.get("source", "")))
    rows = rows or (["broker_statement"] if a.statement else [])
    server = deps.court_server
    for b in res["bodies"]:
        msg = fillscourt.courtintake.send(b, rows, sources, server)
        print(f"{b['iso_week']}: {msg}", file=deps.out)
        if msg in (fillscourt.courtintake.UNREACHABLE, fillscourt.courtintake.NO_ANSWER, fillscourt.courtintake.NO_TOKEN):  # no server, no key
            return NOT_CHECKED
        if msg.startswith(fillscourt.courtintake.TOO_MANY):
            print(f"Run the same command again in a minute, with --from-week {b['iso_week']}.", file=deps.out)
            return NOT_CHECKED
    line = fillscourt.courtintake.state_line(server, rec.get("server_freeze_id"))
    if line:
        print(line, file=deps.out)
    return OK
