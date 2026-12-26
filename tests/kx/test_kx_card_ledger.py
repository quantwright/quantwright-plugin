# SPDX-License-Identifier: MIT
"""The card export's `ledger` slot (`qw-owner-row-1`). Today the kit has no server answer,
so the answer is stubbed: a real card made by `card.build`, a stubbed owner-row block, a stubbed record page and
ledger. No request leaves the machine."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from quantwright import card, cli, commitment, verify

BASE = commitment.BASE_URL
URL = BASE + "/r/rec_kx"
LEDGER = BASE + "/api/ledger"
SALT = "5a" * 32
PREV = "ab" * 32
DAY = "2026-12-02"


class Stub:
    def __init__(self, routes):
        self.routes, self.urls = routes, []

    def __call__(self, req, timeout=None):
        self.urls.append(req.full_url)
        if req.full_url not in self.routes:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return io.BytesIO(json.dumps(self.routes[req.full_url]).encode())


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a real request was made")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def run(argv, opener=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, opener=opener)), out.getvalue(), err.getvalue()


@pytest.fixture
def made(tmp_path):
    """A real card from a synthetic trade list, as `qwk card --json` writes it."""
    rows = ["entry_ts,exit_ts,side,qty,entry_price,exit_price"]
    for i in range(40):
        d = f"2024-{1 + i // 28:02d}-{1 + i % 28:02d}"
        rows.append(f"{d}T14:30:00,{d}T20:00:00,long,1,{100 + i},{100 + i + (1.5 if i % 3 else -1.0)}")
    (tmp_path / "t.csv").write_text("\n".join(rows) + "\n")
    c = card.build(tmp_path / "t.csv", capital=10000, study="kx", mode=4, title="Synthetic card", lab=tmp_path)
    p = tmp_path / "card.json"
    p.write_text(card.dumps(c))
    return tmp_path, c


def owner_row(c, **over):
    """What the owner's route would return: the private row (fields the card also shows, plus ones only the row has)."""
    row = {"kind": "registration", "title": c["title"], "mode": c["mode"], "first_at": "2026-12-02T10:00:00.000Z"}
    row.update(over)
    return {"schema": "qw-owner-row-1", "table": "registrations", "row": row, "row_salt": SALT}


def serve(block):
    leaf = verify.leaf_hash(block["table"], bytes.fromhex(block["row_salt"]), block["row"])
    root = verify.chain_root(PREV, verify.root_from_path(leaf, []))
    page = {"ledger": {"method": "qw-ledger-v1", "table": block["table"], "leaf": leaf, "day": DAY, "path": [],
                       "root": root}}  # public: no row, no row_salt
    return Stub({URL: page, LEDGER: [{"day": DAY, "root": root, "prev_root": PREV}]})


def attach(tmp, block):
    (tmp / "row.json").write_text(json.dumps(block))
    return run(["card-ledger", str(tmp / "card.json"), str(tmp / "row.json"), "--out", str(tmp / "export.json")])


def test_the_export_carries_the_block_and_verify_reads_it_and_matches(made):
    tmp, c = made
    block = owner_row(c)
    assert attach(tmp, block) == (0, f"Wrote {tmp / 'export.json'}.\n", "")
    export = json.loads((tmp / "export.json").read_text())
    assert export["ledger"] == block and export["title"] == "Synthetic card" and export["mode"] == 4
    code, out, _ = run(["verify", URL, "--card", str(tmp / "export.json")], serve(block))
    assert (code, out) == (0, "matches (not anchored yet)\n")


def test_a_card_field_changed_after_the_server_answered_is_named(made):
    tmp, c = made
    block = owner_row(c)
    attach(tmp, block)
    e = json.loads((tmp / "export.json").read_text())
    e["title"] = "A better card"
    (tmp / "export.json").write_text(json.dumps(e))
    assert run(["verify", URL, "--card", str(tmp / "export.json")], serve(block))[:2] == (1, "differs at title\n")


def test_a_row_changed_in_the_export_no_longer_hashes_to_the_public_leaf(made):
    tmp, c = made
    block = owner_row(c)
    attach(tmp, block)
    e = json.loads((tmp / "export.json").read_text())
    e["ledger"]["row"]["first_at"] = "2026-12-03T10:00:00.000Z"
    (tmp / "export.json").write_text(json.dumps(e))
    assert run(["verify", URL, "--card", str(tmp / "export.json")], serve(block))[:2] == (1, "differs at leaf\n")


@pytest.mark.parametrize("bad", [{"schema": "qw-owner-row-2"}, {"row_salt": "11" * 31}, {"row_salt": "zz" * 32},
                                 {"row": []}, {"table": 7}])
def test_a_block_of_another_shape_is_refused_and_no_export_is_written(made, bad):
    tmp, c = made
    code, out, err = attach(tmp, {**owner_row(c), **bad})
    assert (code, out) == (2, "") and "The card export was left as it was." in err
    assert not (tmp / "export.json").exists()


def test_attach_keeps_only_the_four_fields_and_leaves_the_card_unchanged(made):
    _, c = made
    before = json.dumps(c)
    out = card.attach_owner_row(c, {**owner_row(c), "extra": "x"})
    assert set(out["ledger"]) == {"schema", "table", "row", "row_salt"} and json.dumps(c) == before and "ledger" not in c


def test_the_row_salt_is_in_the_local_export_only_never_on_the_public_page(made):
    tmp, c = made
    block = owner_row(c)
    s = serve(block)
    assert SALT not in json.dumps(s.routes)
    attach(tmp, block)
    assert SALT in (tmp / "export.json").read_text()


def test_a_row_with_fields_left_out_is_said_not_to_be_rebuilt_and_its_other_fields_are_still_compared(made):
    tmp, c = made
    whole = owner_row(c)
    whole["row"]["c"] = 0.25
    served = {**whole, "row": {k: v for k, v in whole["row"].items() if k != "c"}, "withheld": ["c"], "withheld_why": "x"}
    attach(tmp, served)
    e = json.loads((tmp / "export.json").read_text())
    assert e["ledger"]["withheld"] == ["c"] and "withheld_why" not in e["ledger"]
    code, out, _ = run(["verify", URL, "--card", str(tmp / "export.json")], serve(whole))
    assert code == 2 and out == verify.ROW_NOT_REBUILT.format(n=1, names="c") + "\n"
    e["title"] = "A better card"
    (tmp / "export.json").write_text(json.dumps(e))
    assert run(["verify", URL, "--card", str(tmp / "export.json")], serve(whole))[:2] == (1, "differs at title\n")
