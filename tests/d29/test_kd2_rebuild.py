# SPDX-License-Identifier: MIT
"""A folder dataset rebuilds from raw/ to the same data_root. Synthetic data, no network."""
from __future__ import annotations

import io
import json

import pytest

from d29_common import ROOT  # noqa: F401

from quantwright import cli
from quantwright.data import catalog, convert, folder
from quantwright.util import file_sha256

from test_kd_folder import A, _add, _csv, _truth


def _group(tmp_path):
    d = tmp_path / "f"
    d.mkdir()
    n = len(A["ES"]["ts"])
    _csv(d / "ES_a.csv", A["ES"], 0, 6000)
    _csv(d / "ES_b.csv", A["ES"], 5000, n)
    m = _add(d, tmp_path / "h")
    return d, tmp_path / "h", m["groups"][0]


def test_a_two_file_group_rebuilds_from_raw_to_the_same_root(tmp_path):
    _, home, g = _group(tmp_path)
    ok, text = convert.rebuild(g["ds_id"], g["version"], home=home)
    assert ok and "rebuilt 2 files from raw/; same data_root" in text, text
    _, m = catalog.load(g["ds_id"], g["version"], home)
    run = m["folder_run"]
    assert (run["symbol"], run["bar"], run["folder"]) == ("ES", "1m", "f") and run["merge"]
    assert [f["name"] for f in run["files"]] == ["ES_a.csv", "ES_b.csv"] and all(f["sha256"] and f["recipe"] for f in run["files"])
    assert g["data_root"] == _truth("ES")


def test_one_changed_raw_byte_is_caught_and_nothing_changes(tmp_path):
    _, home, g = _group(tmp_path)
    before = catalog.versions(g["ds_id"], home)
    raw = home / "raw" / file_sha256(tmp_path / "f" / "ES_b.csv")
    b = bytearray(raw.read_bytes())
    b[-3] ^= 1
    raw.write_bytes(bytes(b))
    ok, text = convert.rebuild(g["ds_id"], g["version"], home=home)
    assert not ok and "ES_b.csv" in text and "changed" in text and "Nothing was rebuilt" in text
    assert catalog.versions(g["ds_id"], home) == before


def test_a_missing_raw_file_is_named(tmp_path):
    _, home, g = _group(tmp_path)
    (home / "raw" / file_sha256(tmp_path / "f" / "ES_a.csv")).unlink()
    ok, text = convert.rebuild(g["ds_id"], g["version"], home=home)
    assert not ok and "ES_a.csv" in text and "missing" in text and "ES_b.csv" not in text
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["data", "rebuild", g["ds_id"]], cli.Deps(out=out, err=err, home=home)) == 1
    assert "ES_a.csv" in out.getvalue() + err.getvalue()


def test_an_older_folder_dataset_without_the_record_still_says_nothing_to_rerun(tmp_path):
    _, home, g = _group(tmp_path)
    p = home / "datasets" / g["ds_id"] / "v1" / "manifest.json"
    m = json.loads(p.read_text())
    m.pop("folder_run")
    p.write_text(json.dumps(m))
    ok, text = convert.rebuild(g["ds_id"], 1, home=home)
    assert ok and "nothing to re-run" in text


def test_must_fail_a_rebuild_that_skips_one_member_file(tmp_path, monkeypatch):
    _, home, g = _group(tmp_path)
    real = folder.merge
    monkeypatch.setattr(folder, "merge", lambda parts: real(parts[:1]))  # the planted defect: the last file is skipped
    ok, text = convert.rebuild(g["ds_id"], g["version"], home=home)
    assert not ok and "a different data_root" in text
