# SPDX-License-Identifier: MIT
"""The local catalogue and the content hash.

`data_root` is a Merkle root over one leaf per UTC month. A leaf is SHA-256 over a canonical encoding
(`qw-leaf-v1`): every value as int64 fixed point at 1e-9, little-endian, column by column in a fixed order,
rows sorted by time. It doesn't depend on the file format the data arrived in, or on any library's
version, so CSV, Parquet and a re-delimited CSV of the same bars give one root.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .. import __version__
from ..util import Refused, canonical, file_sha256, iso, one_line, qwk_home, qwk_homes, say_once, shown, sha256_hex, utcnow

LEAF_TAG = b"qw-leaf-v1\n"
COLUMNS = ("open", "high", "low", "close", "volume", "oi")


def fixed(x: np.ndarray) -> np.ndarray:
    return np.round(np.asarray(x, dtype=np.float64) * 1e9).astype("<i8")


def _time_key(a: dict) -> np.ndarray:
    if "ts" in a:
        return np.asarray(a["ts"], dtype="<i8")
    return a["session_date"].astype("datetime64[D]").astype("<i8") * 86400 * 10**9


def _months(key_ns: np.ndarray) -> np.ndarray:
    return (key_ns // 10**9).astype("datetime64[s]").astype("datetime64[M]").astype(str)


def leaves(a: dict, symbol: str, extra: dict | None = None) -> dict[str, str]:
    key = _time_key(a)
    order = np.argsort(key, kind="stable")
    key = key[order]
    months = _months(key)
    out = {}
    for m in np.unique(months):
        sel = months == m
        h = hashlib.sha256(LEAF_TAG + symbol.encode() + b"\n")
        h.update(key[sel].tobytes())
        for c in COLUMNS:
            if c in a:
                h.update(c.encode() + b"\n" + fixed(np.asarray(a[c])[order][sel]).tobytes())
        out[str(m)] = h.hexdigest()
    if extra:  # e.g. the roll schedule: a changed roll rule is a new version
        out["meta"] = sha256_hex(canonical(extra))
    return out


def merkle_root(leaf_hashes: dict[str, str]) -> str:
    level = [hashlib.sha256(b"\x00" + k.encode() + bytes.fromhex(v)).digest() for k, v in sorted(leaf_hashes.items())]
    if not level:
        return sha256_hex(b"")
    while len(level) > 1:
        nxt = [hashlib.sha256(b"\x01" + level[i] + level[i + 1]).digest() for i in range(0, len(level) - 1, 2)]
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    return level[0].hex()


def data_root(a: dict, symbol: str, extra: dict | None = None) -> tuple[str, dict[str, str]]:
    lv = leaves(a, symbol, extra)
    return merkle_root(lv), lv


def ds_id(symbol: str, bar: str, source: str) -> str:
    return "ds_" + sha256_hex(f"{symbol}|{bar}|{source}".encode())[:8]


def _dir(home: Path | None) -> Path:
    return (home or qwk_home()) / "datasets"


def ids(home=None) -> list[str]:
    """The datasets of the catalogue, from every folder qwk reads (util.qwk_homes)."""
    return sorted({p.name for h in qwk_homes(home) for p in (h / "datasets").glob("ds_*")})


def _stored(ds: str, home=None) -> list[tuple[dict, Path]]:
    """[(manifest, its folder)], the oldest version first. One saved in two folders is there once. Two datasets saved apart
    under one number are both there, the one in the folder qwk writes to last, which is the one a number means."""
    out: dict[tuple, tuple[dict, Path]] = {}
    for h in qwk_homes(home):
        for p in (h / "datasets" / ds).glob("v*/manifest.json"):
            m = json.loads(p.read_text(encoding="utf-8"))
            out.setdefault((int(p.parent.name[1:]), m["data_root"]), (m, p.parent))
    return sorted(reversed(out.values()), key=lambda x: int(x[1].name[1:]))


def _raw_shas(m: dict) -> list[str]:
    """The raw files a dataset was made from."""
    runs = [m.get("recipe_run"), m.get("converter"), *((m.get("folder_run") or {}).get("files") or [])]
    return [r.get("raw_sha256") or r.get("sha256") for r in runs if r]


def made_from(raw: str, home=None) -> list[tuple[dict, Path]]:
    """[(manifest, its folder)] of every dataset made from the raw file with this sha256."""
    return [x for ds in ids(home) for x in _stored(ds, home) if raw in _raw_shas(x[0])]


def _version(ds: str, version: int, home=None, root: str | None = None, raw: str | None = None) -> tuple[dict, Path] | None:
    """The dataset with this content (`root`, its data_root), whatever its number. Without one, the one with this number: of two, the
    one made from the raw file `raw`, else the one in the first folder, which is then said."""
    held = _stored(ds, home)
    if root:
        return next((x for x in reversed(held) if x[0]["data_root"] == root), None)
    same = [x for x in held if x[1].name == f"v{version}"]
    if len(same) > 1 and raw and (made := [x for x in same if raw in _raw_shas(x[0])]):
        same = made
    if len({x[0]["data_root"] for x in same}) > 1:
        say_once(f"qwk: {one_line(ds)} v{version} is two datasets: {shown(same[-1][1])} is used, not {shown(same[0][1])}.")
    return same[-1] if same else None


def bars_path(ds: str, version: int, home=None, root: str | None = None, raw: str | None = None) -> Path:
    got = _version(ds, version, home, root, raw)
    return (got[1] if got else qwk_homes(home)[0] / "datasets" / ds / f"v{version}") / "bars.parquet"


def versions(ds: str, home=None) -> list[dict]:
    return [m for m, _ in _stored(ds, home)]


def keep_table(made: Path, sc: dict, facts: dict, converter: Path | None, home: Path | None = None) -> dict:
    """Keep a checked table that isn't bars (yields, CPI, COT, facts, a chain) as it was written, with its sidecar, drop log and
    converter, in tables/. `qwk data ls` and the bars' commands don't read it. The same table again is a no-op, except for a licence said now."""
    data = made / sc["data"]
    sha = file_sha256(data)
    name = "-".join([sc["kind"], re.sub(r"[^a-z0-9]+", "-", str(sc["source"]).lower()).strip("-")[:40] or "table", sha[:12]])
    d = (home or qwk_home()) / "tables" / name
    old = json.loads(m.read_text(encoding="utf-8")) if (m := d / "manifest.json").is_file() else None
    if old and "licence_set_by" not in facts:
        facts = {**facts, **{k: old[k] for k in ("licence_row", "licence_set_by") if k in old}}
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"table{data.suffix}"
    shutil.copyfile(data, dest)
    shutil.copyfile(made / "dataset.toml", d / "dataset.toml")
    if (drops := made / sc.get("drops", "drops.jsonl")).is_file():
        shutil.copyfile(drops, d / "drops.jsonl")
    if converter:
        shutil.copyfile(converter, d / "converter.py")
    manifest = {"kind": sc["kind"], "source": sc["source"], "retrieved_at": str(sc["retrieved_at"]), "data_sha256": sha, "ignored": sc["_ignored"], **facts}
    (d / "manifest.json").write_text(json.dumps({**manifest, "created_at": iso(utcnow()), "qwk_version": __version__}, indent=1, sort_keys=True), encoding="utf-8")
    return {**manifest, "created": not old, "path": str(dest)}


def store(a: dict, manifest: dict, home: Path | None = None) -> tuple[str, int, bool]:
    """Write a verified dataset. Returns (ds_id, version, created). Same data_root: a no-op, unless its number means another
    dataset here (_stored)."""
    ds = manifest["ds_id"]
    old = versions(ds, home)
    means = {m["version"]: m["data_root"] for m in old}  # of two with one number, the last is the one the number means
    for m in old:
        if m["data_root"] == manifest["data_root"] == means[m["version"]]:
            return ds, m["version"], False
    v = max((m["version"] for m in old), default=0) + 1
    d = _dir(home) / ds / f"v{v}"
    d.mkdir(parents=True, exist_ok=False)
    cols = {}
    if "ts" in a:
        cols["ts"] = pa.array(np.asarray(a["ts"], dtype=np.int64))
    else:
        cols["session_date"] = pa.array(a["session_date"].astype("datetime64[D]"))
    for c in COLUMNS:
        if c in a:
            cols[c] = pa.array(np.asarray(a[c], dtype=np.float64))
    table = pa.table(cols).replace_schema_metadata({"ds_id": ds, "version": str(v), "data_root": manifest["data_root"]})
    pq.write_table(table, d / "bars.parquet")
    manifest = dict(manifest, version=v, created_at=iso(utcnow()), qwk_version=__version__)
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    return ds, v, True


def restate(ds: str, version: int, root: str, facts: dict, home=None) -> None:
    """Keep what was said about a stored dataset's file when it is added again (its licence row, its currency). The bars don't change."""
    m, d = _version(ds, version, home, root)
    if all(m.get(k) == v for k, v in facts.items()):
        return
    m = {k: v for k, v in m.items() if not (k == "licence_remembered" and "licence_row" in facts)}
    try:
        (d / "manifest.json").write_text(json.dumps({**m, **facts}, indent=1, sort_keys=True), encoding="utf-8")
    except OSError as e:
        raise Refused(f"{ds} is in the catalogue, but {', '.join(facts)} couldn't be written there ({e.strerror}). Nothing was changed.")


def remove(ds: str, home: Path | None = None) -> None:
    """`qwk data rm`: the dataset's catalogue folder (every version) goes; `raw/` is not touched."""
    import shutil
    held = [h / "datasets" / ds for h in qwk_homes(home)]
    held = [d for d in held if ds.startswith("ds_") and Path(ds).name == ds and d.is_dir()]
    if not held:
        raise Refused(f"No dataset {ds} in the catalogue. Nothing was removed.")
    shut = [d for d in held if not os.access(d.parent, os.W_OK)]
    if shut:
        raise Refused(f"{ds} is in {shown(shut[0].parent)}, which can't be written here (a sandbox?). Remove it from your own terminal. "
                      "Nothing was removed.")
    for d in held:
        shutil.rmtree(d)


