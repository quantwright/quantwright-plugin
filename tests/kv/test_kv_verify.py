# SPDX-License-Identifier: MIT
"""`qwk verify bundle.zip --data <copy>` and `qwk verify <record-url>`. One line out:
"matches" or "differs at <field or leaf month>". HTTP is stubbed; no request leaves the machine, and none asks for a
price. Synthetic data only."""
from __future__ import annotations

import copy
import io
import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from quantwright import card, cli, commitment, records, verify

BASE = commitment.BASE_URL
URL = BASE + "/r/rec_fixture"
LEDGER = BASE + "/api/ledger"
SEED = "595ad3c91c1ff426965597023568f3e48cbb8c7b73edb3c2437a9dbae3bb1e43"  # lib/ledger/merkle.ts LEDGER_SEED

# Computed once by the server's own lib/ledger/merkle.ts (node) on this row, salt 0x11 * 32, and four other
# leaves 0xaa.., 0xbb.., 0xcc.., 0xdd..: the kit's verifier must reach the same bytes.
ROW = {"kind": "registration", "study": "mes-orb", "n": 12, "dsr": 0.41, "tiny": 1e-7, "big": 1e21,
       "mid": 123456789.125, "neg": -0.000001, "first_at": "2026-12-01T10:00:00.000Z", "note": "café \"q\"\n",
       "nested": {"b": 1.5, "a": [1, 2.0, None, True]}}
CANON = ('{"big":1e+21,"dsr":0.41,"first_at":"2026-12-01T10:00:00.000Z","kind":"registration","mid":123456789.125,'
         '"n":12,"neg":-0.000001,"nested":{"a":[1,2,null,true],"b":1.5},"note":"café \\"q\\"\\n","study":"mes-orb",'
         '"tiny":1e-7}')
SALT = "11" * 32
LEAF = "f3c417b0659b49ea78b70c2abdf45653ef6a7d396a4b2538632dcac433446dfe"
PATH = [{"side": "left", "hash": "ffff4036575d45d080d92233ac4a2e54f5df02c431d1512bcd496797aff093aa"}]
BB_PATH = [{"side": "left", "hash": "e0bb82791bae3c50bd9c20fa4ccdcb8064a56e5c12bc69b07e6712ac9b4429e6"},
           {"side": "right", "hash": "2c37c5cacd334ac863756947650e18cfab41f61b0cf84b28342489292060ba4f"},
           {"side": "right", "hash": "0370f07dd7f0d4119af45cabec46294448e2fee93b28386b5b6b0ed0fea1d3e3"}]
LEAVES_ROOT = "f5499c1f596d66ceea85d8056eeead702bde4429dfd31ebbe4d07a98aff0a17f"
ROOT = "eae18c464854664bbc9009fc42a8b291d35ee31c94ffc56438178e6ea2e332d2"
DAY = "2026-12-01"
PRICE_WORDS = ("price", "bars", "quote", "ohlc", "candle", "tiingo", "databento", "polygon", "/data")


class Stub:
    """urllib's opener, stubbed: serves fixed JSON by URL and remembers every URL asked for."""

    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=None):
        self.urls.append(req.full_url)
        if req.full_url not in self.routes:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        body = self.routes[req.full_url]
        if isinstance(body, Exception):
            raise body
        return io.BytesIO(json.dumps(body).encode())


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a real request was made")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def _record(over=None, card=True):
    """The public record page (qw-record-2): the leaf, its path and root; never the row or its salt."""
    led = {"method": "qw-ledger-v1", "table": "registrations", "leaf": LEAF, "day": DAY, "path": PATH, "root": ROOT}
    led.update(over or {})
    doc = {"ledger": led}
    if card:
        doc["card"] = {"title": "ORB on MES", "dsr": 0.41, "n": 12}
    return doc


def _stub(record=None, roots=None):
    return Stub({URL: record or _record(),
                 LEDGER: roots if roots is not None else [
                     {"day": DAY, "root": ROOT, "prev_root": SEED, "published_at": "2026-12-02T00:07:00.000Z"}]})


def _export(tmp: Path, card_over=None, row=None, salt=SALT) -> Path:
    """The owner's card export: the card plus its qw-owner-row-1 ledger block."""
    c = dict(copy.deepcopy(ROW), title="ORB on MES", series={})
    c.update(card_over or {})
    c["ledger"] = {"schema": "qw-owner-row-1", "table": "registrations", "row": row or copy.deepcopy(ROW),
                   "row_salt": salt}
    p = tmp / "card-export.json"
    p.write_text(json.dumps(c))
    return p


def run(argv, opener=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, opener=opener)), out.getvalue(), err.getvalue()


# ---- the ledger arithmetic matches the server's ----

def test_leaf_path_and_root_equal_the_servers_merkle_ts():
    assert verify.canonical_js(ROW) == CANON
    assert verify.leaf_hash("registrations", bytes.fromhex(SALT), ROW) == LEAF
    assert verify.root_from_path(LEAF, PATH) == LEAVES_ROOT
    assert verify.root_from_path("bb" * 32, BB_PATH) == LEAVES_ROOT
    assert verify.chain_root(SEED, LEAVES_ROOT) == ROOT


