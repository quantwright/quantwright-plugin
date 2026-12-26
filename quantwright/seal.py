# SPDX-License-Identifier: MIT
"""Sealed at download, the kit half. The requests to our server and its answers are in "the server client" below.

`qwk data fetch databento:<symbol> --seal <date> --study <id>` asks Databento for two ranges after one approval of the
whole quote. Bars before the seal date land in raw/ in clear and go through the one gate into the catalogue. Bars at or
after it are encrypted in memory (libsodium secretbox, a fresh 32-byte key) and only the ciphertext is written to
raw/. The key goes to our server with the study id and the `data_commitment` (over the pre-seal leaves), and
nothing else. This machine never writes the key down.

`qwk unseal <study>` asks the server for the key. The server answers `pending_confirmation` with the human-key URL until
you confirm with your passkey, then releases the key once and records the spend in `holdout_spends`. qwk then
decrypts once. A second open is "already released".

Only a Databento fetch through qwk is sealed at download. A file you or your agent fetched can only
be self-sealed: `qwk data add <file> --seal <date> --study <id>` records the date and holds no key. `--seal` refuses when
clear bars from the seal date on already sit in raw/. Never over a TradingView export (the add path routes those away
before anything is kept).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import shutil
import tempfile
import urllib.request
from decimal import Decimal
from pathlib import Path

from nacl.exceptions import CryptoError
from nacl.secret import SecretBox
from nacl.utils import random as nacl_random

from . import commitment
from .hiddenyears import TWO_SEALS, note_seal
from .lab.common import find_lab
from .server import NoAnswer, ask
from .util import NOT_CHECKED, OK, Refused, file_sha256, in_homes, one_line, qwk_home, qwk_homes, say_once, shown, utcnow

NS = 10**9
# The CSV encoding pinned so two fetches of one range are the same bytes. Databento's `DBNStore.to_csv` options:
# prices as exact decimal strings (not floats, not 1e-9 integers), timestamps as ISO 8601 UTC to the nanosecond, the
# symbol column mapped on. Column order is the DBN schema's own, with `symbol` last; it is checked, not chosen.
CSV_OPTIONS = {"price_type": "decimal", "pretty_ts": True, "map_symbols": True}
OHLCV_HEADER = "ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"
BAD_COLUMNS = ("Databento's CSV columns are not the ones qwk pins, so the download can't be made the same twice. "
               "Nothing after {date} was saved.")
SEAL_ROUTE = "/api/kit/seals"
OPEN_ROUTE = "/api/kit/seals/open"

# The failure lines, the card line and the rules.
SEALED = "sealed until you open it"
UNREACHABLE_AT_FETCH = ("Our server is unreachable, so the hidden years can't be sealed. Nothing after {date} was saved; "
                        "try again later.")
ALREADY_RELEASED = "You opened these hidden years on {opened}. They stay open; a new seal needs new data after {end}."
DECRYPT_FAILS = ("The sealed file doesn't match its key (it may have been edited). Nothing was opened, and nothing was "
                 "spent.")
CARD_OPENED = "Hidden years sealed at download on {sealed}; opened once on {opened}, confirmed with your passkey."
CARD_CAVEAT = "Sealing stops your assistant reading them by accident; it can't stop a copy you download elsewhere."
DIFFERS = "The data or code differs from what you registered ({which}). The hold-out was not opened and nothing was spent."

VENDOR_ONLY = "Only a Databento download through qwk can be sealed at download. Nothing was downloaded."
CLEAR_IN_RAW = ("Clear bars for {symbol} from {date} on are already in raw/ ({where}), so they can't be sealed. "
                "Nothing was downloaded.")
SEAL_RANGE = "--seal must be a date after --start and before --end. Nothing was downloaded."
BAD_DATE = "--seal takes a date as YYYY-MM-DD. Nothing was done."
BAD_STUDY = "A study id is needed (letters, digits, - and _). Nothing was done."
ALREADY_SEALED = "Study {study} already has hidden years from {date}. Nothing was done."
NO_SEAL = "No sealed download for study {study} on this machine. Nothing was opened."
PENDING = ("pending_confirmation: confirm with your passkey at\n{url}\nthen run `qwk unseal {study}` again. "
           "Nothing was decrypted.")
UNREACHABLE_OPEN = "Our server is unreachable. Nothing was opened, and nothing was spent."
NO_ANSWER_AT_FETCH = ("Our server's answer didn't arrive, so the hidden years weren't sealed. Nothing after {date} was saved. Our server may hold "
                      "a key for this study already: if it refuses it next time, use a new study name.")
NO_ANSWER_OPEN = ("Our server's answer didn't arrive. Nothing was decrypted here, but it may have opened the hidden years, and then they are "
                  "spent. Run `qwk unseal {study}` again: it says which.")
KEY_NOT_HERE = ("Our server opened these hidden years on {opened}, but the key never reached this computer. Run `qwk unseal {study}` again with the "
                "same --code files as that time. If it says this again, write to support@quantwright.com: we still hold the key.")
RELEASED_BAD = ("The sealed file doesn't match the key QuantWright released. Nothing was opened; the release is recorded "
                "on our server.")
FETCHED = ("Downloaded {symbol} (${cost}). Bars before {date}: added as {ds} v{v}. Bars from {date} on: {sealed}, in "
           "raw/{f}. QuantWright holds the key; this machine doesn't.")
OPENED = "Opened the hidden years from {date}: raw/{f}. Add them with `qwk data add {path} --recipe databento_csv`."
MALFORMED_N = ("Our server's answer was not understood (sealed_study_n is not a whole number from 1 up). "
               "Nothing after {date} was saved.")
CARD_SEALED = "Hidden years sealed at download on {sealed}; " + SEALED + "."
SELF_SEALED = ("Hidden years from {date} on: self-sealed. Only the date is recorded: the bars are not encrypted, and "
               "QuantWright holds no key and can't attest it.")  # never the server-sealed wording
SELF_ADD_ONLY_FILE = ("--seal on `qwk data add` takes one file you already have; it is self-sealed. To seal at download, "
                      "use `qwk data fetch databento:<symbol> --seal <date>`. Nothing was added.")


def ordinal(n: int) -> str:
    """1 -> 1st, 2 -> 2nd, 11 -> 11th, 22 -> 22nd (the server's own `ordinal` in sealKeys.ts)."""
    t = n % 100
    return f"{n}{'th' if 11 <= t <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def nth(n: int) -> str:
    """The server's SEAL_TEXT.nth."""
    return f"your {ordinal(n)} sealed study"


def _study_n(res: dict):
    """The answer's `sealed_study_n`: None when an older server left it out; ValueError when it is not an int >= 1."""
    if "sealed_study_n" not in res:
        return None
    n = res["sealed_study_n"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError
    return n


# ---------------------------------------------------------------- the local seal records ($QWK_HOME/seals/)


def _home(home) -> Path:
    return Path(home) if home else qwk_home()


def _dir(home) -> Path:
    return _home(home) / "seals"


def _study(s: str | None) -> str:
    if not s or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", s):
        raise Refused(BAD_STUDY)
    return s


def _seal_date(s: str | None) -> tuple[str, int]:
    try:
        d = dt.date.fromisoformat(str(s))
    except ValueError:
        raise Refused(BAD_DATE)
    return d.isoformat(), int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) * NS


def load(study: str, home=None, lab=None) -> dict | None:
    """A study's seal, from every folder qwk reads (util.qwk_homes). Of two, the earlier date holds."""
    got = _of(study, qwk_homes(home, lab))
    if len({r["seal_date"] for r in got}) > 1:
        say_once(TWO_SEALS.format(study=study, a=got[0]["seal_date"], b=got[-1]["seal_date"]))
    return got[0] if got else None


def _of(study: str, homes: list[Path]) -> list[dict]:
    """A study's seals, the earliest date first; one that was opened stands before its own record from before that."""
    got = [json.loads(p.read_text(encoding="utf-8")) for h in homes if (p := h / "seals" / f"{study}.json").exists()]
    return sorted(got, key=lambda r: (r["seal_date"], not r.get("opened_on")))


def records(home=None) -> list[dict]:
    homes = qwk_homes(home)
    names = sorted({p.name for h in homes for p in (h / "seals").glob("*.json")})
    return [r for n in names for r in {(x["seal_date"], x.get("symbol")): x for x in reversed(_of(n[:-5], homes))}.values()]


def _save(rec: dict, home) -> None:
    d = _dir(home)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rec['study']}.json").write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _today() -> str:
    return utcnow().date().isoformat()