def load(ds: str, version: int | None = None, home: Path | None = None, root: str | None = None) -> tuple[dict, dict]:
    """(bars, manifest) of a version, the last one when none is named; with `root`, of the data with that content."""
    vs = versions(ds, home)
    if not vs:
        raise Refused(f"No dataset {ds} in the catalogue.")
    got = _version(ds, vs[-1]["version"] if version is None else version, home, root)
    if got is None and root:
        raise Refused(f"No version of dataset {ds} here holds the data that was meant (data_root {one_line(root, 12)}).")
    if got is None:
        raise Refused(f"Dataset {ds} has no version {version}.")
    m, d = got
    return _read(d), m


def _read(d: Path) -> dict:
    t = pq.read_table(d / "bars.parquet")
    a = {c: np.asarray(t.column(c).to_numpy(zero_copy_only=False)) for c in t.column_names}
    if "session_date" in a:
        a["session_date"] = a["session_date"].astype("datetime64[D]")
    return a


def verify_stored(ds: str, home: Path | None = None) -> list[str]:
    """`qwk data verify`: re-hash every version; name each drifted leaf month."""
    out = []
    for m, d in _stored(ds, home):
        _, lv = data_root(_read(d), m["symbol"], m.get("root_extra"))
        for k in sorted(set(lv) | set(m["leaves"])):
            if lv.get(k) != m["leaves"].get(k):
                out.append(f"{ds} v{m['version']}: leaf {k} drifted")
    return out


