# SPDX-License-Identifier: MIT
"""The rule-change notice: has the firm changed the rules you registered against?

A registered rule set sends only a hash of the typed rules and the preset's `rule_version` (`<row id>@<date
read>`), so the notice is checked here, by that `rule_version`, against an append-only history of firm-rule versions:
a JSONL file where each line is
`{"firm", "account", "phase", "version", "effective", "source_url", "rules_hash", "changed", "prev_hash", "hash"}`.
`version` is the rule_version, `rules_hash` the SHA-256 of the firm's rule row (the values stay out of the file),
`changed` the names of the fields that differ from the line before for the same firm, account and phase, and `hash` the
SHA-256 of the line's canonical JSON without `hash`, chained through `prev_hash`. An edited, removed or reordered line
breaks the chain and the check refuses. Words are descriptive: what changed and when, never what to do.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .util import Refused, canonical

FIELDS = ("firm", "account", "phase", "version", "effective", "source_url", "rules_hash", "changed")


def rule_hash(rules: dict) -> str:
    return hashlib.sha256(canonical(rules)).hexdigest()


def line_hash(entry: dict) -> str:
    return hashlib.sha256(canonical({k: v for k, v in entry.items() if k != "hash"})).hexdigest()


def changed_fields(old: dict, new: dict) -> list[str]:
    """The names of the rule fields that differ between two rule rows (for the maintainers; no value is written)."""
    return sorted(k for k in set(old) | set(new) if canonical(old.get(k)) != canonical(new.get(k)))


def append(path: Path, entry: dict) -> dict:
    """Append one version (for the history's maintainers and the tests). A line carries exactly FIELDS: a rule value
    never goes in the file, only `rules_hash` (from `rule_hash`) and the changed fields' names."""
    if sorted(entry) != sorted(FIELDS) or not isinstance(entry["changed"], list) \
            or not all(isinstance(c, str) for c in entry["changed"]):
        raise Refused(f"A rule history line carries exactly {', '.join(FIELDS)} (changed: field names). "
                      "Nothing was written.")
    lines = read(path) if Path(path).exists() else []
    e = dict(entry, prev_hash=lines[-1]["hash"] if lines else None)
    e["hash"] = line_hash(e)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, sort_keys=True) + "\n")
    return e


def read(path: Path) -> list[dict]:
    out, prev = [], None
    for i, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            e = json.loads(raw)
        except json.JSONDecodeError:
            raise Refused(f"The rule history's line {i} isn't JSON. Nothing was checked.")
        if not isinstance(e, dict):
            raise Refused(f"The rule history's line {i} isn't JSON. Nothing was checked.")
        if e.get("prev_hash") != prev or e.get("hash") != line_hash(e):
            raise Refused(f"The rule history was changed at line {i} (it is append-only). Nothing was checked.")
        prev = e["hash"]
        out.append(e)
    return out


def notice(history: list[dict], rule_version: str) -> dict:
    """What changed since the registered rule_version, by field name and date; the values are on the firm's page."""
    rule_version = rule_version.strip()
    mine = next((e for e in history if e.get("version") == rule_version), None)
    if mine is None:
        return {"status": "unknown",
                "text": f"Your registered rules' version ({rule_version}) is not in the history. Not checked."}
    key = (mine["firm"], mine["account"], mine["phase"])
    rows = sorted((e for e in history if (e["firm"], e["account"], e["phase"]) == key), key=lambda e: e["effective"])
    changed = sorted({c for e in rows[rows.index(mine) + 1:] for c in e["changed"]})
    if not changed:
        return {"status": "same", "text": f"{mine['firm']}'s {mine['account']} {mine['phase']} rules are the version you "
                                          f"registered ({rule_version}): no change since {mine['effective']}."}
    last = rows[-1]
    # `effective` is the day the rules were read, not the day the firm changed them: "by". Each field gets the day of
    # its own latest change; fields sharing a day are grouped, days oldest first.
    day = {f: e["effective"] for e in rows[rows.index(mine) + 1:] for f in e["changed"]}
    said = "; ".join(f"{', '.join(f for f in changed if day[f] == d)} changed by {d}" for d in sorted(set(day.values())))
    return {"status": "changed", "changed": changed,
            "text": f"{said}; see the firm's rules page ({last['source_url']})."}
