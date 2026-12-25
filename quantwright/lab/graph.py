# SPDX-License-Identifier: MIT
"""The research graph core: `research/graph/events.jsonl`, its chain check and the
count line.

Every line is one event in canonical JSON (sorted keys, no spaces) with `schema`, `kit_version`, `seq`,
`prev_hash`, `ts`, `type` and `hash`, and `prev_hash` is the previous line's `hash`. Lines are only ever
appended; a schema change is an appended `migration` event, and old lines are never rewritten.

Schema 2 (salted lines): each line carries a random `line_salt`, and `hash`
is H(line_salt || the canonical JSON without `hash` and `line_salt`). Schema 1 lines keep their own rule: `hash` is the
SHA-256 of the canonical JSON without `hash`. A v1 log gets one `migration` line before its first schema 2 line;
its old lines stay byte-identical and verify as v1. A changed byte anywhere in a line makes that line's own
check fail, so verify names the line that changed.

`erase` replaces one line with a tombstone: its `schema`, `seq`, `prev_hash`, `hash` and `erased` (the date),
with no content and no salt. The chain verifies across it. An erased line still counts as one try in N wherever
N is read, whatever it was, because what it was is gone (`erased_count`, `version_keys`).

Kept TradingView lines (`source: tradingview`) stay out of the count line and every reader the kit offers;
only their number is ever shown.

Local counts are self-reported. The agent can skip the hooks or the library; only the server's count is one others can rely on.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
from pathlib import Path

from .common import (EVENTS, KIT_VERSION, SERVER_STATE, canonical, iso, locked, parse_iso, read_json,
                     sha256_hex, utcnow)

SCHEMA = 2  # salted lines; schema 1 lines still verify as v1
TOMBSTONE_KEYS = {"schema", "seq", "prev_hash", "hash", "erased"}
TYPES = {"run", "version", "register", "holdout_spend", "freeze", "import", "keep", "approval",
         "ingest_failed", "migration", "retire", "idea", "cadence"}  # the last three count nothing (ideas.py)
GENESIS = "0" * 64
EMPTY_TEXT = "No tries logged in this folder yet."
DISK_FULL = ("Couldn't write the local log (disk full). If this run ran on our server, it is still counted "
             "there.")


class LogError(Exception):
    def __init__(self, text: str):
        super().__init__(text)
        self.text = text


def events_path(lab: Path) -> Path:
    return Path(lab) / EVENTS


def _hash(ev: dict) -> str | None:
    """A line's own hash: schema 1 is H(canonical content); schema 2 and later is H(salt || canonical content)."""
    if ev.get("schema") == 1:
        return sha256_hex(canonical({k: v for k, v in ev.items() if k != "hash"}))
    salt = ev.get("line_salt")
    if not isinstance(salt, str) or not salt:
        return None
    return sha256_hex(salt + canonical({k: v for k, v in ev.items() if k not in ("hash", "line_salt")}))


def is_erased(ev: dict) -> bool:
    return "erased" in ev