def data_commitment(salt: bytes, data_root: str, sealed_sha256: str) -> str:
    """SHA-256(salt || data_root of the pre-seal leaves || SHA-256 of the sealed file). It binds the key to the
    pre-seal data and the sealed part. The code is a separate field (`code_hash`), checked against what the study
    registered. The salt and data_root stay here."""
    return hashlib.sha256(salt + bytes.fromhex(data_root) + bytes.fromhex(sealed_sha256)).hexdigest()


# ---------------------------------------------------------------- the server client


class HttpSealServer:
    """The two routes of the contract. Tests pass an `opener` that stubs the HTTP; nothing else is sent."""

    def __init__(self, base: str | None = None, env=None, opener=None):
        import os
        self.env = os.environ if env is None else env
        from .server import server_base  # QW_SERVER_URL, else production
        self.base = (base or server_base(self.env)).rstrip("/")
        self.opener = opener or urllib.request.urlopen

    def ready(self) -> None:
        if not self.env.get(commitment.TOKEN_ENV):
            raise Refused(commitment.NO_TOKEN)

    def _post(self, path: str, body: dict) -> dict:
        self.ready()
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode("utf-8"), method="POST", headers={
            "Authorization": "Bearer " + self.env[commitment.TOKEN_ENV], "Content-Type": "application/json",
            "User-Agent": "qwk"})
        return ask(self.opener, req, 20)[1]

    def deposit(self, study_id: str, key_hex: str, data_commitment: str, code_hash: str | None = None) -> dict:
        body = {"study_id": study_id, "key": key_hex, "data_commitment": data_commitment}
        if code_hash is not None:  # only when --code was given at download
            body["code_hash"] = code_hash
        return self._post(SEAL_ROUTE, body)

    def open(self, study_id: str, data_commitment: str, code_hash: str) -> dict:
        return self._post(OPEN_ROUTE, {"study_id": study_id, "data_commitment": data_commitment, "code_hash": code_hash})


