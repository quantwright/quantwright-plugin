# SPDX-License-Identifier: MIT
"""`qwk data-audit`, `qwk session-align`, `qwk prop-rules-sim`: three local, read-only checks.
The maths is in dataaudit.py, sessionalign.py and proprules.py. Exit codes: 0 nothing found in what was
checked, 1 something found, 2 not checked."""
from __future__ import annotations

import json
from pathlib import Path

from . import dataaudit, proprules, sessionalign
from .util import NOT_CHECKED, OK, PROBLEMS, Refused

VENUES = ["XNYS", "CME_GLOBEX"]


def add_parsers(sub) -> None:
    da = sub.add_parser("data-audit", help="facts about a local bar file: gaps, duplicates, time order, bad prices, "
                        "split-like jumps, missing trading days, session coverage. Changes nothing.")
    da.add_argument("file")
    da.add_argument("--venue", help="check the bars against this exchange: its session hours (XNYS, CME_GLOBEX) and, by any exchange's "
                    "four-letter code (XETR for Xetra), its trading days with no bar")
    da.add_argument("--session", choices=["rth", "eth"], default="rth", help="XNYS only: regular or extended hours")
    da.add_argument("--json", action="store_true")
    sa = sub.add_parser("session-align", help="find a constant or daylight-saving offset between a bar file's "
                        "timestamps and the venue's session; writes nothing unless --write-aligned names a new file")
    sa.add_argument("file")
    sa.add_argument("--venue", required=True, choices=[*VENUES, "FX"])
    sa.add_argument("--session", choices=["rth", "eth"], default="rth")
    sa.add_argument("--write-aligned", metavar="NEW_FILE", help="write a corrected copy here (never over the input)")
    sa.add_argument("--json", action="store_true")
    pr = sub.add_parser("prop-rules-sim", help="walk days of P&L through a firm's rules (a local twin of the server's "
                        "replay); a described path, not a forecast")
    pr.add_argument("file", help='JSON: {"profile": {...}, "days": [[pnl, ...], ...]} (see skills/prop-rules-sim)')
    pr.add_argument("--json", action="store_true")


def run(a, deps) -> int:
    out = deps.out
    if a.cmd == "data-audit":
        r = dataaudit.audit(Path(a.file), a.venue, a.session)
        print(json.dumps(r, indent=1) if a.json else dataaudit.render(r), file=out)
        return PROBLEMS if r["findings"] else OK
    if a.cmd == "session-align":
        r = sessionalign.align_file(Path(a.file), a.venue, a.session, Path(a.write_aligned) if a.write_aligned else None)
        print(json.dumps(r, indent=1) if a.json else sessionalign.render(r), file=out)
        if r["status"] == "no_good_fit":
            return NOT_CHECKED
        return OK if r["status"].startswith("constant") and r["constant_correction_hours"] == 0 else PROBLEMS
    try:
        doc = json.loads(Path(a.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"Not checked: {a.file} isn't readable JSON ({e}). Nothing was computed.")
    res = proprules.run_document(doc)
    r = res["result"]
    if a.json:  # `day` is the place in the input's list, from 0; `day_number` is the day as it is said, from 1
        said = [{**v, "day_number": v["day"] + 1} for v in r["violations"]]
        print(json.dumps({**res, "result": {**r, "violations": said}}, indent=1), file=out)
    else:
        print(f"{res['label']}\nEnded: {r['passReason']} (passed: {r['passed']}) after {r['tradingDaysCompleted']} "
              f"day(s); P&L {r['terminalPnL']:.2f}; best day {r['bestDayPnL']:.2f}; worst completed day {r['worstDayPnL']:.2f}.",
              file=out)
        for v in r["violations"]:
            print(f"- day {v['day'] + 1}: {v['detail']}", file=out)
    return OK