def month_of(ns: int) -> str:
    return dt.datetime.fromtimestamp(ns // 10**9, dt.timezone.utc).strftime("%Y-%m")


def symbols(home: Path | None = None) -> set[str]:
    """The symbols of every dataset in the catalogue (latest versions)."""
    out = set()
    for ds in ids(home):
        vs = versions(ds, home)
        if vs:
            out.add(str(vs[-1]["symbol"]).upper())
    return out


def universe_check(members_csv: Path, have: set[str], start: str | None = None, end: str | None = None) -> dict:
    """Survivorship. `members_csv` is the user's own membership list (symbol, start, end; an empty end
    means still a member). Members of the window whose end date has passed and who have no data are the names a study
    on survivors leaves out. Exit 1 when any is missing, 0 when none, 2 when the list has no end dates to tell."""
    import csv
    import datetime as dt
    try:
        with open(members_csv, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
    except OSError as e:
        raise Refused(f"Not checked: couldn't read {members_csv} ({e.strerror}). Nothing was checked.")
    if not rows or "symbol" not in {k.strip().lower() for k in rows[0] if k}:
        raise Refused("Not checked: the membership list needs a `symbol` column (and `start`, `end` dates). Nothing "
                      "was checked.")

    def day(s, what):
        s = (s or "").strip()
        if not s:
            return None
        try:
            return dt.date.fromisoformat(s)
        except ValueError:
            raise Refused(f"Not checked: {what} {s!r} isn't a YYYY-MM-DD date. Nothing was checked.")
    lo, hi = day(start, "--from"), day(end, "--to")
    members = []
    for r in rows:
        r = {(k or "").strip().lower(): v for k, v in r.items()}
        sym = (r.get("symbol") or "").strip().upper()
        if not sym:
            continue
        s, e = day(r.get("start"), "start"), day(r.get("end"), "end")
        if (hi and s and s > hi) or (lo and e and e < lo):
            continue  # not a member inside the window
        members.append({"symbol": sym, "start": s and s.isoformat(), "end": e and e.isoformat()})
    have = {h.upper() for h in have}
    left = [m for m in members if m["end"]]
    missing_left = [m for m in left if m["symbol"] not in have]
    missing_listed = [m["symbol"] for m in members if not m["end"] and m["symbol"] not in have]
    code = 1 if missing_left else 2 if not left else 0
    return {"members_in_window": len(members), "in_your_data": sum(m["symbol"] in have for m in members),
            "left_the_list": len(left), "left_and_missing": missing_left, "still_listed_and_missing": missing_listed,
            "window": [start, end], "exit": code}
