# SPDX-License-Identifier: MIT
"""`qwk verify` on a bundle or a record link. The output is one line: "matches" or
"differs at <field or leaf month>". "matches" is about the record, never about a strategy; on a bundle it also says
that no registered commitment was checked, since the bundle carries the salt its commitments are rebuilt from. The command compares; no
model is involved, and it never fetches prices.

**`qwk verify bundle.zip --data <copy>`** (for a third party). A bundle (`qw-bundle-1`) holds, never the data:
  - `bundle.json`: {"schema": "qw-bundle-1", "salt": <hex>, "datasets": [{"ds_id", "symbol", "root_extra", ...}],
    and either "runs": [{"run_id", "record": <the run's commitment record>, "datasets": [ds_id, ...]}] (what
    `qwk export` writes, each run's files under `runs/<run_id>/`) or one "record" (files at the top)};
  - per run: `card.json`, the card; `code/<file>`, the strategy files; `env.lock` and `costs.toml` when bundled;
  - `manifest.json` (what `qwk export` writes): the SHA-256 of every other member.
Each `--data` is the checker's own copy of one dataset, in the order of `datasets`. The copy's month leaves are
compared with each run's record (a changed month is named), then the data root, the code, the env.lock and
costs.toml hashes when those files are bundled, the card's result hash, and the two salted commitments (they catch an
edited manifest, e.g. its params); last, each member against `manifest.json`. With more than one run, a field is
named with its run: "differs at result_hash (run-...)".

**`qwk verify <record-url>`** (a server-attested card). The public record page serves JSON (`qw-record-2`):
{"card"?: {...}, "ledger": {"method": "qw-ledger-v1", "table"?, "leaf", "day", "path": [{side, hash}], "root",
"anchor"?}}. Never the row or its `row_salt`: the salt is what keeps a leaf from being recomputed, and deleting it
is how an account's leaves stop linking to it. A page that carries either is refused. The leaf
is walked up its path, chained to that day's `prev_root`, and compared with the day's root on
quantwright.com/ledger; the page's own `root` must be that root too. An OpenTimestamps anchor is not
checked yet; the line says so, or says "not anchored yet".

**`qwk verify bundle.zip --data <copy> --card <your card>`**. Your card is compared with the bundle's: every figure and the result hash, not the
time it was made. In a bundle of a study it is compared with the run it names, and the line says so. It is needed for a bundle whose data can't be
redistributed: its card has its equity and drawdown series replaced by their SHA-256 (a series from a strategy always in the market reproduces
the price series). Without `--card` the hashes are compared with the bundle's own record only, so the card's figures
are not checked: the line says so and the exit code is 2, never "matches"; with your own card (the same run, recomputed on your machine from your data and the trades) each series' hash, the
card's other figures and its result hash are compared. `--save <file>` writes the line and its details to a file,
which is how the read-only bundle checker gets the answer.

**`qwk verify <record-url> --card <export>`** (the owner, or anyone the owner gives the export to). The kit's card
export keeps the private half in a `ledger` block (`qw-owner-row-1`): {"schema": "qw-owner-row-1", "table", "row",
"row_salt"}, as the owner's account route returns it. The leaf is recomputed (SHA-256(table || 0x00 ||
row_salt || canonical row)) and must equal the public leaf ("differs at leaf"); then each row field the card also
shows must hold the same value ("differs at <field>"). A freeze on QuantWright's data comes with fields left out under the price
licence and named in `withheld`: its leaf can't be rebuilt from the row, so the line says that it wasn't and the exit code is 2.

Two requests only: the record link and /api/ledger.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from decimal import Decimal
from pathlib import Path

from . import commitment
from .util import NOT_CHECKED, OK, PROBLEMS, Refused, canonical, plain_name, sha256_hex

MATCHES = "matches"
BUNDLE_SCHEMA = "qw-bundle-1"
LEDGER_METHOD = "qw-ledger-v1"
SERIES = ("equity", "drawdown")  # the card series a bundle drops where the data can't be redistributed
# With the series left out and no --card, the card's figures are bound only by manifest.json's member
# hash, which anyone holding the bundle can recompute; so the line is "not checked" (exit 2), never "matches".
FIGURES_NOT_CHECKED = ("data, code and record agree; the card's figures were NOT checked (its equity and drawdown "
                       "series were left out under the data's licence): give --card <your own card> to check them")
# The bundle carries the study's salt (export.py), so its result hash and commitments can be rebuilt too; only a
# registration outside the bundle could bind them, and qwk has no server route to look one up yet.
UNREGISTERED = ("no registered commitment was checked; the bundle carries the study's salt, so an unregistered "
                "bundle can be rebuilt by anyone holding it")


def _fetch_failed(reason: str) -> Refused:
    return Refused(f"Couldn't fetch the record ({reason}). Nothing was compared.")


def series_sha(series: dict) -> str:
    return sha256_hex(canonical(series))


def strip_series(card: dict) -> tuple[dict, dict[str, str]]:
    """(the card with its equity and drawdown series replaced by their units and SHA-256, {series: SHA-256}). A
    series from a strategy always in the market reproduces the price series, so it counts as redistributing it."""
    out, hashes = dict(card), {}
    ser = dict(card.get("series") or {})
    for name in SERIES:
        if isinstance(ser.get(name), dict):
            hashes[name] = series_sha(ser[name])
            ser[name] = {**{k: v for k, v in ser[name].items() if k in ("x_unit", "y_unit")},
                         "stripped": True, "sha256": hashes[name]}
    if hashes:
        out["series"] = ser
    return out, hashes


NAMED = 5  # of many differences, the first few by name


def _bundle_failed(reason: str) -> Refused:
    return Refused(f"Couldn't read the bundle ({reason}). Nothing was compared.")


ODD_RUN, ODD_FILE = "a run with an unusual name", "a file with an unusual name"


def _run_name(rid) -> str:
    return plain_name(rid, ODD_RUN)


def _file_name(n: str) -> str:
    """A bundle's member: folders and a file, each with a plain name."""
    parts = n.split("/")
    return n if len(parts) <= 4 and all(plain_name(x) == x for x in parts) else ODD_FILE


