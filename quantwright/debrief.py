# SPDX-License-Identifier: MIT
"""`qwk debrief --json`: what the lab's log shows for the weekly debrief, from code.

"Since you were away": when the last debrief on this machine is more than a week old (or there is none), the runs,
versions and looks at held-out data the log shows since then. TradingView lines and erased lines are left out
(graph.read). "Due for review": up to 5 studies whose `qwk lab cadence` review date has come since the last debrief,
oldest first; a retired study is never due. `--json` reads only; `qwk debrief --record`, the step that finishes a
debrief, records it in `.quant/state/debrief.json`, so asking twice keeps the due list.
A run is a `run` event or a version `qwk run`/`qwk record` logged; an edit (H10, "edited, not run") is not a run.
The statement numbers stay with `qwk statement --json`; the empty-state texts stay in debrief/empty-states.json.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import records
from .lab import graph
from .lab.common import read_json, write_json
from .util import iso, parse_iso

SCHEMA = "qw-debrief-1"
STATE = Path(".quant") / "state" / "debrief.json"
AWAY_DAYS = 7
DUE_MAX = 5
NO_LAB = "No lab here (.quant/lab.toml), so there is no log to read. Nothing was recorded."


def _counts(events: list) -> dict:
    runs = [e for e in events if (e.get("type") == "run" and e.get("kind") != records.MAE_KIND)
            or (e.get("type") == "version" and e.get("by") == records.BY)]
    versions = records.tries_of(events)
    return {"runs": len(runs), "versions": sum(versions.values()), "holdout_looks": sum(1 for e in events if graph.is_look(e))}


def _away(events: list, last: dt.datetime | None, now: dt.datetime) -> dict | None:
    if last is not None and now - last <= dt.timedelta(days=AWAY_DAYS):
        return None
    gap = [e for e in events if last is None or parse_iso(e["ts"]) > last]
    c = _counts(gap)
    if last is None:
        start = parse_iso(events[0]["ts"]).date().isoformat() if events else None
        head = (f"No debrief recorded on this machine yet. Since the log began ({start}), it shows: " if start
                else "No debrief recorded on this machine yet, and the log is empty.")
    else:
        head = f"Since your last debrief ({last.date().isoformat()}, {(now - last).days} days ago), the log shows: "
    text = head if not events else head + (f"{c['runs']} run(s) logged, {c['versions']} version(s) tried, "
                                           f"{c['holdout_looks']} look(s) at held-out data. TradingView events are "
                                           "not counted.")
    return {"since": iso(last) if last else None, **c, "text": text}


def _due(events: list, last: dt.datetime | None, today: dt.date) -> list:
    plans, retired = {}, set()
    for e in events:
        if e.get("type") == "cadence":
            plans[e["study"]] = e  # the newest cadence for a study wins
        elif e.get("type") == "retire":
            retired.add(e.get("study"))
    after = last.date() if last else None
    out = []
    for study, e in plans.items():
        if study in retired:
            continue
        d, step = dt.date.fromisoformat(e["from"]), dt.timedelta(days=e["every_days"])
        if after is not None and d <= after:
            d += step * ((after - d) // step + 1)  # the first review date after the last debrief
        if d <= today:
            out.append({"study": study, "due": d.isoformat(), "every_days": e["every_days"]})
    return sorted(out, key=lambda r: (r["due"], r["study"]))[:DUE_MAX]


def build(lab: Path | None, now: dt.datetime) -> dict:
    """The debrief's log facts. Reads only."""
    if lab is None:
        return {"schema": SCHEMA, "lab": None, "since_away": None, "due": [], "note": NO_LAB}
    path = lab / STATE
    last = (read_json(path, {}) or {}).get("last")
    last = parse_iso(last) if last else None
    events = graph.read(lab)
    out = {"schema": SCHEMA, "lab": str(lab), "last_debrief": iso(last) if last else None,
           "since_away": _away(events, last, now), "due": _due(events, last, now.date())}
    return out


def record(lab: Path | None, now: dt.datetime) -> str:
    """`qwk debrief --record`: the debrief is done; the next one counts from now."""
    if lab is None:
        return NO_LAB
    write_json(lab / STATE, {"last": iso(now)})
    return f"Debrief recorded ({iso(now)}). The next debrief counts from here."