@pytest.mark.parametrize("x, js", [(1.0, "1"), (0.5, "0.5"), (1e-7, "1e-7"), (0.00001, "0.00001"), (1e16, "10000000000000000"),
                                   (1e21, "1e+21"), (-2.5e-9, "-2.5e-9"), (123.456, "123.456"), (0.0, "0")])
def test_numbers_are_written_as_javascript_writes_them(x, js):
    assert verify.canonical_js(x) == js


# ---- qwk verify <record-url> (the public page carries no row and no salt) ----

def test_a_fixture_record_matches_and_asks_for_nothing_but_the_record_and_the_ledger():
    s = _stub()
    code, out, err = run(["verify", URL], s)
    assert (code, out, err) == (0, "matches (not anchored yet)\n", "")
    assert s.urls == [URL, LEDGER]  # no request fetches a price
    assert not any(w in u.lower() for u in s.urls for w in PRICE_WORDS)


def test_an_anchor_is_named_as_not_checked_never_as_anchored():
    code, out, _ = run(["verify", URL], _stub(_record({"anchor": {"kind": "ots", "proof": "00"}})))
    assert (code, out) == (0, "matches (its timestamp anchor is not checked yet)\n")
    assert "anchored" not in out


@pytest.mark.parametrize("private", [
    {"row_salt": SALT},
    {"row": ROW},
])
def test_a_page_carrying_the_row_or_its_salt_is_refused(private):
    # must-fail: row_salt is never public; a page that serves it or the row is refused
    s = _stub(_record(private))
    code, out, err = run(["verify", URL], s)
    assert (code, out) == (2, "")
    assert err == "This record page carries private fields; QuantWright's record pages never do. Nothing was compared.\n"
    assert s.urls == [URL]  # nothing else is asked for


def test_a_salt_anywhere_on_the_page_is_refused():
    doc = _record()
    doc["card"]["extra"] = {"row_salt": SALT}
    assert run(["verify", URL], _stub(doc))[0] == 2


def test_a_wrong_root_or_path_is_named():
    assert run(["verify", URL], _stub(_record({"root": "00" * 32})))[:2] == (1, "differs at root\n")
    assert run(["verify", URL], _stub(_record({"leaf": "ee" * 32})))[:2] == (1, "differs at path\n")
    roots = [{"day": DAY, "root": "00" * 32, "prev_root": SEED, "published_at": "2026-12-02T00:07:00.000Z"}]
    assert run(["verify", URL], _stub(roots=roots))[:2] == (1, "differs at root\n")


def test_the_owners_export_rebuilds_the_public_leaf(tmp_path):
    code, out, _ = run(["verify", URL, "--card", str(_export(tmp_path))], _stub(_record(card=False)))  # card is optional
    assert (code, out) == (0, "matches (not anchored yet)\n")


def test_an_edited_export_row_or_salt_differs_at_leaf(tmp_path):
    row = dict(copy.deepcopy(ROW), dsr=0.52)
    assert run(["verify", URL, "--card", str(_export(tmp_path, {"dsr": 0.52}, row=row))], _stub())[:2] == \
        (1, "differs at leaf\n")
    assert run(["verify", URL, "--card", str(_export(tmp_path, salt="22" * 32))], _stub())[:2] == (1, "differs at leaf\n")


def test_one_changed_card_field_is_named(tmp_path):
    code, out, _ = run(["verify", URL, "--card", str(_export(tmp_path, {"dsr": 0.52}))], _stub())
    assert (code, out) == (1, "differs at dsr\n")
    code, out, _ = run(["verify", URL, "--card", str(_export(tmp_path, {"nested": {"b": 1.5, "a": [1, 2, None, False]}}))],
                       _stub())
    assert (code, out) == (1, "differs at nested.a\n")


def test_an_export_without_the_owner_block_is_refused(tmp_path):
    p = tmp_path / "card.json"
    p.write_text(json.dumps({"title": "x", "ledger": {"table": "registrations"}}))
    code, _, err = run(["verify", URL, "--card", str(p)], _stub())
    assert code == 2 and "qw-owner-row-1" in err and err.endswith("Nothing was compared.\n")


def test_fetch_failures_say_nothing_was_compared():
    s = Stub({URL: urllib.error.URLError("no route to host")})
    code, out, err = run(["verify", URL], s)
    assert (code, out) == (2, "") and err == "Couldn't fetch the record (no route to host). Nothing was compared.\n"
    code, _, err = run(["verify", URL], Stub({}))
    assert code == 2 and err == "Couldn't fetch the record (HTTP 404). Nothing was compared.\n"
    code, _, err = run(["verify", URL], _stub(roots=[]))
    assert code == 2 and err == f"Couldn't fetch the record ({DAY} isn't on quantwright.com/ledger yet). Nothing was compared.\n"