def _first(names: list[str]) -> list[str]:
    """The first few names, then how many more: a list someone else made can be of any length."""
    return names[:NAMED] + ([f"{len(names) - NAMED} more"] if len(names) > NAMED else [])


def _differs(names: list[str]) -> tuple[int, str]:
    return (PROBLEMS, "differs at " + ", ".join(names)) if names else (OK, MATCHES)


# ---- the bundle ----

def _read_bundle(path: Path) -> tuple[dict, dict[str, bytes]]:
    try:
        with zipfile.ZipFile(path) as z:  # read in memory, never extracted
            files = {n: z.read(n) for n in z.namelist() if not n.endswith("/")}
    except (OSError, zipfile.BadZipFile) as e:
        raise _bundle_failed(e.__class__.__name__ if isinstance(e, zipfile.BadZipFile) else str(e))
    try:
        b = json.loads(files["bundle.json"])
    except KeyError as e:
        raise _bundle_failed(f"no {e.args[0]} in it")
    except ValueError:
        raise _bundle_failed("bundle.json isn't JSON")
    if not isinstance(b, dict) or b.get("schema") != BUNDLE_SCHEMA or not (
            isinstance(b.get("record"), dict) or (isinstance(b.get("runs"), list) and b["runs"])):
        raise _bundle_failed(f"not a {BUNDLE_SCHEMA} bundle")
    return b, files


def _same_figures(card: dict, mine: dict) -> str:
    """Said after a list of fields that differ when the figures are all the same: another run id or path isn't another result."""
    def curves(c: dict) -> dict:  # by their hash, which is all that is left of a series the bundle left out
        return {n: s["sha256"] if s.get("stripped") else series_sha(s) for n, s in (c.get("series") or {}).items() if n in SERIES}
    theirs = card.get("metrics") or {}
    if not theirs or theirs != mine.get("metrics") or curves(card) != curves(mine):
        return ""
    return f"; the card's {len(theirs)} figures are the same as yours"


def _runs(b: dict, files: dict[str, bytes]) -> list[tuple[str, dict, list, dict, dict, dict, dict]]:
    """(run id, record, its ds_ids, card, code, extra files, hashes of its left-out series) per run; the one-record shape has its files at the top."""
    if "runs" in b:
        runs = [(r.get("run_id"), r.get("record"), r.get("datasets"), f"runs/{r.get('run_id')}/",
                 r.get("series_sha256") or {}) for r in b["runs"]]
    else:
        runs = [(b["record"].get("run_id"), b["record"], [d.get("ds_id") for d in b.get("datasets") or []], "", {})]
    out = []
    for rid, rec, ds, base, left in runs:
        if not isinstance(rec, dict) or not isinstance(ds, list):
            raise _bundle_failed("a run in it has no record")
        try:
            card = json.loads(files[base + "card.json"])
        except KeyError:
            raise _bundle_failed(f"not in it: {_file_name(base + 'card.json')}")
        except ValueError:
            raise _bundle_failed(f"{_file_name(base + 'card.json')} isn't JSON")
        code = {n[len(base + "code/"):]: v for n, v in files.items() if n.startswith(base + "code/")}
        extra = {n: files[base + n] for n in ("env.lock", "costs.toml") if base + n in files}
        out.append((rid, rec, ds, card, code, extra, left if isinstance(left, dict) else {}))
    return out


