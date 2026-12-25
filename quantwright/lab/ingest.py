# SPDX-License-Identifier: MIT
"""`qwk graph ingest` (H6): our own MCP tools' results become one `run` event with whitelisted fields only.

It reads the result of QuantWright's tools, and only those: the caller checks the tool name first, and
this module refuses any other tool. Kept: ids, hashes, N, state, dates and the card's figures. Dropped: trade
rows, `exit_type`, per-trade dates and anything in a list of rows. The `research_state` header is cached in
`.quant/state/server.json` for the count line and the band; of its text `lines`, only the count lines are kept.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import graph
from .common import SERVER_STATE, is_qw_tool, iso, read_json, split_tool, utcnow, write_json

_KEEP = re.compile(
    r"^(id|.*_id|.*_hash|hash|n|N|n_.*|tries.*|trials.*|versions?|state|status|mode|grade|verdict|"
    r"created_at|.*_at|date|.*_date|from|to|as_of|symbol|timeframe|label|name|record_url|"
    r"runs_left_today|studies_left_today|hold_out|holdout|seal_date|window|card|figures|summary|research_state|"
    r"groups|group|recent_studies|data_check|replayed_from)$")
_DROP = re.compile(r"(trade|exit_type|fill|bar|price|ohlc|equity|curve|series|entry|exit)", re.I)
_SCALARS = (str, int, float, bool, type(None))


def is_ours(tool_name: str) -> bool:
    return is_qw_tool(tool_name)


_FIGURES = {"card", "figures", "summary"}


def _clean(obj, depth: int = 0, figures: bool = False):
    """Whitelisted keys only; scalars kept, nested objects cleaned; any list of objects (rows) dropped.
    Inside the card (`card`, `figures`, `summary`) every scalar figure is kept, except trade-shaped keys."""
    if depth > 6:
        return None
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            k = str(k)
            if _DROP.search(k) and k not in ("hold_out", "holdout"):
                continue
            if not (figures or _KEEP.match(k)):
                continue
            if isinstance(v, _SCALARS):
                out[k] = v
            elif isinstance(v, dict):
                c = _clean(v, depth + 1, figures or k in _FIGURES)
                if c:
                    out[k] = c
            elif isinstance(v, list):
                if all(isinstance(x, _SCALARS) for x in v):
                    out[k] = v[:50]
                elif k in ("groups", "recent_studies"):
                    out[k] = [c for c in (_clean(x, depth + 1) for x in v if isinstance(x, dict)) if c][:20]
        return out
    return None


def parse_response(resp) -> dict | None:
    """An MCP tool result as Claude Code hands it to a hook: a JSON object, a JSON string, or content blocks."""
    if isinstance(resp, dict):
        if "structuredContent" in resp and isinstance(resp["structuredContent"], dict):
            return resp["structuredContent"]
        if "content" in resp:
            return parse_response(resp["content"])
        return resp
    if isinstance(resp, str):
        try:
            v = json.loads(resp)
        except ValueError:
            return None
        return v if isinstance(v, dict) else None
    if isinstance(resp, list):
        for block in resp:
            if isinstance(block, dict) and block.get("type") == "text":
                v = parse_response(block.get("text", ""))
                if v is not None:
                    return v
    return None


def ingest(lab: Path, tool_name: str, result) -> dict | None:
    """Append one `run` event for a QuantWright tool's result. Returns the event, or None if nothing to keep."""
    if not is_ours(tool_name):
        raise ValueError("ingest takes QuantWright's own tools only")
    graph.flush_ingest_failures(lab)
    data = parse_response(result)
    if data is None:
        return None
    kept = _clean(data) or {}
    rs = kept.pop("research_state", None)
    counted = _count_lines(data.get("research_state"))
    if counted:
        rs = {**(rs or {}), "lines": counted}
    ho = kept.get("hold_out")
    if rs or (isinstance(ho, dict) and ho.get("from") and kept.get("study_id")):
        _save_state(Path(lab), rs, ho if isinstance(ho, dict) and ho.get("from") else None, kept.get("study_id"))
    return graph.append(lab, "run", {"tool": split_tool(tool_name)[1], "result": kept})


def _count_lines(rs) -> list[str]:
    """The server sends research_state as {lines: [text]}. Only its count lines are kept ("<group>, all
    your studies: N tries counted, all time…"); the other lines (study names, runs left) are not."""
    lines = rs.get("lines") if isinstance(rs, dict) else None
    if not isinstance(lines, list):
        return []
    return [x[:300] for x in lines if isinstance(x, str) and graph.COUNTED.search(x)][:50]


def _save_state(lab: Path, rs, hold_out: dict | None, study_id) -> None:
    """The cached header, and the hold-out the server set for a study: `create_study` and a study's
    `get_result` answer `hold_out: {from, to}` at the top level, and the seal guard (H12) reads it from here.
    Each write keeps what the other left."""
    st = read_json(lab / SERVER_STATE, {}) or {}
    if rs:
        st["research_state"], st["updated_at"] = rs, iso(utcnow())  # updated_at dates the header's counts
    if hold_out:
        st["hold_out"] = {**{k: hold_out[k] for k in ("from", "to") if hold_out.get(k)}, "study_id": study_id}
    write_json(lab / SERVER_STATE, st)


def server_state(lab: Path) -> dict:
    return read_json(Path(lab) / SERVER_STATE, {}) or {}