def _server(deps):
    return getattr(deps, "seal_server", None) or HttpSealServer(env=deps.env, opener=deps.opener)


# ---------------------------------------------------------------- `qwk data fetch … --seal`


def _same_market(a: str, b: str) -> bool:
    from .data import specs
    return a.upper() == b.upper() or specs.root_of(a) == specs.root_of(b)


def _clear_after(symbols: list[str], date: str, seal_ns: int, home: Path | None) -> str | None:
    """Where clear bars for these symbols from the seal date on already sit in raw/, or None."""
    from .data import catalog

    def raw(name) -> bool:
        return in_homes("raw", str(name), home=home).exists()
    for p in sorted(p for h in qwk_homes(home) for p in (h / "fetches").glob("*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        req = r.get("request") or {}
        if (any(_same_market(s, t) for s in symbols for t in req.get("symbols", []))
                and str(req.get("end", ""))[:10] > date and raw(r.get("raw_sha256"))):
            return f"raw/{r['raw_sha256'][:12]}, a download up to {str(req['end'])[:10]}"
    for rec in records(home):
        if (rec.get("status") == "opened" and any(_same_market(s, rec["symbol"]) for s in symbols)
                and rec["end"] > date and raw(rec.get("opened_file"))):
            return f"raw/{rec['opened_file'][:12]}, opened from study {rec['study']}"
    for ds in catalog.ids(home):
        for m in catalog.versions(ds, home):
            src = (m.get("recipe_run") or m.get("converter") or {}).get("raw_sha256")
            if not (src and raw(src) and any(_same_market(s, m["symbol"]) for s in symbols)):
                continue
            a, _ = catalog.load(ds, m["version"], home, m["data_root"])
            last = int(a["ts"].max()) if "ts" in a else int(a["session_date"].max().astype("datetime64[ns]").astype("int64"))
            if last >= seal_ns:
                return f"raw/{src[:12]}, the source of {ds} v{m['version']}"
    return None


def fetch(a, deps) -> int:
    from . import databento_connector
    vendor, _, syms = a.target.partition(":")
    if vendor != "databento" or not syms:
        raise Refused(VENDOR_ONLY)
    study = _study(a.study)
    date, seal_ns = _seal_date(a.seal)
    if not (str(a.start)[:10] < date < str(a.end)[:10]):
        raise Refused(SEAL_RANGE)
    home = deps.home
    old = load(study, home, a.lab)
    if old:
        raise Refused(ALREADY_SEALED.format(study=study, date=old["seal_date"]))
    symbols = syms.split(",")
    where = _clear_after(symbols, date, seal_ns, home)
    if where:
        raise Refused(CLEAR_IN_RAW.format(symbol=",".join(symbols), date=date, where=where))
    server = _server(deps)
    if hasattr(server, "ready"):
        server.ready()  # no key for our server: refuse before any quote or spend
    req = {"dataset": a.dataset, "symbols": symbols, "schema": a.schema, "start": a.start, "end": a.end,
           "stype_in": a.stype_in}

    def download(client, cost) -> str:
        return _sealed_download(client, req, date, cost, study, a, home, server)

    def quote(client):  # each of the two requests is quoted; the sum is what is approved and re-checked
        return sum((Decimal(str(client.metadata.get_cost(**r))) for r in (dict(req, end=date), dict(req, start=date))),
                   Decimal(0))

    kw = {"client_factory": deps.databento_client} if deps.databento_client is not None else {}
    text = databento_connector.get(req, max_cost=a.max_cost, approval=a.approval, gate=deps.gate, env=deps.env,
                                   kr=deps.keyring, home=home, download=download, quote_fn=quote, **kw)
    print(text, file=deps.out)
    return OK if a.approval else NOT_CHECKED


def _sealed_download(client, req: dict, date: str, cost, study: str, a, home: Path | None, server) -> str:
    from .data import convert, recipes
    raw = _home(home) / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="qwk-seal-", dir=raw.parent))  # private (0700); removed below whatever happens
    try:
        pre_path, post_path = tmp / "pre.csv", tmp / "post.csv"
        client.timeseries.get_range(**dict(req, end=date)).to_csv(str(pre_path), **CSV_OPTIONS)
        client.timeseries.get_range(**dict(req, start=date)).to_csv(str(post_path), **CSV_OPTIONS)
        if str(req.get("schema", "")).startswith("ohlcv"):
            for f in (pre_path, post_path):
                with f.open("rb") as fh:
                    if fh.readline().decode("utf-8", "replace").strip() != OHLCV_HEADER:
                        raise Refused(BAD_COLUMNS.format(date=date))
        post = post_path.read_bytes()
        post_path.unlink()
        try:
            m = convert.add(recipe="databento_csv", input_file=pre_path, home=home)
        except recipes.Questions as q:
            raise Refused(f"qwk couldn't settle the bars before {date} by itself "
                          f"({', '.join(x['key'] for x in q.questions)}). Nothing after {date} was saved.")
        salt = commitment.salt(study, a.lab)
        code = commitment.code_hash(a.code) if a.code else None  # --code stays optional
        key = nacl_random(SecretBox.KEY_SIZE)
        sealed = bytes(SecretBox(key).encrypt(post))
        post = None
        dc = data_commitment(salt, m["data_root"], hashlib.sha256(sealed).hexdigest())
        try:
            res = server.deposit(study, key.hex(), dc, code)
        except OSError as e:
            raise Refused((NO_ANSWER_AT_FETCH if isinstance(e, NoAnswer) else UNREACHABLE_AT_FETCH).format(date=date))
        finally:
            key = None  # deposited or not, this machine keeps no copy
        if res.get("status") != "deposited":
            raise Refused(f"{res.get('error') or 'Our server refused the key.'} Nothing after {date} was saved.")
        try:
            study_n = _study_n(res)
        except ValueError:
            raise Refused(MALFORMED_N.format(date=date))
        name = hashlib.sha256(sealed).hexdigest() + ".sealed"
        (raw / name).write_bytes(sealed)
        _save({"schema": "qw-seal-1", "kind": "sealed", "study": study, "vendor": "databento", "symbols": req["symbols"],
               "symbol": m["symbol"], "ds_id": m["ds_id"], "version": m["version"], "seal_date": date,
               **({"lab": str(root)} if (root := find_lab(Path.cwd())) else {}), "end": str(req["end"])[:10], "sealed_on": _today(), "sealed_file": name,
               "sealed_sha256": hashlib.sha256(sealed).hexdigest(), "data_root": m["data_root"], "code_hash": code,
               "status": "sealed", "deposited_at": res.get("deposited_at"), "opened_on": None, "released_at": None,
               "opened_file": None, "sealed_study_n": study_n}, home)
        note_seal(study)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return FETCHED.format(symbol=",".join(req["symbols"]), cost=cost, date=date, ds=m["ds_id"], v=m["version"],
                          sealed=SEALED, f=name[:12])