def _series_fields(rec: dict, card: dict, left: dict, mine: dict | None) -> list[str]:
    """The card against the bundle's hashes of its left-out series, if any, and (with your own card) your recompute: its hash of each of them, its
    other figures and its result hash. The time a card was made isn't compared: yours was made later."""
    shown = (card.get("series") or {})
    out = _first([f"series.{plain_name(n)}" for n in sorted(left) if not (isinstance(shown.get(n), dict) and shown[n].get("stripped")
                                                              and shown[n].get("sha256") == left[n])])
    if mine is not None:
        mseries = mine.get("series") or {}
        out += _first([f"series.{plain_name(n)}" for n in sorted(left) if f"series.{plain_name(n)}" not in out and not (
            isinstance(mseries.get(n), dict) and series_sha(mseries[n]) == left[n])])
        yours = strip_series(mine)[0] if left else mine
        names = [n for n in _card_diffs({**card, "made_at": None}, {**yours, "made_at": None})
                 if not any(n.split(" (")[0] == o or n.startswith(o + ".") for o in out)]  # a series named above isn't named again by its hash
        out += _first(names)
        if commitment.result_hash(mine) != rec.get("result_hash"):
            out.append("result_hash")
    return out


def _card_diffs(theirs: dict, yours: dict, prefix: str = "") -> list[str]:
    """The fields in which your card isn't the bundle's, also those only one of the two has. The kit's version comes first, then the figures."""
    out = []
    for k in sorted(set(theirs) | set(yours), key=lambda k: (k != "kit_version", k != "metrics", k)):
        name = prefix + k
        if k not in yours:
            out.append(f"{plain_name(name)} (not in your card)")
        elif k not in theirs:
            out.append(f"{plain_name(name)} (only in your card)")
        elif isinstance(theirs[k], dict) and isinstance(yours[k], dict):
            out += _card_diffs(theirs[k], yours[k], name + ".")
        elif theirs[k] != yours[k]:
            out.append(plain_name(name))
    return out


def _run_fields(rec: dict, salt_hex, roots: list[str], card: dict, code: dict, extra: dict, left: dict | None = None,
                mine: dict | None = None) -> list[str]:
    """The record's fields that differ from what the bundle and the copies give, in the order they are checked."""
    man, diffs = rec.get("manifest") or {}, []
    data_root = roots[0] if len(roots) == 1 else hashlib.sha256("".join(sorted(roots)).encode()).hexdigest()
    if data_root != man.get("data_root"):
        diffs.append("data_root")
    rows = sorted((name, sha256_hex(v)) for name, v in code.items())  # commitment.code_hash, over the bundled bytes
    if hashlib.sha256(canonical(rows)).hexdigest() != man.get("code_hash"):
        diffs.append("code_hash")
    for field, name in (("env_lock_sha256", "env.lock"), ("costs_sha256", "costs.toml")):
        if name in extra and sha256_hex(extra[name]) != man.get(field):  # not bundled: the record's hash stands
            diffs.append(field)
    try:
        if left:  # the series are not in the card, so its result hash can only be recomputed from your own card
            diffs += _series_fields(rec, card, left, mine)
        else:
            if commitment.result_hash(card) != rec.get("result_hash"):
                diffs.append("result_hash")
            if mine is not None:
                diffs += [f for f in _series_fields(rec, card, {}, mine) if f not in diffs]
    except Refused:
        raise _bundle_failed("its card is from a TradingView export, which has no record")
    if diffs:
        return diffs
    try:
        want = commitment.commitments(bytes.fromhex(salt_hex or ""), man, rec["result_hash"])
    except (ValueError, KeyError, TypeError):
        raise _bundle_failed("its salt or manifest can't be read")
    return [k for k in ("run_commitment", "data_commitment") if want[k] != rec.get(k)]


