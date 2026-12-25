# SPDX-License-Identifier: MIT
"""The retirement record, the idea pipeline and cadence notes as typed graph events.

`qwk lab retire|idea|cadence` append `retire`, `idea` and `cadence` events to `research/graph/events.jsonl`
through the graph API. They count nothing: an idea or a retirement is never a try, and the count reads only
`version` events (`graph.version_keys`). The text in them is the user's own typing; anything that looks like
TradingView output or a pasted table is refused with `qwk keep`'s check, and nothing is logged.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import graph
from .common import utcnow
from ..keep import _TV, _tabular

STATES = ("idea", "testing", "held-out", "live")
TV_REFUSED = ("Refused: this looks like TradingView output or a pasted table. Only your own typed words are kept. "
              "The kit is built to keep TradingView's results out of saved files (our rule; TradingView's terms bar storing "
              "them systematically, §27.3). Nothing was logged.")


class Refused(Exception):
    def __init__(self, text: str):
        super().__init__(text)
        self.text = text


def _typed(value: str, what: str, limit: int) -> str:
    v = (value or "").strip()
    if not v:
        raise Refused(f"Refused: type the {what}. Nothing was logged.")
    if len(v) > limit or (what == "name" and "\n" in v):
        raise Refused(f"Refused: the {what} is at most {limit} characters{' on one line' if what == 'name' else ''}. "
                      "Nothing was logged.")
    if _TV.search(v) or _tabular(v):
        raise Refused(TV_REFUSED)
    return v


def study_tries(lab: Path, study: str) -> int:
    """The tries logged for this study, as the card counts them (records.logged_tries)."""
    from .. import records
    return records.logged_tries(study, lab)


def holdout_spent(lab: Path, study: str) -> bool:
    return any(e.get("type") == "holdout_spend" and e.get("study") == study for e in graph.read(lab))


def retire(lab: Path, study: str, reason: str) -> dict:
    study, reason = _typed(study, "name", 80), _typed(reason, "reason", 1000)
    n = study_tries(lab, study)
    return graph.append(lab, "retire", {
        "by": "qwk lab retire", "study": study, "reason": reason,
        "tries_logged": n or None,  # none logged is "not recorded", never 0 or 1
        "hold_out": "spent" if holdout_spent(lab, study) else "not recorded"})


def idea(lab: Path, study: str, state: str = "idea", note: str | None = None) -> dict:
    study = _typed(study, "name", 80)
    if state == "retired":
        raise Refused("Retiring goes through `qwk lab retire <idea> --reason \"<your words>\"`. Nothing was logged.")
    if state not in STATES:
        raise Refused(f"Refused: the stage is one of {', '.join(STATES)}. Nothing was logged.")
    body = {"by": "qwk lab idea", "study": study, "state": state}
    if note is not None:
        body["note"] = _typed(note, "note", 1000)
    return graph.append(lab, "idea", body)


def cadence(lab: Path, study: str, every_days: int, from_date: str | None = None) -> dict:
    study = _typed(study, "name", 80)
    if not isinstance(every_days, int) or not 1 <= every_days <= 3660:
        raise Refused("Refused: review every 1 to 3660 days. Nothing was logged.")
    try:
        start = dt.date.fromisoformat(from_date) if from_date else utcnow().date()
    except ValueError:
        raise Refused("Refused: the start date is YYYY-MM-DD. Nothing was logged.")
    return graph.append(lab, "cadence", {"by": "qwk lab cadence", "study": study, "every_days": every_days,
                                         "from": start.isoformat()})