def _tombstone_ok(ev: dict) -> bool:
    return (set(ev) == TOMBSTONE_KEYS and isinstance(ev["hash"], str)
            and re.fullmatch(r"[0-9a-f]{64}", ev["hash"]) is not None and isinstance(ev["erased"], str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", ev["erased"]) is not None)


def _last_line(path: Path) -> str | None:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            if end == 0:
                return None
            pos, buf = end, b""
            while pos > 0:
                step = min(4096, pos)
                pos -= step
                f.seek(pos)
                buf = f.read(step) + buf
                stripped = buf.rstrip(b"\n")
                if b"\n" in stripped:
                    return stripped.rsplit(b"\n", 1)[1].decode("utf-8")
            return buf.rstrip(b"\n").decode("utf-8") or None
    except FileNotFoundError:
        return None


def append(lab: Path, type_: str, payload: dict | None = None, now=None) -> dict:
    """Append one event and return it. Raises LogError with the user's text if it can't be written."""
    if type_ not in TYPES:
        raise ValueError(f"unknown event type {type_!r}")
    path = events_path(lab)
    payload = dict(payload or {})
    try:
        with locked(path):
            last = _last_line(path)
            prev = json.loads(last) if last else None
            old = prev.get("schema") if prev else SCHEMA
            if type_ == "migration":
                payload.setdefault("from_schema", old)
            elif isinstance(old, int) and old < SCHEMA:  # a v1 log: one migration line before its first v2 line
                prev = _write(path, prev, "migration", {"from_schema": old, "to_schema": SCHEMA,
                                                        "note": "salted lines from here"}, now)
            return _write(path, prev, type_, payload, now)
    except OSError as e:
        if getattr(e, "errno", None) == 28:  # ENOSPC
            raise LogError(DISK_FULL)
        raise LogError(f"Couldn't write the local log ({e.strerror or e}). If this run ran on our server, it is "
                       "still counted there.")


def _write(path: Path, prev: dict | None, type_: str, payload: dict, now) -> dict:
    ev = dict(payload)
    ev.update({"schema": SCHEMA, "kit_version": KIT_VERSION,
               "seq": (prev["seq"] + 1) if prev else 1,
               "prev_hash": prev["hash"] if prev else GENESIS,
               "ts": iso(now or utcnow()), "type": type_, "line_salt": secrets.token_hex(16)})
    ev["hash"] = _hash(ev)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(canonical(ev) + "\n")
    return ev


def read(lab: Path, include_tradingview: bool = False, include_erased: bool = False) -> list[dict]:
    """Every event that parses, in order. Kept TradingView lines are left out unless asked for by name, and erased
    lines (tombstones, with nothing left to read) unless asked for."""
    out = []
    try:
        text = events_path(lab).read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if not include_tradingview and ev.get("source") == "tradingview":
            continue
        if not include_erased and is_erased(ev):
            continue
        out.append(ev)
    return out


# Lines cut from the end, or a log rewritten with its chain recomputed, verify like a shorter log.
SHORTENED = "a shortened or rewritten log can't be told from one never written (self-reported, not a server count)."


def intact_text(n: int, of_them: str = "") -> str:
    return f"No edit found in the {n} lines here{of_them}; {SHORTENED}"


def verify(lab: Path) -> tuple[int, list[str]]:
    """(exit code, lines to print). Exit 0 intact, 1 changed. Warnings for lines a newer kit wrote."""
    path = events_path(lab)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return 0, [EMPTY_TEXT]
    warnings, prev_hash, last_ok_ts = [], GENESIS, None
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for i, b in enumerate(lines, 1):
        problem = None
        try:
            ev = json.loads(b.decode("utf-8"))
            if not isinstance(ev, dict):
                raise ValueError
        except ValueError:
            ev, problem = None, "unreadable"
        if ev is not None:
            if canonical(ev).encode("utf-8") != b:
                problem = "hash mismatch"
            elif is_erased(ev) and not _tombstone_ok(ev):
                problem = "hash mismatch"
            elif not is_erased(ev) and _hash(ev) != ev.get("hash"):
                problem = "hash mismatch"
            elif ev.get("prev_hash") != prev_hash:
                problem = "chain broken"
            elif ev.get("seq") != i:
                problem = "line out of order"
        if problem:
            since = parse_iso(last_ok_ts).date().isoformat() if last_ok_ts else "the first line"
            return 1, [f"Your local log changed at line {i} ({problem}). Server count unaffected; your local "
                       f"count is shown as 'changed since {since}'."] + warnings
        if isinstance(ev.get("schema"), int) and ev["schema"] > SCHEMA:
            warnings.append(f"Line {i} was made by a newer kit (schema {ev['schema']}); its unknown fields "
                            "were ignored.")
        prev_hash, last_ok_ts = ev["hash"], ev.get("ts") or last_ok_ts
    if not lines:
        return 0, [EMPTY_TEXT]
    return 0, [intact_text(len(lines))] + warnings


def tries(lab: Path) -> int:
    """The tries logged on this machine: a run that tried several settings itself counts each (`tries` in its results)."""
    return sum(version_tries(lab).values())


def version_keys(lab: Path) -> set[str]:
    return set(version_tries(lab))


def version_tries(lab: Path) -> dict[str, int]:
    """The tries logged on this machine, from the graph only. A try is a run whose result came back:
    `qwk record` versions as the study's own count has them (records.tries_of; `qwk run` logs only a run that
    finished), and hook-written runs by code hash (H9 logs a TradingView call that returned; a failed call logs
    nothing). H10's edits ("edited, not run") are not tries. Each erased line is one more, whatever it was: its
    content is gone, and erasing never lowers N. The count line, the band, the version budget and H1 all read this."""
    from .. import records
    evs = [ev for ev in read(lab) if ev.get("type") == "version" and ev.get("route") != "edit"]
    out = {f"x:{ev['hash']}": 1 for ev in read(lab, include_tradingview=True, include_erased=True) if is_erased(ev)}
    out.update({"h:" + str(ev.get("content_hash") or ev.get("code_hash") or ev.get("hash")): 1
                for ev in evs if ev.get("by") != records.BY})
    out.update({f"r:{study}:{key}": n for (study, key), n in records.tries_of(evs).items()})
    return out


COUNTED = re.compile(r"\b(\d+) (?:try|tries) counted\b")  # a research_state line: "Nasdaq-100, all your studies: 16 tries counted, all time…"
NOT_READ = "the server's count isn't read here (each QuantWright result carries it in research_state)"


def server_n(lab: Path) -> int | None:
    """The server's count from the cached `research_state` header (H6), or None if never cached. The server sends the
    header as text lines, one per group: their "N tries counted" figures are summed."""
    st = read_json(Path(lab) / SERVER_STATE, {}) or {}
    rs = st.get("research_state") or {}
    for k in ("n", "N", "tries", "trials"):
        if isinstance(rs.get(k), int):
            return rs[k]
    groups = rs.get("groups")
    if isinstance(groups, list):
        ns = [g.get("n") for g in groups if isinstance(g, dict) and isinstance(g.get("n"), int)]
        if ns:
            return sum(ns)
    lines = rs.get("lines")
    if isinstance(lines, list):
        ns = [int(m.group(1)) for x in lines if isinstance(x, str) for m in [COUNTED.search(x)] if m]
        if ns:
            return sum(ns)
    return None


def erased_count(lab: Path) -> int:
    """Erased lines (tombstones). Each one still counts as one try in N."""
    return sum(1 for e in read(lab, include_tradingview=True, include_erased=True) if is_erased(e))


def kept_tradingview_count(lab: Path) -> int:
    return sum(1 for e in read(lab, include_tradingview=True) if e.get("source") == "tradingview")


def missed_ingests(lab: Path) -> int:
    return sum(1 for e in read(lab) if e.get("type") == "ingest_failed")


def count_line(lab: Path) -> str:
    """"N tries: X counted on our servers (all time), Y logged on your machine" (the count says its scope)."""
    x, y = server_n(lab), tries(lab)
    if x is None and y == 0 and not events_path(lab).exists():
        return EMPTY_TEXT
    code, msg = verify(lab)
    since = re.search(r"changed since ([^']+)'", msg[0]) if code else None
    ys = f"{y} logged on your machine" + (f" (changed since {since.group(1)})" if since else "")
    xs = f"{x} counted on our servers (all time)" if x is not None else NOT_READ
    return f"N tries: {xs}, {ys}"


def migrate(lab: Path, to_schema: int, note: str = "") -> dict:
    """Record a schema change as an appended event (`from_schema` is the log's last line's). Old lines stay
    byte-identical."""
    return append(lab, "migration", {"to_schema": int(to_schema), "note": note})


ERASE_BROKEN = "Your local log doesn't verify, so nothing was erased. Run `qwk graph verify` to see the line."
ERASE_NO_LINE = "There is no line {seq} in this folder's local log. Nothing was erased."
ERASE_ALREADY = "Line {seq} is already erased. Nothing was changed."
ERASE_LOOK = "Line {seq} is a look at hidden data. A look at hidden data can't be erased; it keeps the hold-out honest. Nothing was erased."


def is_look(ev: dict) -> bool:
    """A line that records a look at hidden data, which the look and hold-out counts read: a `holdout_spend` event,
    any `holdout_look` record (sim.py, card.py, forwardcheck.hidden_years_looks) and a forward-check `keep` look
    (forwardcheck.forward_looks). These can't be erased: a look can't be taken back."""
    return (ev.get("type") == "holdout_spend" or ev.get("kind") in ("holdout_look", "forward_look")
            or (ev.get("type") == "keep" and ev.get("by") == "qwk forward-check"))


def erase(lab: Path, seq: int, now=None) -> dict:
    """Replace line `seq` with its tombstone and return the tombstone. Every other line stays byte-identical. The
    content and salt are gone from this file; copies made before (git history, backups) keep their own.
    Raises LogError on a log that doesn't verify, a missing line, an erased one or a look at hidden data."""
    path = events_path(lab)
    try:
        with locked(path):
            if verify(lab)[0] != 0:
                raise LogError(ERASE_BROKEN)
            try:
                lines = path.read_bytes().split(b"\n")
            except FileNotFoundError:
                lines = [b""]
            if lines and lines[-1] == b"":
                lines.pop()
            if isinstance(seq, bool) or not isinstance(seq, int) or not 1 <= seq <= len(lines):
                raise LogError(ERASE_NO_LINE.format(seq=seq))
            ev = json.loads(lines[seq - 1].decode("utf-8"))
            if is_erased(ev):
                raise LogError(ERASE_ALREADY.format(seq=seq))
            if is_look(ev):
                raise LogError(ERASE_LOOK.format(seq=seq))
            tomb = {"schema": ev["schema"], "seq": ev["seq"], "prev_hash": ev["prev_hash"], "hash": ev["hash"],
                    "erased": (now or utcnow()).astimezone(dt.timezone.utc).date().isoformat()}
            lines[seq - 1] = canonical(tomb).encode("utf-8")
            tmp = path.with_name(path.name + ".erase")
            with open(tmp, "wb") as f:
                f.write(b"\n".join(lines) + b"\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return tomb
    except OSError as e:
        raise LogError(f"Couldn't write the local log ({e.strerror or e}). Nothing was erased.")


def pending_ingest_failure(lab: Path) -> Path:
    return Path(lab) / ".quant" / "state" / "ingest-failed.json"


def note_ingest_failure(lab: Path, reason: str) -> None:
    """Remember a failed ingest without touching the log; the next ingest appends `ingest_failed`."""
    try:
        p = pending_ingest_failure(lab)
        with locked(p):
            n = (read_json(p, {}) or {}).get("n", 0) + 1
            p.write_text(json.dumps({"n": n, "reason": reason[:200], "at": iso(utcnow())}), encoding="utf-8")
    except OSError:
        pass


def flush_ingest_failures(lab: Path) -> None:
    p = pending_ingest_failure(lab)
    if not p.is_file():
        return
    with locked(p):
        st = read_json(p, None)
        if st:
            for _ in range(int(st.get("n", 1))):
                append(lab, "ingest_failed", {"reason": str(st.get("reason", ""))[:200]})
            p.unlink()