def _member_diffs(files: dict[str, bytes]) -> list[str]:
    """Members whose SHA-256 isn't the one `manifest.json` lists, and members missing or not listed."""
    if "manifest.json" not in files:
        return []
    try:
        listed = json.loads(files["manifest.json"])["members"]
        if not isinstance(listed, dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise _bundle_failed("its manifest.json can't be read")
    names = (set(files) - {"manifest.json"}) | set(listed)
    return _first([_file_name(n) for n in sorted(names) if n not in files or listed.get(n) != sha256_hex(files[n])])


def verify_bundle(path: Path, data: list, mine: dict | None = None, notes: list | None = None) -> tuple[int, str]:
    """(exit code, the one line). Raises Refused (exit 2) when something can't be read: nothing was compared."""
    try:
        return _compare(path, data, mine, notes)
    except (LookupError, TypeError, ValueError, AttributeError, OverflowError, RecursionError) as e:  # any part can be missing or of another kind
        raise _bundle_failed("a part of it isn't in the form qwk writes") from e


def _compare(path: Path, data: list, mine: dict | None, notes: list | None) -> tuple[int, str]:
    from . import card as card_mod
    from .data import catalog
    b, files = _read_bundle(Path(path))
    runs = _runs(b, files)
    datasets = b.get("datasets") or []
    if not datasets or len(data) != len(datasets):
        raise _bundle_failed(f"it names {len(datasets)} dataset(s); give one --data copy for each, in order")
    roots, leaves = {}, {}
    for d, copy in zip(datasets, data):
        try:
            bars = card_mod.read_bars(Path(copy))
        except Refused as e:
            raise Refused(f"Couldn't read the data copy {Path(copy).name} ({e.text.split(' Nothing')[0]}). "
                          "Nothing was compared.")
        except (ValueError, TypeError, OverflowError, NotImplementedError):  # also pyarrow's own, which are kinds of these
            raise Refused(f"Couldn't read the data copy {Path(copy).name} (a cell in it isn't a number or a date). Nothing was compared.")
        roots[d["ds_id"]], lv = catalog.data_root(bars, d["symbol"], d.get("root_extra"))
        leaves.update({f"{d['ds_id']}:{k}": f"{d['ds_id']}:{k}={v}" for k, v in lv.items()})
    months = set()
    for _, rec, ds, *_ in runs:
        was = {x.split("=")[0]: x for x in (rec.get("manifest") or {}).get("leaves_used", [])}
        now = {k: v for k, v in leaves.items() if k.split(":", 1)[0] in ds}
        months |= {k.split(":", 1)[1] for k in set(was) | set(now) if was.get(k) != now.get(k)}
    if months:
        return _differs(_first([plain_name(m) for m in sorted(months)]))
    if mine is not None:
        try:
            commitment.result_hash(mine)
        except Refused:
            raise Refused("Your card is from a TradingView export, which has no record. Nothing was compared.")
        if len(runs) > 1 and mine.get("run_id") not in [r[0] for r in runs]:
            raise Refused(f"Your card names none of the runs in this bundle (its run_id: {_run_name(mine['run_id']) if mine.get('run_id') else 'none'}). Nothing was compared.")
    yours = {r[0]: mine for r in runs if len(runs) == 1 or mine is not None and r[0] == mine.get("run_id")}  # a card is of one run
    diffs, more = [], 0
    for rid, rec, ds, card, code, extra, left in runs:
        if any(x not in roots for x in ds):
            raise _bundle_failed(f"run {_run_name(rid)} reads a dataset its datasets list doesn't name")
        fields = _run_fields(rec, b.get("salt"), [roots[x] for x in ds], card, code, extra, left, yours.get(rid))
        if len(diffs) < NAMED:
            diffs += [f"{f} ({_run_name(rid)})" for f in fields] if len(runs) > 1 else fields
        else:
            more += bool(fields)
    diffs += [f"{more} more run{'s' if more > 1 else ''}"] if more else []
    code, line = _differs(diffs or _member_diffs(files))
    if diffs and mine is not None:
        line += "".join(_same_figures(card, mine) for rid, _, _, card, *_ in runs if yours.get(rid) is not None)
    if notes is not None:
        notes += [f"bundle: {Path(path).name}", f"data copies compared: {len(data)}"]
        if isinstance(b.get("owner"), dict):
            from .export import owner_note
            note = b["owner"].get("note")
            try:
                known = note == owner_note(int(b["owner"]["tries"]), plain_name(b["owner"]["grade"]) if b["owner"].get("grade") else None)
            except (KeyError, TypeError, ValueError):
                known = False
            notes.append(note if known else "the owner's note isn't one qwk writes, so it isn't shown here")
        for rid, *_, left in runs:
            own = yours.get(rid) is not None
            notes.append(f"run {_run_name(rid)}: " + ("series left out (" + ", ".join(_first([plain_name(n) for n in sorted(left)])) + "); "
                         + ("compared with your card" if own else "result hash not recomputed")
                         if left else "card and result hash checked" + (", and compared with your card" if own else "")))
    bare = [r for r in runs if yours.get(r[0]) is None]
    if code == OK and bare:  # figures checked against the bundle's own record only
        one = f"your card was compared with {_run_name(mine['run_id'])} only; " if mine is not None else ""
        if any(r[-1] for r in bare):
            return NOT_CHECKED, f"{one}{FIGURES_NOT_CHECKED}; {UNREGISTERED}."
        line += f" ({one}{UNREGISTERED})"
    return code, line


# ---- the record link and the ledger (qw-ledger-v1, as lib/ledger/merkle.ts on the server) ----

def _js_number(x) -> str:
    """A number as JavaScript's JSON.stringify writes it, so the leaf matches the server's byte for byte."""
    if isinstance(x, int):
        return str(x)
    if not math.isfinite(x):
        return "null"
    if x == 0:
        return "0"
    t = Decimal(repr(abs(x))).as_tuple()
    digits, exp = list(t.digits), t.exponent
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exp += 1
    s, k = "".join(map(str, digits)), len(digits)
    n = exp + k
    if k <= n <= 21:
        out = s + "0" * (n - k)
    elif 0 < n <= 21:
        out = s[:n] + "." + s[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * -n + s
    else:
        e = n - 1
        out = s[0] + ("." + s[1:] if k > 1 else "") + "e" + ("+" if e >= 0 else "-") + str(abs(e))
    return ("-" if x < 0 else "") + out


def canonical_js(v) -> str:
    """The server's canonicalJson: keys sorted at every level (UTF-16 order, as JavaScript sorts), no whitespace."""
    if v is None or isinstance(v, (bool, str)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (int, float)):
        return _js_number(v)
    if isinstance(v, list):
        return "[" + ",".join(canonical_js(x) for x in v) + "]"
    if isinstance(v, dict):
        keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canonical_js(v[k]) for k in keys) + "}"
    raise ValueError("a row value has no JSON form")


def _sha(*parts: bytes) -> bytes:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.digest()


def leaf_hash(table: str, row_salt: bytes, row: dict) -> str:
    if len(row_salt) != 32:
        raise ValueError("a row has no 32-byte row_salt")
    return _sha(table.encode(), b"\x00", row_salt, canonical_js(row).encode()).hex()


def root_from_path(leaf: str, path: list) -> str:
    h = _sha(b"\x00", bytes.fromhex(leaf))
    for step in path:
        sib = bytes.fromhex(step["hash"])
        h = _sha(b"\x01", h, sib) if step["side"] == "right" else _sha(b"\x01", sib, h)
    return h.hex()


def chain_root(prev_root: str, leaves_root: str) -> str:
    return _sha(bytes.fromhex(prev_root), bytes.fromhex(leaves_root)).hex()


def _field_diffs(row: dict, card: dict, prefix: str = "") -> list[str]:
    """Row fields the card also shows, with a different value (fields only the row has, e.g. first_at, are skipped)."""
    out = []
    for k in sorted(row):
        if not isinstance(card, dict) or k not in card:
            continue
        name = prefix + k
        if isinstance(row[k], dict) and isinstance(card[k], dict):
            out += _field_diffs(row[k], card[k], name + ".")
        elif canonical_js(row[k]) != canonical_js(card[k]):
            out.append(plain_name(name))
    return out


def _get_json(url: str, opener):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "qwk"})
    try:
        with opener(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise _fetch_failed(f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise _fetch_failed(str(getattr(e, "reason", None) or e))
    except ValueError:
        raise _fetch_failed("the answer isn't JSON")


PRIVATE = ("This record page carries private fields; QuantWright's record pages never do. Nothing was "
           "compared.")
OWNER_ROW = "qw-owner-row-1"
ROW_NOT_REBUILT = ("the fingerprint is in the published root; it was NOT rebuilt from your row, because QuantWright left {n} of its fields "
                   "out under the data's licence: {names}")


def _has_key(v, key: str) -> bool:
    if isinstance(v, dict):
        return key in v or any(_has_key(x, key) for x in v.values())
    if isinstance(v, list):
        return any(_has_key(x, key) for x in v)
    return False


def _has_private(doc) -> bool:
    """A `row_salt` anywhere on the page, or the row in its ledger block."""
    led = doc.get("ledger") if isinstance(doc, dict) else None
    return (isinstance(led, dict) and "row" in led) or _has_key(doc, "row_salt")


def _owner_row(path: Path) -> tuple[dict, dict]:
    """(the card, its qw-owner-row-1 block) from a card export."""
    try:
        c = json.loads(Path(path).read_text(encoding="utf-8"))
        own = c["ledger"]
        if own.get("schema") != OWNER_ROW or not all(k in own for k in ("table", "row", "row_salt")):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(f"Couldn't read the card export {Path(path).name} (it needs a ledger block in the {OWNER_ROW} "
                      "shape: table, row, row_salt). Nothing was compared.")
    return c, own


def verify_record(url: str, opener=None, base: str | None = None, card_export: Path | None = None
                  ) -> tuple[int, str]:
    """(exit code, the one line). Raises Refused (exit 2) when something can't be fetched or read. The home is
    QW_SERVER_URL when set, else production."""
    from .server import server_base
    base = base or server_base()
    opener = opener or urllib.request.urlopen
    u, home = urllib.parse.urlparse(url), urllib.parse.urlparse(base)
    if u.scheme != home.scheme or u.netloc != home.netloc:  # the ledger is ours; a record link must be ours too
        raise _fetch_failed(f"not a {home.netloc} record link")
    export = _owner_row(card_export) if card_export else None
    doc = _get_json(url, opener)
    if _has_private(doc):
        raise Refused(PRIVATE)
    try:
        led = doc["ledger"]
        if led.get("method") != LEDGER_METHOD:
            raise _fetch_failed(f"the record uses {plain_name(led.get('method'), 'another method')}, not {LEDGER_METHOD}")
        leaf, root, day = str(led["leaf"]), str(led["root"]), plain_name(led["day"], "its day")
        leaves_root = root_from_path(leaf, led["path"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _fetch_failed("the record isn't in the qw-record-2 shape")
    roots = _get_json(base.rstrip("/") + "/api/ledger", opener)
    entry = next((r for r in roots if isinstance(r, dict) and r.get("day") == day), None) if isinstance(roots, list) else None
    if entry is None:
        raise _fetch_failed(f"{day} isn't on {home.netloc}/ledger yet")
    if root != entry.get("root"):
        return _differs(["root"])
    try:
        if chain_root(entry["prev_root"], leaves_root) != entry["root"]:
            return _differs(["path"])
    except (KeyError, TypeError, ValueError):
        raise _fetch_failed(f"the ledger entry for {day} can't be read")
    if export:
        c, own = export
        try:
            mine = leaf_hash(own["table"], bytes.fromhex(own["row_salt"]), own["row"])
        except (TypeError, ValueError):
            raise Refused(f"Couldn't read the card export {Path(card_export).name} (its row_salt or row can't be "
                          "hashed). Nothing was compared.")
        withheld = own.get("withheld") or []
        if mine != leaf and not withheld:
            return _differs(["leaf"])
        fields = _field_diffs(own["row"], {k: v for k, v in c.items() if k != "ledger"})
        if fields:
            return _differs(_first(fields))
        if withheld:
            return NOT_CHECKED, ROW_NOT_REBUILT.format(n=len(withheld), names=", ".join(plain_name(str(w)) for w in withheld))
    return OK, MATCHES + (" (its timestamp anchor is not checked yet)" if led.get("anchor") else " (not anchored yet)")


def run(target: str, data: list, opener=None, card_export: str | None = None, notes: list | None = None
        ) -> tuple[int, str]:
    """`qwk verify` for a bundle or a record link. `notes` (a list) gets the details behind the line."""
    if target.startswith(("https://", "http://")):
        return verify_record(target, opener, card_export=Path(card_export) if card_export else None)
    if not data:
        raise Refused("qwk verify bundle.zip needs --data <your copy of the data>. Nothing was compared.")
    mine = None
    if card_export:  # a bundle without its series: your own card, recomputed from your data and the trades
        try:
            mine = json.loads(Path(card_export).read_text(encoding="utf-8"))
            if not isinstance(mine, dict) or not isinstance(mine.get("series") or {}, dict):
                raise ValueError
        except (OSError, ValueError):
            raise Refused(f"Couldn't read your card {Path(card_export).name} as JSON. Nothing was compared.")
    return verify_bundle(Path(target), data, mine, notes)
