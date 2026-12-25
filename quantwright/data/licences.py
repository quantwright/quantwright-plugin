# SPDX-License-Identifier: MIT
"""licences.toml: rows, the strictest row and the egress filter."""
from __future__ import annotations

import tomllib
from pathlib import Path

from ..util import Refused

FILE = Path(__file__).with_name("licences.toml")
GUIDANCE = "Guidance, not legal advice. You are responsible for your vendor licence."


def load(path: Path = FILE) -> dict[str, dict]:
    try:
        text = Path(path).read_text(encoding="utf-8")
        doc = tomllib.loads(text)
        if not text.startswith("# " + GUIDANCE):
            raise ValueError("first line is not the guidance line")
        rows = {r["id"]: r for r in doc["row"]}
    except (OSError, KeyError, ValueError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"Not checked: licences.toml {e}. Nothing was sent.")
    return rows


SIM_ROW = {"id": "sim", "vendor": "QuantWright Sim", "context_ok": "yes", "egress": ["any"], "date_read": "n/a",
           "redistribution": "yes", "attribution": "Sim, synthetic, not market data", "status": "ours"}


def row(row_id: str | None) -> dict:
    if row_id == "sim":  # our own synthetic markets: not a vendor row, so not one of the 21
        return SIM_ROW
    rows = load()
    return rows.get(row_id or "unknown", rows["unknown"])


def context_ok(row_id: str | None) -> bool:
    return row(row_id)["context_ok"] == "yes"


def egress_filter(fields: dict, row_ids: list[str]) -> dict:
    """Keep only the fields every dataset's row allows (the strictest row wins). Unknown: code hash and dates.

    `try_count` is the number of versions tried: user activity, not information derived from the vendor's data. Only a row that names it, or lets counts out, passes it."""
    rows = [row(r) for r in (row_ids or ["unknown"])]
    allowed = None
    for r in rows:
        e = set(r["egress"])
        if "counts" in e:  # a row that lets trade counts out lets the number of versions tried out too
            e.add("try_count")
        if "any" in e:
            continue
        allowed = e if allowed is None else allowed & e
    if allowed is None:
        return dict(fields)
    return {k: v for k, v in fields.items() if k in allowed}


# The licence prompt. One question per vendor, pre-filled from the file's fingerprint (the recipe that
# read it), and the answer remembered in the qwk home, so the next file of that vendor isn't asked about again.
ANSWERS_FILE = "licence-answers.json"
PREFILL = {"alphavantage": "alphavantage", "dukascopy": "dukascopy", "sierrachart": "sierrachart",
           "tradestation": "tradestation"}  # recipe -> the row its fingerprint suggests (the user still says yes)


def _answers_path(home: Path | None) -> Path:
    from ..util import qwk_home
    return (home or qwk_home()) / ANSWERS_FILE


def remembered(vendor: str | None, home: Path | None = None) -> str | None:
    import json
    from ..util import qwk_homes
    said = [json.loads(p.read_text(encoding="utf-8")).get(vendor) for h in qwk_homes(home) if vendor and (p := h / ANSWERS_FILE).exists()]
    return next((r for r in said if r in load()), None)


def remember(vendor: str | None, row_id: str, home: Path | None = None) -> None:
    import json
    if not vendor or vendor == "contract":
        return
    p = _answers_path(home)
    doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if doc.get(vendor) != row_id:
        doc[vendor] = row_id
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")


def question(vendor: str | None) -> str:
    """The one question for a file whose source qwk can't settle, pre-filled where the fingerprint suggests a row."""
    guess = PREFILL.get(vendor or "")
    pre = (f" It looks like a {load()[guess]['vendor']} file: if it is, add it again with `--licence {guess}`."
           if guess else " If you know, add it again with `--licence <row>` (rows: `qwk data licences`).")
    keep = f" Your answer is kept for {vendor} files, so this is asked once." if vendor and vendor != "contract" else ""
    return f"licence: unknown. Where did this file come from?{pre}{keep}"