# ---------------------------------------------------------------- `qwk unseal <study>`


def unseal(a, deps) -> int:
    from .data import catalog
    study = _study(a.study)
    home = deps.home
    rec = load(study, home, a.lab)
    if not rec or rec.get("kind") != "sealed":
        raise Refused(NO_SEAL.format(study=study))
    if rec["status"] == "opened":
        raise Refused(ALREADY_RELEASED.format(opened=rec["opened_on"], end=rec["end"]))
    f = in_homes("raw", rec["sealed_file"], home=home, lab=a.lab)
    if not f.exists() or file_sha256(f) != rec["sealed_sha256"]:
        raise Refused(DECRYPT_FAILS)  # checked before any request: nothing is released or spent
    salt = commitment.salt(study, a.lab, create=False)
    roots = [m["data_root"] for m in catalog.versions(rec["ds_id"], home)]  # without its data, the check below says what differs
    bars, m = catalog.load(rec["ds_id"], rec["version"], home, rec["data_root"] if rec["data_root"] in roots else None)
    root, _ = catalog.data_root(bars, m["symbol"], m.get("root_extra"))
    code = commitment.code_hash(a.code or [])
    which = [w for w, same in (("data", root == rec["data_root"]),
                               ("code", rec.get("code_hash") in (None, code))) if not same]
    if which:
        raise Refused(DIFFERS.format(which=" and ".join(which)))
    try:
        res = _server(deps).open(study, data_commitment(salt, root, rec["sealed_sha256"]), code)
    except OSError as e:
        raise Refused(NO_ANSWER_OPEN.format(study=study) if isinstance(e, NoAnswer) else UNREACHABLE_OPEN)
    st = res.get("status")
    if st == "pending_confirmation":
        print(PENDING.format(url=res.get("url"), study=study), file=deps.out)
        return NOT_CHECKED
    if st == "already_released":
        raise Refused(KEY_NOT_HERE.format(opened=str(res.get("released_at") or "")[:10], study=study))  # opened here: said above, from the record
    if st in ("commitment_mismatch", "code_mismatch"):  # the server's two checks, (a) the data and (b) the code
        raise Refused(DIFFERS.format(which="data" if st == "commitment_mismatch" else "code"))
    if st != "released":
        raise Refused(f"{res.get('error') or 'Our server refused.'} Nothing was opened.")
    try:
        key = bytes.fromhex(str(res.get("key")))
        if len(key) != SecretBox.KEY_SIZE:
            raise ValueError
        plain = SecretBox(key).decrypt(f.read_bytes())
    except (ValueError, CryptoError):
        raise Refused(RELEASED_BAD)
    finally:
        key = None
    name = hashlib.sha256(plain).hexdigest()
    opened = _home(home) / "raw" / name
    opened.parent.mkdir(parents=True, exist_ok=True)
    opened.write_bytes(plain)
    rec.update(status="opened", opened_on=_today(), released_at=res.get("released_at"), opened_file=name)
    try:  # the key is released once and is already decrypted: a malformed count must not lose it, so it is only not stored
        rec["sealed_study_n"] = _study_n(res) or rec.get("sealed_study_n")
    except ValueError:
        pass
    _save(rec, home)
    print(OPENED.format(date=rec["seal_date"], f=name[:12], path=shown(opened)), file=deps.out)
    print(card_footer(study, home, a.lab)["text"], file=deps.out)
    return OK