def test_a_link_off_our_site_is_refused_before_any_request():
    s = _stub()
    code, _, err = run(["verify", "https://example.invalid/r/rec_fixture"], s)
    assert code == 2 and s.urls == []
    assert err == "Couldn't fetch the record (not a quantwright.com record link). Nothing was compared.\n"


# ---- qwk verify bundle.zip --data <copy> ----

def _bars_csv(path: Path, bump: str | None = None) -> Path:
    import datetime as dt
    rows, d = [], dt.date(2024, 1, 2)
    while d <= dt.date(2024, 3, 29):
        if d.weekday() < 5:
            close = 100 + (d.toordinal() % 7) * 0.25 + (0.25 if d.isoformat() == bump else 0)
            rows.append(f"{d.isoformat()},100,101,99,{close},1000\n")
        d += dt.timedelta(days=1)
    path.write_text("session_date,open,high,low,close,volume\n" + "".join(rows))
    return path


def _bundle(tmp: Path, edit=None) -> tuple[Path, Path]:
    t = tmp / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 25)))
    code = tmp / "rule.py"
    code.write_text("x = 1\n", newline="\n")
    data = _bars_csv(tmp / "bars.csv")
    rid = records.record("v1", "s", trades=t, capital=1e4, mode=3, lab=tmp)
    cd = card.from_record(rid, lab=tmp)
    m = {"ds_id": "ds_sim", "symbol": "SIM-1", "version": 1, "source": "synthetic", "licence_row": "sim"}
    rec = commitment.make("s", cd, [(card.read_bars(data), m)], [code], lab=tmp, params={"n": 1})
    parts = {"bundle.json": {"schema": "qw-bundle-1", "record": rec, "salt": commitment.salt("s", tmp).hex(),
                             "datasets": [{"ds_id": "ds_sim", "symbol": "SIM-1", "root_extra": None}]},
             "card.json": cd, "code/rule.py": "x = 1\n"}
    if edit:
        edit(parts)
    z = tmp / "bundle.zip"
    with zipfile.ZipFile(z, "w") as f:
        for name, v in parts.items():
            f.writestr(name, v if isinstance(v, str) else json.dumps(v))
    return z, data


def test_a_bundle_with_the_same_data_matches(tmp_path):
    z, data = _bundle(tmp_path)
    code, out = run(["verify", str(z), "--data", str(data)])[:2]
    assert code == 0 and out.startswith("matches (no registered commitment was checked")


def test_one_edited_data_leaf_names_its_month(tmp_path):
    z, _ = _bundle(tmp_path)
    edited = _bars_csv(tmp_path / "copy.csv", bump="2024-02-14")  # one tick on one day
    code, out, _ = run(["verify", str(z), "--data", str(edited)])
    assert (code, out) == (1, "differs at 2024-02\n")


@pytest.mark.parametrize("edit, field", [
    (lambda p: p["card.json"]["metrics"].update(sharpe=9.99), "result_hash"),
    (lambda p: p["bundle.json"]["record"]["manifest"]["params"].update(n=2), "run_commitment"),
    (lambda p: p.update({"code/rule.py": "x = 2\n"}), "code_hash"),
    (lambda p: p.update({"costs.toml": "[slippage]\n"}), "costs_sha256"),
])
def test_one_changed_field_is_named(tmp_path, edit, field):
    z, data = _bundle(tmp_path, edit)
    assert run(["verify", str(z), "--data", str(data)])[:2] == (1, f"differs at {field}\n")


def test_a_bundle_needs_the_data_and_a_readable_zip(tmp_path):
    z, _ = _bundle(tmp_path)
    code, _, err = run(["verify", str(z)])
    assert code == 2 and err == "qwk verify bundle.zip needs --data <your copy of the data>. Nothing was compared.\n"
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    code, _, err = run(["verify", str(bad), "--data", str(tmp_path / "bars.csv")])
    assert code == 2 and err.startswith("Couldn't read the bundle (") and err.endswith("Nothing was compared.\n")


def test_the_local_log_check_is_unchanged(tmp_path):
    records.record("v1", "s", lab=tmp_path)
    code, out, _ = run(["verify", str(tmp_path)])
    assert code == 0 and out.startswith("No edit found in the 1 lines here")  # the wording


def test_no_line_says_verified(tmp_path):
    z, data = _bundle(tmp_path)
    lines = [run(["verify", str(z), "--data", str(data)])[1], run(["verify", URL], _stub())[1],
             run(["verify", URL], _stub(_record({"root": "00" * 32})))[1]]
    assert not any("verified" in x.lower() for x in lines)


def test_kit_rc2_a_record_link_on_the_set_server_is_fetched(monkeypatch):
    """The record check's home is QW_SERVER_URL when set (stub opener; nothing leaves)."""
    monkeypatch.setenv("QW_SERVER_URL", "http://127.0.0.1:9")
    url = "http://127.0.0.1:9/r/rec_fixture"
    s = Stub({url: urllib.error.URLError("no route to host")})
    with pytest.raises(verify.Refused) as e:
        verify.verify_record(url, s)
    assert s.urls == [url] and "no route to host" in str(e.value)
