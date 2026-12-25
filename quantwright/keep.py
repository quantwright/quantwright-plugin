# SPDX-License-Identifier: MIT
"""`qwk keep`, the fallback: only the user's own typed note.

There is no version that keeps TradingView results (TradingView's terms, §27.3): this one takes a short note
you type, checks it against a fixed schema, refuses TradingView rows or anything shaped like a pasted
table, and appends it to `.quant/notes.jsonl` with `source = "your note"`.
"""
from __future__ import annotations

import json
import re

from .util import Refused, canonical, iso, lab_dir, sha256_hex, shown, utcnow

SCHEMA = {"note": str, "study": str, "tags": list}
MAX_NOTE = 2000
# The refusal is for TradingView output: its words and trade rows, and a Strategy Tester metric WITH its value
# ("Profit Factor: 1.8"). A metric's name in the user's own rule ("profit factor above 1.5") is their words: a
# rule the user wrote is always saved.
_TV = re.compile(r"(?i)\btrading\s*view\b|\btrade\s*#|\b(entry|exit)\s+(long|short)\b|\bstrategy tester\b|"
                 r"\b(profit factor|net profit|max(imum)? (equity )?(run-?up|drawdown))\b\s*[:=]?\s*[-+$]?\d")


def _tabular(note: str) -> bool:
    rows = [l for l in note.splitlines() if len(re.findall(r"-?\d+(?:\.\d+)?", l)) >= 4]
    return len(rows) >= 3


def keep(fields: dict, lab=None) -> str:
    extra = set(fields) - set(SCHEMA)
    if extra:
        raise Refused(f"Refused: {', '.join(sorted(extra))} isn't a field of a kept note (note, study, tags). "
                      "Nothing was kept.")
    for k, t in SCHEMA.items():
        if k in fields and not isinstance(fields[k], t):
            raise Refused(f"Refused: {k} must be {t.__name__}. Nothing was kept.")
    note = str(fields.get("note", "")).strip()
    if not note:
        raise Refused("Refused: type the note you want kept. Nothing was kept.")
    if len(note) > MAX_NOTE:
        raise Refused(f"Refused: a kept note is at most {MAX_NOTE} characters. Nothing was kept.")
    tags = fields.get("tags", [])
    if len(tags) > 5 or not all(isinstance(t, str) and re.fullmatch(r"[\w-]{1,24}", t) for t in tags):
        raise Refused("Refused: tags are up to 5 short words. Nothing was kept.")
    if _TV.search(note) or _tabular(note):
        raise Refused("Refused: this looks like TradingView output or a pasted table. Only your own typed note is "
                      "kept. The kit is built to keep TradingView's results out of saved files (our rule; TradingView's "
                      "terms bar storing them systematically, §27.3). Nothing was kept.")
    p = lab_dir(lab) / "notes.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    body = {"v": 1, "source": "your note", "study": fields.get("study", "default"), "tags": tags, "note": note,
            "at": iso(utcnow())}
    body["hash"] = sha256_hex(canonical(body))
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(body, sort_keys=True) + "\n")
    return f"Kept your note in {shown(p)} ({len(note)} characters)."