# ---------------------------------------------------------------- self-sealed adds, the catalogue lines, the card


def add_self_sealed(a, deps, data_fn) -> int:
    """`qwk data add <file> --seal <date> --study <id>`: the add as usual, then a self-seal record (no key, no request) for the
    dataset it added or found in the catalogue (`a.added`)."""
    study = _study(a.study)
    date, _ = _seal_date(a.seal)
    if not a.file or not Path(a.file).is_file():
        raise Refused(SELF_ADD_ONLY_FILE)
    home = deps.home
    old = load(study, home, getattr(a, "lab", None))
    if old:
        raise Refused(ALREADY_SEALED.format(study=study, date=old["seal_date"]))
    sha = file_sha256(Path(a.file))
    code = data_fn(a, deps)
    found = getattr(a, "added", None)
    if code != OK or found is None:  # nothing was catalogued (not bars): nothing to seal
        return code
    _save({"schema": "qw-seal-1", "kind": "self", "study": study, "symbol": found["symbol"], "ds_id": found["ds_id"],
           "version": found["version"], "data_root": found["data_root"], "seal_date": date, "recorded_on": _today(), "made_by": found["made_by"],
           "file_sha256": sha, **({"lab": str(root)} if (root := find_lab(Path.cwd())) else {})}, home)
    note_seal(study)
    if not a.json:
        print(SELF_SEALED.format(date=date), file=deps.out)
        print(f"Log this study's runs with `qwk run --study {study}`: a run that reads them is told so, and the look is logged. "
              "They open once: end every run before that date until the user has said yes to opening them.", file=deps.out)
    return code


