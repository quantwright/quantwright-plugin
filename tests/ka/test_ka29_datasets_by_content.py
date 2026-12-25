# SPDX-License-Identifier: MIT
"""Two datasets can carry one number, one in ~/.qwk and one in the project's .qwk. What points to a dataset (a seal, an unseal,
data.lock) means the one with its content."""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest

import ka_fixtures as ka
from quantwright import cli, commitment, hiddenyears, util
from quantwright.data import catalog
from test_ka26_two_folders import ADD, Two


@pytest.fixture
def two(tmp_path, monkeypatch):
    return Two(tmp_path, monkeypatch)


def both(two, *seal):
    """AAA's file B saved in the sandbox, and another project's file A in the user's own terminal, each as v1. Returns their roots."""
    b = (two.root / "bars.csv").read_text()
    two.qwk("box", *ADD, *seal)
    [ds] = catalog.ids()
    aside = two.root.parent / "aside"
    two.box.rename(aside)
    ka.write(two.root / "bars.csv", ka.daily_bars(seed=6))
    two.qwk("own", *ADD)
    aside.rename(two.box)
    (two.root / "bars.csv").write_text(b)
    roots = [json.loads((h / "datasets" / ds / "v1" / "manifest.json").read_text())["data_root"] for h in (two.own, two.made)]
    assert roots[0] != roots[1]
    return ds, *roots


def root_of(bars: Path) -> str:
    return json.loads((bars.parent / "manifest.json").read_text())["data_root"]


@pytest.mark.parametrize("where", ["own", "box"])
def test_a_seal_means_the_file_it_was_made_from(two, where):
    ds, a, b = both(two)
    two.seal(where)
    [rec] = hiddenyears._seals(two.root)
    for side in ("own", "box"):
        two.where = side
        assert root_of(hiddenyears._bars_of(rec, two.root)) == b, side
    assert rec["data_root"] == b


def test_a_number_that_means_another_dataset_here_is_not_given_out(two):
    ds, a, b = both(two)
    assert f"Added {ds} v2" in two.qwk("own", *ADD)[0]
    assert f"Already in catalog as {ds}, v2" in two.qwk("own", *ADD)[0]
    assert catalog.load(ds, 2)[1]["data_root"] == b and catalog.load(ds, 1)[1]["data_root"] == a
    two.where = "box"
    assert catalog.load(ds, 1)[1]["data_root"] == b and "Already in catalog as" in two.qwk("box", *ADD)[0]


def test_each_copy_of_the_sealed_bars_is_known(two):
    ds, a, b = both(two, "--seal", "2014-06-02", "--study", "s")
    two.qwk("own", *ADD)
    [rec] = hiddenyears._seals(two.root)
    for p in (two.own / "datasets" / ds / "v2" / "bars.parquet", two.made / "datasets" / ds / "v1" / "bars.parquet"):
        assert hiddenyears._is_file(p, rec, two.root), p
    assert not hiddenyears._is_file(two.own / "datasets" / ds / "v1" / "bars.parquet", rec, two.root)


def test_the_same_bars_in_another_file_are_sealed_too(two):
    two.qwk("own", *ADD)
    f = two.root / "bars.csv"
    f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n") + b"\n")
    out = two.seal("own")[0]
    [rec] = hiddenyears._seals(two.root)
    assert "Already in catalog" in out and "2014-06-02" in out and hiddenyears._is_file(f, rec, two.root)


def older(two, ds, **also):
    """A seal from before its record named the content, lying beside the other dataset with its number."""
    [rec] = hiddenyears._seals(two.root)
    rec = {k: v for k, v in rec.items() if k not in ("data_root", "home")} | also
    (two.made / "seals" / "s.json").unlink()
    (two.own / "seals").mkdir(parents=True, exist_ok=True)
    (two.own / "seals" / "s.json").write_text(json.dumps(rec))
    return rec


def test_an_older_seal_with_a_number_only_is_read_by_its_files_sum(two):
    ds, a, b = both(two, "--seal", "2014-06-02", "--study", "s")
    older(two, ds)
    for side in ("own", "box"):
        two.where = side
        [rec] = hiddenyears._seals(two.root)
        assert root_of(hiddenyears._bars_of(rec, two.root)) == b, side


def test_an_older_seal_that_could_mean_either_says_which_one(two):
    ds, a, b = both(two, "--seal", "2014-06-02", "--study", "s")
    older(two, ds, file_sha256="00" * 32)
    two.where = "own"
    [rec] = hiddenyears._seals(two.root)
    util._SAID.clear()
    two.mp.setattr(sys, "stderr", err := io.StringIO())
    assert root_of(hiddenyears._bars_of(rec, two.root)) == a
    assert f"{ds} v1 is two datasets: {two.own / 'datasets' / ds / 'v1'} is used" in err.getvalue()


def test_an_unseal_reads_the_bars_before_the_seal_by_their_content(two):
    ds, a, b = both(two)
    sealed = b"x" * 60
    sha = hashlib.sha256(sealed).hexdigest()
    (two.made / "raw" / f"{sha}.sealed").write_bytes(sealed)
    (two.made / "seals").mkdir()
    (two.made / "seals" / "s.json").write_text(json.dumps({
        "schema": "qw-seal-1", "kind": "sealed", "study": "s", "symbol": "AAA", "ds_id": ds, "version": 1, "seal_date": "2014-06-02", "status": "sealed",
        "end": "2015-01-01", "sealed_on": "2026-01-05", "sealed_file": f"{sha}.sealed", "sealed_sha256": sha, "data_root": b, "opened_on": None}))
    commitment.salt("s", two.root)
    asked = []

    class Server:
        def open(self, study, dc, code):
            asked.append(study)
            return {"status": "pending_confirmation", "url": "https://example.com"}
    two.where = "own"
    deps = cli.Deps()
    deps.seal_server = Server()
    assert cli.main(["unseal", "s"], deps) == cli.NOT_CHECKED and asked == ["s"]


def test_the_lock_means_the_data_it_names(two):
    ds, a, b = both(two)
    (two.root / ".quant").mkdir(exist_ok=True)
    for root, code, word in ((a, 0, "same data_root"), (b, 0, "same data_root"), ("00" * 32, 1, "differs from the lock's")):
        (two.root / ".quant" / "data.lock").write_text(json.dumps({ds: {"version": 1, "data_root": root}}))
        assert word in two.qwk("own", "data", "rebuild", "--lock", code=code)[0], root
