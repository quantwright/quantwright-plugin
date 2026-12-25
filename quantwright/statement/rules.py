# SPDX-License-Identifier: MIT
"""The shared rule files: formats.json says which shape a file is; data-checks.json what a skipped row is
called. Byte-for-byte copies of /check's two files, read the same way as lib/check/parsers/rules.ts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import text as T

_HERE = Path(__file__).parent
FORMATS = json.loads((_HERE / "formats.json").read_text(encoding="utf-8"))
DATA_CHECKS = json.loads((_HERE / "data-checks.json").read_text(encoding="utf-8"))
SHAPES = FORMATS["shapes"]
RULES = DATA_CHECKS["rules"]


def skip_words(rule_id: str):
    for r in RULES:
        if r["id"] == rule_id and r["engine"] == "statement":
            return r.get("skip")
    return None


def _rx(r: str):
    return re.compile(r, re.I | re.A)


def detect_shape(b: bytes):
    """The shape formats.json gives these bytes, or None."""
    hexs = b[:8].hex()
    binary = any(f.get("magic_hex") and hexs.startswith(f["magic_hex"]) for s in SHAPES for f in s["fingerprints"])
    state = {}

    def load():
        if state or binary:
            return
        text = T.decode_bytes(b[:2_000_000])
        lines, _ = T.csv_lines(text)
        state["text"] = text
        state["headers"] = [{T.norm(c) for c in cells} for cells in lines[:40]]
        state["first"] = next((T.js.trim(line) for line in T._LINES.split(text) if T.js.trim(line) != ""), "")

    best, best_score = None, -1
    for shape in SHAPES:
        for f in shape["fingerprints"]:
            conditions = len(f)

            def hit():
                if "magic_hex" in f and not hexs.startswith(f["magic_hex"]):
                    return False
                if "magic_hex" in f:
                    return True
                load()
                if binary:
                    return False
                if "first_line_regex" in f and not _rx(f["first_line_regex"]).search(state["first"]):
                    return False
                if "text_regex_all" in f and not all(_rx(r).search(state["text"]) for r in f["text_regex_all"]):
                    return False
                if "headers_all" in f or "headers_each_any" in f:
                    forbid = shape.get("forbid_headers", [])
                    ok = any(all(w in h for w in f.get("headers_all", [])) and
                             all(any(w in h for w in g) for g in f.get("headers_each_any", [])) and
                             not any(w in h for w in forbid) for h in state["headers"])
                    if not ok:
                        return False
                return True
            score = conditions + len(f.get("headers_all", []))
            if hit() and (best is None or score > best_score):
                best, best_score = shape, score
    return best


def reason_words(counts: dict) -> dict:
    out = {}
    for rid, n in counts.items():
        if n == 0:
            continue
        words = skip_words(rid) or "a rule that was not checked"
        out[words] = out.get(words, 0) + n
    return out
