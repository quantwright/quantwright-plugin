# SPDX-License-Identifier: MIT
"""Kit errata: `errata.json`, OSV-like, and which of this lab's cards it touches.

The file is `{"as_of": "YYYY-MM-DD", "errata": [...]}`. One entry: `id`, `affected_versions` (kit versions),
`affected_functions`, `fixed_version`, `summary`. A card is a run `qwk record` logged; its event carries the
`kit_version` that made it.

It ships inside the package (`quantwright/errata.json`), so every install has a copy. The same file is served at
/kit/errata.json: `qwk doctor` reads that when it can, and otherwise the packaged copy, saying "errata as of <date>,
offline". A hook reads the packaged copy only (no network in a hook). "Couldn't check errata (offline)" is for a
file that can't be read.
"""
from __future__ import annotations

import http.client
import json
import urllib.request
from pathlib import Path

from . import records

PATH = Path(__file__).resolve().parent / "errata.json"
URL = "https://quantwright.com/kit/errata.json"
OFFLINE = "Couldn't check errata (offline)"
KEYS = ("id", "affected_versions", "affected_functions", "fixed_version", "summary")


def parse(doc) -> tuple[str | None, list[dict]]:
    """(as_of, errata) from a parsed file. A bare list (the old shape) has no date. Raises ValueError if the shape is wrong."""
    as_of = None
    if isinstance(doc, dict):
        as_of, doc = doc.get("as_of"), doc.get("errata")
        if not isinstance(as_of, str):
            raise ValueError("errata.json has no as_of date")
    if not isinstance(doc, list):
        raise ValueError("errata.json has no list of errata")
    for e in doc:
        if not isinstance(e, dict) or any(k not in e for k in KEYS):
            raise ValueError("an erratum is missing a field")
    return as_of, doc


def load_doc(path: Path | None = None) -> tuple[str | None, list[dict]]:
    """The packaged file: (as_of, errata). Raises OSError or ValueError if it can't be read or isn't the right shape."""
    return parse(json.loads((path or PATH).read_text(encoding="utf-8")))


def load(path: Path | None = None) -> list[dict]:
    """The packaged errata list."""
    return load_doc(path)[1]


def fetch_online(url: str = URL, timeout: float = 3) -> tuple[str | None, list[dict]]:
    """The served file, with a short timeout. Raises OSError (the network) or ValueError (the shape)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:  # noqa: S310 (a fixed https URL)
            return parse(json.loads(r.read().decode("utf-8")))
    except http.client.HTTPException as e:  # the answer was cut off
        raise OSError(str(e)) from None


def latest(fetch=None, packaged=None) -> tuple[str | None, list[dict], bool]:
    """(as_of, errata, online): the served file if it can be read, else the packaged one. Raises only if both fail."""
    try:
        as_of, errata = (fetch or fetch_online)()
        return as_of, errata, True
    except (OSError, ValueError):
        as_of, errata = (packaged or load_doc)()
        return as_of, errata, False


def affecting(lab, source=None) -> list[tuple[dict, int]]:
    """(erratum, number of this lab's cards it affects) for each erratum that affects at least one."""
    errata = (source or load)()
    made = [e.get("kit_version") for e in records.read(lab) if e.get("kind") == "version"]
    out = []
    for er in errata:
        n = sum(1 for v in made if v in er["affected_versions"])
        if n:
            out.append((er, n))
    return out


def line(er: dict, n: int) -> str:
    return f"Erratum {er['id']} affects {n} of your cards: {er['summary'].rstrip('.')}"


def lines(lab, source=None) -> list[str]:
    """The lines doctor and H8 show: one per erratum, or the offline line. Never raises."""
    try:
        return [f"{line(er, n)}. Re-run them with `qwk rerun`." for er, n in affecting(lab, source)]
    except (OSError, ValueError):
        return [OFFLINE]
