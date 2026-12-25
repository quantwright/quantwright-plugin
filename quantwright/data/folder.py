# SPDX-License-Identifier: MIT
"""`qwk data add <folder>`: a folder groups files by symbol.

Each (symbol, bar size) group becomes one dataset, through the same gate and verifier as a single file.

Definitions chosen here:
- the folder is read one level deep; hidden files and `dataset.toml` are ignored; a subfolder is listed and skipped;
- a file's symbol and bar come from the same recipe path a single file takes (answer, file content, file name);
  a file whose symbol can't be settled is listed and skipped, and so is any file that needs an answer or is refused;
- TradingView exports, broker statements, Binance files and `.scid` are routed away exactly as single files are;
- a group takes one recipe, one venue and one time zone: files that differ refuse the group;
- bars at the same time in two files: identical rows merge, differing rows refuse the group (files named);
- a file whose own bars are out of time order, or that repeats a time inside itself, goes to the verifier unchanged;
- the source of the dataset is `recipe <name>: folder <folder name>`, so re-adding the same folder is a no-op.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ..util import LINE, Refused, file_sha256, in_homes, one_line
from . import contract, peek, recipes

COLS = ("open", "high", "low", "close", "volume")
NINJATRADER_EXPORT = ("NinjaTrader 8", "export")  # NinjaTrader 8 writes Tools > Historical Data exports here


def ninjatrader_export() -> Path | None:
    """On Windows, NinjaTrader 8's export folder under Documents (or OneDrive's Documents), if it exists.
    `qwk data add` with no path reads it. None anywhere else."""
    import sys
    if sys.platform != "win32":
        return None
    for docs in (Path.home() / "Documents", Path.home() / "OneDrive" / "Documents"):
        p = docs.joinpath(*NINJATRADER_EXPORT)
        if p.is_dir():
            return p
    return None
MERGE_RULE = "identical overlapping bars merge; differing bars refuse the group"


def write_merged(m: dict, gd: Path) -> None:
    cols = {c: pa.array(v) for c, v in m.items() if c not in ("ts", "session_date")}
    cols = ({"session_date": pa.array(m["session_date"])} if "session_date" in m else {"ts": pa.array(m["ts"])}) | cols
    pq.write_table(pa.table(cols), gd / "bars.parquet")


def _when(key: int, daily: bool) -> str:
    if daily:
        return str(np.datetime64(int(key), "D"))
    return dt.datetime.fromtimestamp(int(key) // 10**9, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _key(a: dict) -> np.ndarray:
    return a["session_date"].astype("datetime64[D]").astype(np.int64) if "session_date" in a else a["ts"]


SCALE_RATIO = 20.0  # cents against dollars is 100x; a year of real price moves is nowhere near 20x


def _scale_split(ps: list[dict]) -> str | None:
    """Files of one symbol whose typical price differs by about 100x are not one series (one is likely in cents)."""
    med = [(x["file"].name, float(np.nanmedian(x["a"]["close"]))) for x in ps]
    med = [(n, m) for n, m in med if m > 0]
    if len(med) < 2:
        return None
    lo, hi = min(med, key=lambda t: t[1]), max(med, key=lambda t: t[1])
    if hi[1] / lo[1] < SCALE_RATIO:
        return None
    return (f"the files' price scale differs by about {hi[1] / lo[1]:.0f}x ({hi[0]} has a median close of {hi[1]:g}, "
            f"{lo[0]} of {lo[1]:g}); one of them is probably in cents. Convert it and add the folder again")


def merge(parts: list[tuple[str, dict]]) -> tuple[dict | None, int, list[str], str | None]:
    """parts: (file name, bars). Returns (merged bars or None, identical overlapping bars merged, files in
    a conflict, the first conflict's time)."""
    daily = "session_date" in parts[0][1]
    names = [n for n, _ in parts]
    key = np.concatenate([_key(a) for _, a in parts])
    fidx = np.concatenate([np.full(len(_key(a)), i) for i, (_, a) in enumerate(parts)])
    data = {c: np.concatenate([a[c] for _, a in parts]) for c in COLS}
    order = np.lexsort((fidx, key))
    key, fidx, data = key[order], fidx[order], {c: v[order] for c, v in data.items()}
    starts = np.flatnonzero(np.concatenate([[True], key[1:] != key[:-1], [True]]))
    runs = np.flatnonzero(np.diff(starts) > 1)
    keep = np.ones(len(key), dtype=bool)
    merged, bad_files, first = 0, set(), None
    for r in runs:
        s, e = int(starts[r]), int(starts[r + 1])
        fs = fidx[s:e]
        if len(set(fs.tolist())) < len(fs):
            continue  # a file repeating a time inside itself: the verifier refuses that
        rows = np.stack([data[c][s:e] for c in COLS], axis=1)
        if np.all((rows == rows[0]) | (np.isnan(rows) & np.isnan(rows[0]))):
            keep[s + 1:e] = False
            merged += e - s - 1
        else:
            bad_files.update(names[i] for i in fs.tolist())
            first = first or _when(key[s], daily)
    if bad_files:
        return None, merged, sorted(bad_files), first
    out = {c: v[keep] for c, v in data.items()}
    k = key[keep]
    if daily:
        out["session_date"] = k.astype("datetime64[D]")
    else:
        out["ts"] = k
    return out, merged, [], None


def _route_away(path: Path) -> str | None:
    from . import convert
    if path.suffix.lower() == ".scid":
        return "Export as CSV from Sierra Chart, then add that file."
    if convert._looks_like_binance(path):
        return convert.BINANCE_REFUSED.replace(" Nothing was added.", "")
    route = peek.fingerprint(path)
    return peek.ROUTES[route].replace(" Stop here.", "") if route else None


def add_folder(folder: Path, recipe: str, *, multiplier_override: float | None, home: Path | None, answers: dict,
               plan_out=None, licence: str | None = None) -> dict:
    from . import convert
    folder = Path(folder)
    said = (lambda line: plan_out(one_line(line, LINE))) if plan_out else (lambda line: None)  # a file's name can hold a line break
    skipped: list[dict] = []
    told: set[str] = set()
    parts: dict[tuple[str, str], list[dict]] = {}
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    work = Path(tempfile.mkdtemp(prefix="qwk-folder-"))
    try:
        for i, p in enumerate(sorted(folder.iterdir(), key=lambda x: x.name)):
            if p.name.startswith(".") or p.name == "dataset.toml":
                continue
            if p.is_dir():
                skipped.append({"file": p.name, "reason": "a subfolder; only the files in this folder are read"})
                continue
            msg = _route_away(p)
            if msg:
                skipped.append({"file": p.name, "reason": msg, "routed": True})
                continue
            wd = work / f"f{i}"
            try:
                for note in recipes.build(p, recipe, dict(answers), wd, retrieved_at=stamp)["notes"]:
                    if note not in told:
                        told.add(note)
                        said(f"{p.name}: {note}")
                sc = contract.read_sidecar(wd / "dataset.toml")
                a = contract.bars_arrays(contract.read_table(wd / sc["data"]), sc["bar"] == "1d")
            except recipes.Questions as q:
                keys = [x["key"] for x in q.questions]
                why = ("the symbol can't be determined: the file doesn't say, and its name doesn't either"
                       if "symbol" in keys else "it needs an answer first: " + " ".join(x["question"] for x in q.questions))
                skipped.append({"file": p.name, "reason": why})
                continue
            except Exception as e:  # not a bars file qwk can read: listed, never guessed
                skipped.append({"file": p.name, "reason": str(e).replace(" Nothing was added.", "").strip() or
                                "qwk couldn't read it as bars"})
                continue
            parts.setdefault((str(sc["symbol"]), str(sc["bar"])), []).append(
                {"file": p, "sc": sc, "a": a, "recipe": sc["source"].split(":")[0].replace("recipe ", "")})

        groups, to_add = [], []
        for (sym, bar), ps in sorted(parts.items()):
            g = {"symbol": sym, "bar": bar, "files": [x["file"].name for x in ps]}
            groups.append(g)
            label = f"{one_line(sym)} {bar}"
            if len({x["recipe"] for x in ps}) > 1:
                g.update(status="refused", reason="the files come from different formats; add each format on its own")
            elif len({(x["sc"]["venue"], x["sc"]["original_tz"]) for x in ps}) > 1:
                g.update(status="refused", reason="the files sit on different venues or time zones")
            elif _scale_split(ps):
                g.update(status="refused", reason=_scale_split(ps))
            elif any((np.diff(_key(x["a"])) < 0).any() for x in ps):
                bad = [x["file"].name for x in ps if (np.diff(_key(x["a"])) < 0).any()]
                g.update(status="refused", reason=f"the bars are not in time order in {', '.join(bad)}")
            else:
                m, n_same, bad, first = merge([(x["file"].name, x["a"]) for x in ps])
                if m is None:
                    g.update(status="refused", reason=f"{' and '.join(bad)} hold different bars for the same time "
                             f"(first at {first})")
                else:
                    g.update(status="planned", bars=len(_key(m)), merged_identical=n_same)
                    to_add.append((g, ps, m))
            if g["status"] == "refused":
                said(f"{label}: refused. {g['reason'][0].upper()}{g['reason'][1:]}. Nothing is added for {label}.")
            else:
                said(f"{label}: {len(ps)} file(s) ({', '.join(g['files'])}), {g['bars']} bars" +
                     (f" after merging {g['merged_identical']} identical overlapping bar(s)" if g["merged_identical"] else "") +
                     ". Will be added.")
        for s in skipped:
            said(f"skipped {s['file']}: {s['reason']}" + ("" if s.get("routed") else ". Nothing is guessed."))

        for g, ps, m in to_add:
            first = ps[0]
            gd = work / f"g_{g['symbol']}_{g['bar']}"
            gd.mkdir()
            write_merged(m, gd)
            sc = {k: v for k, v in first["sc"].items() if not k.startswith("_")}
            sc["source"] = f"recipe {first['recipe']}: folder {folder.name}"
            (gd / "dataset.toml").write_text("".join(f"{k} = {json.dumps(v)}\n" for k, v in sc.items()),
                                             encoding="utf-8")
            try:
                res = convert.add(recipe="contract", out_dir=gd, multiplier_override=multiplier_override, home=home,
                                  licence=licence,
                                  group={"recipe": first["recipe"], "files": [
                                      {"name": x["file"].name, "sha256": file_sha256(x["file"])} for x in ps],
                                      "run": {"folder": folder.name, "symbol": g["symbol"], "bar": g["bar"],
                                              "merge": MERGE_RULE, "answers": dict(answers), "retrieved_at": stamp,
                                              "files": [{"name": x["file"].name, "sha256": file_sha256(x["file"]),
                                                         "recipe": x["recipe"]} for x in ps]}})
            except Refused as e:
                g.update(status="refused", late=True, reason=str(e).replace("Refused: ", "").replace(" Nothing was added.", "").strip())
                continue
            for x in ps:
                convert.keep_raw(x["file"], home)
            g.update(status="added" if res["created"] else "already", ds_id=res["ds_id"], version=res["version"],
                     data_root=res["data_root"], report=res.get("report", {}))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    done = [g for g in groups if g["status"] in ("added", "already")]
    if not groups:
        raise Refused(one_line(f"{folder} holds no file qwk can add as bars" +
                               ("".join(f"; {s['file']}: {s['reason']}" for s in skipped[:5]) if skipped else ""), LINE) +
                      ". Nothing was added.")
    return {"folder": str(folder), "groups": groups, "skipped": skipped, "created": any(g["status"] == "added" for g in done),
            "refused": [g for g in groups if g["status"] == "refused"]}


def rebuild_group(run: dict, home: Path | None) -> tuple[dict, dict] | str:
    """Re-run a folder group from raw/. Returns (sidecar, merged bars), or the refusal line."""
    raws = [(f, in_homes("raw", f["sha256"], home=home)) for f in run["files"]]
    missing = [f["name"] for f, r in raws if not r.exists()]
    if missing:
        return f"raw file missing for {one_line(', '.join(missing), LINE)}. Nothing was rebuilt."
    changed = [f["name"] for f, r in raws if file_sha256(r) != f["sha256"]]
    if changed:
        return f"raw file changed since it was added: {one_line(', '.join(changed), LINE)}. Nothing was rebuilt."
    work = Path(tempfile.mkdtemp(prefix="qwk-rebuild-"))
    try:
        parts, sc = [], None
        for i, (f, r) in enumerate(raws):
            wd = work / f"f{i}"
            recipes.build(r, f["recipe"], dict(run["answers"]), wd, retrieved_at=run["retrieved_at"], name=f["name"])
            sc = contract.read_sidecar(wd / "dataset.toml")
            parts.append((f["name"], contract.bars_arrays(contract.read_table(wd / sc["data"]), sc["bar"] == "1d")))
        m, _, bad, first = merge(parts)
        if m is None:
            return f"{one_line(' and '.join(bad), LINE)} hold different bars for the same time (first at {first}). Nothing was rebuilt."
        gd = work / "g"
        gd.mkdir()
        write_merged(m, gd)
        a = contract.bars_arrays(contract.read_table(gd / "bars.parquet"), sc["bar"] == "1d")
        return sc, a
    finally:
        shutil.rmtree(work, ignore_errors=True)
