# SPDX-License-Identifier: MIT
"""`qwk data add`: the one gate into the catalogue.

A dataset enters only as contract-shaped data plus a sidecar, passed by the verifier. For an agent-written
converter, qwk itself copies the input into `raw/`, checks the converter (no literal key, no Databento),
re-runs it on the copy in `raw/`, and reconciles row counts in and out against the converter's drop log.
An unlogged difference refuses the import. Nothing is cleaned silently.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from .. import secrets_helper, sessionalign
from ..util import Refused, file_sha256, in_homes, qwk_home, utc_ns
from . import calendars as cal
from . import catalog, contract, licences, peek, recipes, verify

REMOVE_OPS = {"drop", "dedupe", "merge"}
ADD_OPS = {"fill", "split"}
DATABENTO = re.compile(r"(?m)^\s*(import\s+databento|from\s+databento\b)|databento\.com")
# No agent-written converter for any broker (their keys can place orders); IBKR Flex has a qwk recipe.
BROKER = re.compile(r"(?m)^\s*(import|from)\s+(ib_insync|ib_async|ibapi|ibflex|alpaca|alpaca_trade_api|tradovate|"
                    r"ccxt|oandapyV20|MetaTrader5)\b|api\.tradovate\.com|api\.alpaca\.markets|"
                    r"paper-api\.alpaca\.markets|ndcdyn\.interactivebrokers\.com")
TIMEOUT_S = 600


def check_converter(source: str) -> None:
    hits = secrets_helper.literal_key_hits(source)
    if hits:
        raise Refused(f"Refused: the converter holds a literal key ({', '.join(hits)}). Keys reach a converter only "
                      "through qwk's secrets helper (--key <vendor>). Nothing was added.")
    if BROKER.search(source):
        raise Refused("Refused: the converter calls a broker's API or library. Broker statements go to `qwk statement` "
                      "(IBKR Flex has its own recipe: qwk statement <file> --trades-out); no converter reads a broker. "
                      "Nothing was added.")
    if DATABENTO.search(source):
        raise Refused("Refused: the converter imports databento or calls its hosts. Databento is a qwk connector "
                      "behind the money gate: use `qwk data get databento:<symbol>`. Nothing was added.")


def keep_raw(src: Path, home: Path | None) -> Path:
    raw = (home or qwk_home()) / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    digest = file_sha256(src)
    dest = raw / digest
    if not dest.exists():
        shutil.copyfile(src, dest)
    return dest


def raw_rows(p: Path, header_rows: int) -> int | None:
    """Rows in, counted by qwk itself. None when qwk can't count this format."""
    suf = "".join(Path(p.name).suffixes[-1:]).lower()
    with open(p, "rb") as f:
        head = f.read(4)
    if head == b"PAR1":
        return pq.ParquetFile(p).metadata.num_rows
    b = p.read_bytes()
    if b"\0" in head and head[:2] not in (b"\xff\xfe", b"\xfe\xff") and head[1:2] != b"\0":
        return None  # a binary file: no lines to count
    if head == b"PK\x03\x04":
        return None  # a zip
    text = peek.decode(b)
    s = text.lstrip()
    if s.startswith("<"):
        return None  # XML or HTML: its lines aren't its rows
    if s.startswith("{"):
        try:
            json.loads(text)
            return None  # one JSON object, as an agency's API answers; JSON lines are counted below
        except json.JSONDecodeError:
            pass
    if s.startswith("["):
        try:
            return len(json.loads(text))
        except json.JSONDecodeError:
            return None
    if suf in {".csv", ".txt", ".tsv", ".jsonl", ".prn", ""} or "\n" in text:
        return max(0, sum(1 for line in text.splitlines() if line.strip()) - header_rows)
    return None