def catalogue_lines(home=None, ds: str | None = None) -> list[str]:
    out = []
    for rec in records(home):
        if ds and rec.get("ds_id") != ds:
            continue
        head = f"{rec['ds_id']} {one_line(rec['symbol'])} (study {rec['study']}): "
        if rec["kind"] == "self":
            out.append(head + SELF_SEALED.format(date=rec["seal_date"]))
        elif rec["status"] == "opened":
            out.append(head + f"hidden years from {rec['seal_date']} opened on {rec['opened_on']}.")
        else:
            out.append(head + f"bars from {rec['seal_date']} {SEALED}.")
    return out


def card_footer(study: str, home=None, lab=None) -> dict | None:
    """The card's one footer line for a study's hidden years, or None when it has none."""
    rec = load(study, home, lab) if study and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", study) else None
    if not rec:
        return None
    if rec["kind"] == "self":
        return {"status": "self-sealed", "seal_date": rec["seal_date"], "text": SELF_SEALED.format(date=rec["seal_date"])}
    if rec["status"] == "opened":
        text = CARD_OPENED.format(sealed=rec["sealed_on"], opened=rec["opened_on"])
    else:
        text = CARD_SEALED.format(sealed=rec["sealed_on"])
    out = {"status": rec["status"], "seal_date": rec["seal_date"]}
    n = rec.get("sealed_study_n")  # absent in a record from an older server: nothing is shown for it
    if isinstance(n, int) and not isinstance(n, bool) and n >= 1:
        text += f" This is {nth(n)}."
        out.update(sealed_study_n=n, nth=nth(n))
    out["text"] = text + " " + CARD_CAVEAT
    return out


def run(a, deps, data_fn) -> int:
    """The seal commands' block of cli.py."""
    if a.cmd == "unseal":
        return unseal(a, deps)
    if a.dcmd == "fetch":
        return fetch(a, deps)
    if a.dcmd == "add":
        return add_self_sealed(a, deps, data_fn)
    code = data_fn(a, deps)  # `data ls` / `data describe`, then what is sealed
    for line in catalogue_lines(deps.home, getattr(a, "ds", None)):
        print(line, file=deps.out)
    return code