def run_converter(conv: Path, raw: Path, out: Path, keys: dict[str, secrets_helper.Secret]) -> str:
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "SYSTEMROOT", "TMPDIR") if k in os.environ}
    for vendor, sec in keys.items():
        env["QWK_KEY_" + re.sub(r"[^A-Z0-9]", "_", vendor.upper())] = sec.reveal()
    try:
        p = subprocess.run([sys.executable, "-I", "-X", "utf8", str(conv), str(raw), str(out)], cwd=out, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise Refused(f"The converter ran longer than {TIMEOUT_S} seconds. Nothing was added.")
    log = secrets_helper.redact((p.stdout + p.stderr)[-2000:], *keys.values())
    if p.returncode != 0:
        raise Refused(f"The converter failed (exit {p.returncode}): {log.strip()[-500:]} Nothing was added.")
    return log


def read_drops(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            n = int(d["rows"])
            if d["op"] not in REMOVE_OPS | ADD_OPS or n < 0:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise Refused(f"Refused: drop log line {i} isn't {{\"op\": drop|dedupe|merge|fill|split, \"rows\": n, "
                          "\"reason\": ...}. Nothing was added.")
        out.append(d)
    return out


def reconcile(rows_in: int | None, rows_out: int, drops: list[dict], declared_in: int | None) -> tuple[list[str], str]:
    removed = sum(d["rows"] for d in drops if d["op"] in REMOVE_OPS)
    added = sum(d["rows"] for d in drops if d["op"] in ADD_OPS)
    basis = rows_in
    note = f"rows in {rows_in} (counted by qwk)"
    if rows_in is None:
        basis = declared_in
        note = f"rows in {declared_in} (declared by the converter, not verified: qwk can't count this format)"
        if declared_in is None:
            return ["qwk can't count this raw format and the converter declared no rows_in."], note
    expect = basis - removed + added
    if expect != rows_out:
        return [f"The converter's output has {rows_out} rows; raw has {basis}, and the drop log accounts for "
                f"{removed} removed and {added} added ({expect} expected). {abs(expect - rows_out)} row(s) "
                "changed without a log entry. qwk counts every line that isn't blank, less header_rows (dataset.toml, 1 if left "
                "out): title lines above the header belong in header_rows, a totals line in the drop log."], note
    return [], note + f"; {removed} removed and {added} added, each logged"


def _flat_fills(a: dict) -> int:
    o, h, lo, c, v = a["open"], a["high"], a["low"], a["close"], a["volume"]
    flat = (o == h) & (h == lo) & (lo == c) & (v == 0)
    same = np.concatenate([[False], c[1:] == c[:-1]])
    return int((flat & same).sum())


def read_roll_table(path: Path) -> dict:
    t = contract.read_table(path)
    names = t.column_names
    if "gap" not in names or not ({"at", "ts"} & set(names)):
        raise Refused("Refused: the roll table needs `at` (or `ts`) and `gap` columns (DATA-CONTRACT.md). "
                      "Nothing was added.")
    if "ts" in names:
        at = contract.col(t, "ts", np.int64)
    else:
        at = np.array([utc_ns(x) for x in t.column("at").to_pylist()], dtype=np.int64)
    out = {"at_ns": at, "gap": contract.col(t, "gap")}
    for k in ("from_contract", "to_contract"):
        if k in names:
            out[k] = [str(x) for x in t.column(k).to_pylist()]
    return out


def read_trades_for_check(path: Path) -> dict:
    t = contract.read_table(path)
    from ..tradelist import sides
    out = {"side": sides(t.column("side").to_pylist())}
    for k in ("entry_price", "exit_price", "qty", "pnl"):
        if k in t.column_names:
            out[k] = contract.col(t, k)
    return out


BINANCE_REFUSED = ("Binance files can't be added: QuantWright has no Binance connector and doesn't take Binance data. "
                   "Nothing was added.")
_BINANCE_NAME = re.compile(r"^[A-Z0-9]{5,}-(1s|1m|3m|5m|15m|30m|1h|2h|4h|6h|8h|12h|1d|3d|1w|1mo)-\d{4}-\d{2}(-\d{2})?\.(csv|zip)$")


def _check_table(data, sc: dict) -> verify.Report:
    """The checks of a table that isn't bars."""
    if sc["kind"] in ("options_chain", "order_book"):
        from . import shapes
        cols = {c: data.column(c).to_pylist() for c in data.column_names}
        return (shapes.verify_options if sc["kind"] == "options_chain" else shapes.verify_book)(cols)
    if not data.num_rows:
        raise Refused("Refused: the converter's table has no rows. Nothing was added.")
    cols = {}
    for c in ("as_of", "available_at"):
        if c in data.column_names:
            try:
                got = np.asarray(data.column(c).to_pylist(), dtype="datetime64[ns]")
            except (TypeError, ValueError):
                raise Refused(f"Refused: `{c}` holds something that isn't a date like 2026-01-31. Nothing was added.")
            if np.isnat(got).any():
                raise Refused(f"Refused: {int(np.isnat(got).sum())} row(s) have no `{c}`. Nothing was added.")
            cols[c] = got.astype(np.int64)
    return verify.verify_lagged(cols, sc)


def _looks_like_binance(path: Path) -> bool:
    """Binance Vision's file name (SYMBOL-interval-YYYY-MM[-DD].csv), or its kline row: 12 fields, open and close
    times as epoch milliseconds (or microseconds) with the close after the open."""
    if _BINANCE_NAME.match(path.name):
        return True
    if path.is_dir() or path.suffix.lower() != ".csv":
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            first = f.readline().strip()
    except OSError:
        return False
    cells = first.split(",")
    if len(cells) != 12 or not (cells[0].isdigit() and cells[6].isdigit()):
        return False
    return len(cells[0]) in (13, 16) and len(cells[6]) == len(cells[0]) and int(cells[6]) > int(cells[0])


def add(*, converter: Path | None = None, input_file: Path | None = None, out_dir: Path | None = None,
        recipe: str | None = None, keys: list[str] = (), multiplier_override: float | None = None,
        home: Path | None = None, env=None, kr=None, answers: dict | None = None, plan_out=None,
        group: dict | None = None, licence: str | None = None) -> dict:
    """Run the gate. Returns the stored manifest (with `created`). `group` is folder.py's: a merged folder group."""
    if licence is not None and licence not in licences.load():  # the user's own word for the file's source
        raise Refused(f"Refused: {licence!r} isn't a licence row. Rows: {', '.join(sorted(licences.load()))}. "
                      "Nothing was added.")
    if recipe not in (None, "contract") and input_file is None:
        input_file = out_dir  # `qwk data add <file> --recipe <name|auto>`: the positional is the file
    if input_file is not None and recipe not in (None, "contract") and Path(input_file).is_dir():
        from . import folder
        return folder.add_folder(Path(input_file), recipe, multiplier_override=multiplier_override, home=home,
                                 answers=dict(answers or {}), plan_out=plan_out, licence=licence)
    if input_file is not None and Path(input_file).suffix.lower() == ".scid":  # the import failed
        raise Refused("Export as CSV from Sierra Chart, then add that file.")
    if input_file is not None and _looks_like_binance(Path(input_file)):
        raise Refused(BINANCE_REFUSED)
    if input_file is not None:
        route = peek.fingerprint(Path(input_file))
        if route:
            raise Refused(peek.ROUTES[route].replace(" Stop here.", "") + " Nothing was added.")
    work = Path(tempfile.mkdtemp(prefix="qwk-add-"))
    try:
        conv_info = None
        recipe_run = None
        rows_note, licence_row = None, "unknown"
        if converter is not None:
            if input_file is None:
                raise Refused("A converter needs the input file: qwk data add --converter <conv.py> <file>.")
            src = Path(converter).read_text(encoding="utf-8")
            check_converter(src)
            secrets = {}
            for k in keys:
                if k in secrets_helper.PAID:
                    raise Refused(f"Refused: a converter never gets the {k} key. Use the qwk connector. Nothing was added.")
                s = secrets_helper.get_key(k, env, kr)
                if s is None:
                    raise Refused(f"No {k} key found. Set {secrets_helper.env_name(k)} or run `qwk data connect {k}`. "
                                  "Nothing was added.")
                secrets[k] = s
            raw = keep_raw(Path(input_file), home)
            run_converter(Path(converter).resolve(), raw, work, secrets)
            out = work
            conv_info = {"path": str(Path(converter).resolve()), "sha256": file_sha256(Path(converter)),
                         "raw_sha256": raw.name}
        elif recipe == "contract":
            out = Path(out_dir or input_file)
            raw = None
            if group:  # a merged folder group goes through this same gate
                recipe = group["recipe"]
                licence_row = recipes.LICENCE.get(recipe, "unknown")
        elif recipe in recipes.RECIPES or recipe == "auto":
            src = Path(input_file)
            decided = recipes.build(src, recipe, dict(answers or {}), work)  # raises recipes.Questions: exit 2
            raw = keep_raw(src, home)
            out = work
            recipe = decided["recipe"]
            licence_row = recipes.LICENCE.get(recipe, "unknown")
            recipe_run = {"name": recipe, "answers": dict(answers or {}), "raw_sha256": raw.name,
                          "file_name": src.name, "decided": decided}
        else:
            raise Refused(f"No recipe {recipe!r}. Recipes: auto, contract, {', '.join(recipes.RECIPES)}. Anything "
                          "else: a converter (data skill).")

        sc = contract.read_sidecar(out / "dataset.toml")
        data = contract.read_table(out / sc["data"])
        if sc["kind"] != "bars":
            rep = _check_table(data, sc)
            if not rep.ok:
                raise Refused("Refused: " + " ".join(rep.refusals) + " Nothing was added.")
            if converter is not None:
                probs, rows_note = reconcile(raw_rows(raw, int(sc.get("header_rows", 1))), data.num_rows,
                                             read_drops(out / sc.get("drops", "drops.jsonl")), sc.get("rows_in"))
                if probs:
                    raise Refused("Refused: " + " ".join(probs) + " Nothing was added.")
            row = "sim" if recipe == "contract" and sc["source"].lower().startswith("sim") else licence or "unknown"
            return catalog.keep_table(out, sc, {"rows": data.num_rows, "rows_reconciled": rows_note, "report": rep.as_dict(), "converter": conv_info,
                                                "licence_row": row, **({"licence_set_by": "--licence"} if licence == row else {})},
                                      Path(converter) if converter else None, home)
        daily = sc["bar"] == "1d"
        a = contract.bars_arrays(data, daily)
        rows_out = len(a["close"])
        drops = read_drops(out / sc.get("drops", "drops.jsonl"))
        if converter is not None:
            rows_in = raw_rows(raw, int(sc.get("header_rows", 1)))
            probs, rows_note = reconcile(rows_in, rows_out, drops, sc.get("rows_in"))
            if probs:
                raise Refused("Refused: " + " ".join(probs) + " Nothing was added.")
            fills = sum(d["rows"] for d in drops if d["op"] == "fill")
            flat = _flat_fills(a)
            if flat > fills:
                raise Refused(f"Refused: {flat} flat zero-volume bars repeat the previous close, but the drop log "
                              f"lists {fills} fill(s). Log every fill. Nothing was added.")
        rt = read_roll_table(out / sc["roll_table"]) if sc.get("roll_table") else None
        tr = read_trades_for_check(out / sc["trades"]) if sc.get("trades") else None
        rep, kept = verify.verify_bars(a, sc, rt, tr, multiplier_override)
        if not rep.ok:
            text = " ".join(rep.refusals)
            raise Refused("Refused: " + text + ("" if "Nothing was added." in text else " Nothing was added."))
        if recipe == "contract" and sc.get("source", "").lower().startswith("sim"):
            licence_row = "sim"
        elif licence:
            licence_row = licence
        remembered = None
        if licence and recipe:  # the user's answer, kept for this vendor's files
            licences.remember(recipe, licence, home)
        elif licence_row == "unknown" and recipe:
            remembered = licences.remembered(recipe, home)
            licence_row = remembered or licence_row
        root, lv = catalog.data_root(kept, sc["symbol"])
        manifest = {
            "ds_id": catalog.ds_id(sc["symbol"], sc["bar"], sc["source"]),
            "symbol": sc["symbol"], "bar": sc["bar"], "source": sc["source"], "venue": sc["venue"],
            "data_root": root, "leaves": lv, "rows": len(kept["close"]),
            "declared": {k: v for k, v in sc.items() if not k.startswith("_")},
            "ignored": sc["_ignored"], "report": rep.as_dict(), "coverage": rep.derived.get("coverage", "complete"), "rows_reconciled": rows_note,
            "drop_log": drops, "converter": conv_info, "recipe": recipe,
            "made_by": f"recipe {recipe}" if recipe else "converted by your agent's script",
            "recipe_run": recipe_run,
            **({"folder_files": group["files"], "folder_run": group.get("run")} if group else {}),
            "licence_row": licence_row, **({"licence_set_by": "--licence"} if (licence and licence_row == licence) or remembered
                                           else {}), **({"licence_remembered": True} if remembered else {}),
            **({"currency": sc["currency"]} if sc.get("currency") else {}),
            "licence_read": "n/a" if licence_row == "sim" else licences.row(licence_row)["date_read"],
            "roll_schedule": ({"at_ns": [int(x) for x in rt["at_ns"]], "gap": [float(x) for x in rt["gap"]]}
                              if rt else None),
        }
        ds, v, created = catalog.store(kept, manifest, home)
        if not created:  # the same bars, added again with an answer: the answer counts from now on
            said = {"currency": manifest.get("currency"), **({k: manifest[k] for k in ("licence_row", "licence_set_by", "licence_read")} if licence else {})}
            was = next(m for m in reversed(catalog.versions(ds, home)) if m["version"] == v and m["data_root"] == root)
            if (answers or {}).get("venue") or (recipe == "contract" and sc["venue"] != "unknown"):  # what was read against the exchange goes with it
                said |= {"venue": sc["venue"], "declared": {**was["declared"], "venue": sc["venue"]}, "report": manifest["report"], "coverage": manifest["coverage"]}
            said = {k: x for k, x in said.items() if x}
            catalog.restate(ds, v, root, said, home)
            manifest.update({k: was[k] for k in ("venue", "report", "coverage", "currency") if k in was and k not in said})
        if conv_info:
            d = catalog._dir(home) / ds / f"v{v}"
            if created:
                shutil.copyfile(converter, d / "converter.py")
        manifest.update(ds_id=ds, version=v, created=created, path=str(catalog.bars_path(ds, v, home, manifest["data_root"])))
        if not daily and sc["venue"] not in cal.VERIFIABLE | cal.UNVERIFIABLE:
            manifest["clock"] = sessionalign.week_line(kept["ts"])
        return manifest
    finally:
        shutil.rmtree(work, ignore_errors=True)


def rebuild(ds: str, version: int | None = None, home: Path | None = None, data_root: str | None = None) -> tuple[bool, str]:
    """Re-run the stored converter on `raw/` and compare data_root (the real guarantee)."""
    _, m = catalog.load(ds, version, home, data_root)
    if m.get("recipe_run"):
        return _rebuild_recipe(m, home)
    if m.get("folder_run"):  # a folder group re-runs from raw/; older ones have no record
        return _rebuild_folder(m, home)
    if not m.get("converter"):
        return True, f"{ds} v{m['version']} came from {m['made_by']}; nothing to re-run."
    conv = catalog.bars_path(ds, m["version"], home, m["data_root"]).with_name("converter.py")
    if file_sha256(conv) != m["converter"]["sha256"]:
        return False, f"The stored converter for {ds} changed since it was saved. Nothing was rebuilt."
    raw = in_homes("raw", m["converter"]["raw_sha256"], home=home)
    if not raw.exists():
        return False, f"raw/{raw.name[:12]} is missing. Nothing was rebuilt."
    work = Path(tempfile.mkdtemp(prefix="qwk-rebuild-"))
    try:
        run_converter(conv, raw, work, {})
        sc = contract.read_sidecar(work / "dataset.toml")
        a = contract.bars_arrays(contract.read_table(work / sc["data"]), sc["bar"] == "1d")
        rep, kept = verify.verify_bars(a, sc)
        root, _ = catalog.data_root(kept, sc["symbol"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if root == m["data_root"]:
        return True, f"{ds} v{m['version']}: rebuilt from raw/ and the converter; same data_root {root[:12]}."
    return False, f"{ds} v{m['version']}: the rebuild gives data_root {root[:12]}, not {m['data_root'][:12]}."


def _rebuild_recipe(m: dict, home: Path | None) -> tuple[bool, str]:
    """A recipe import re-runs from raw/ with the same answers; it must reach the same data_root."""
    rr = m["recipe_run"]
    raw = in_homes("raw", rr["raw_sha256"], home=home)
    if not raw.exists():
        return False, f"raw/{raw.name[:12]} is missing. Nothing was rebuilt."
    work = Path(tempfile.mkdtemp(prefix="qwk-rebuild-"))
    try:
        recipes.build(raw, rr["name"], rr["answers"], work, name=rr["file_name"])
        sc = contract.read_sidecar(work / "dataset.toml")
        a = contract.bars_arrays(contract.read_table(work / sc["data"]), sc["bar"] == "1d")
        _, kept = verify.verify_bars(a, sc)
        root, _ = catalog.data_root(kept, sc["symbol"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ok = root == m["data_root"]
    return ok, (f"{m['ds_id']} v{m['version']}: rebuilt from raw/ with recipe {rr['name']}; "
                f"{'same' if ok else 'a different'} data_root {root[:12]}.")


def _rebuild_folder(m: dict, home: Path | None) -> tuple[bool, str]:
    """A folder group re-runs each member from raw/ with its recipe, merges, and must reach the same data_root."""
    from . import folder
    got = folder.rebuild_group(m["folder_run"], home)
    if isinstance(got, str):
        return False, f"{m['ds_id']} v{m['version']}: {got}"
    sc, a = got
    _, kept = verify.verify_bars(a, sc)
    root, _ = catalog.data_root(kept, m["folder_run"]["symbol"])
    ok = root == m["data_root"]
    return ok, (f"{m['ds_id']} v{m['version']}: rebuilt {len(m['folder_run']['files'])} files from raw/; "
                f"{'same' if ok else 'a different'} data_root {root[:12]}.")
