# SPDX-License-Identifier: MIT
"""`qwk data add <folder>` groups files by symbol. Synthetic data, no network."""
from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest

from d29_common import ROOT  # noqa: F401  (puts the sibling helpers on sys.path)

import recipe_fixtures as F

from quantwright import cli
from quantwright.data import catalog, convert, folder
from quantwright.util import Refused

A = {"ES": F.es_bars(seed=11), "NQ": F._ohlc(F.es_bars(seed=11)["ts"], 12, 17000.0, 0.25)}


def _csv(path: Path, a: dict, lo: int, hi: int, edit: dict | None = None) -> Path:
    lines = ["datetime,open,high,low,close,volume"]
    for i in range(lo, hi):
        w = F.wall(int(a["ts"][i]), "America/Chicago")
        v = {k: a[k][i] for k in ("open", "high", "low", "close")}
        if edit and i in edit:
            v["close"] = edit[i]
        lines.append(f"{w:%Y-%m-%d %H:%M:%S}," + ",".join(F.px(v[k]) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])}")
    path.write_text("\n".join(lines) + "\n")
    return path


def _two_by_two(d: Path, edit: dict | None = None) -> None:
    d.mkdir()
    n = len(A["ES"]["ts"])
    for sym in ("ES", "NQ"):
        _csv(d / f"{sym}_a.csv", A[sym], 0, 6000)
        _csv(d / f"{sym}_b.csv", A[sym], 5000, n, edit if sym == "ES" else None)  # 1000 bars overlap


def _add(d: Path, home: Path, lines: list | None = None):
    return convert.add(recipe="auto", out_dir=d, home=home, plan_out=(lines.append if lines is not None else None))


def _truth(sym: str) -> str:
    return catalog.data_root(A[sym], sym)[0]


def test_two_symbols_with_two_files_each_make_two_datasets_and_plan_lines_come_first(tmp_path):
    _two_by_two(tmp_path / "f")
    lines: list[str] = []
    m = _add(tmp_path / "f", tmp_path / "h", lines)
    assert [g["status"] for g in m["groups"]] == ["added", "added"]
    by = {g["symbol"]: g for g in m["groups"]}
    assert by["ES"]["data_root"] == _truth("ES") and by["NQ"]["data_root"] == _truth("NQ")  # same bars as one file
    assert by["ES"]["merged_identical"] == 1000 and by["ES"]["files"] == ["ES_a.csv", "ES_b.csv"]
    assert len([x for x in lines if x.startswith(("ES 1m", "NQ 1m"))]) == 2 and "Will be added" in lines[0]
    assert len(catalog.versions(by["ES"]["ds_id"], tmp_path / "h")) == 1 and by["ES"]["ds_id"] != by["NQ"]["ds_id"]


def test_re_adding_the_same_folder_is_a_no_op(tmp_path):
    _two_by_two(tmp_path / "f")
    first = _add(tmp_path / "f", tmp_path / "h")
    again = _add(tmp_path / "f", tmp_path / "h")
    assert [g["status"] for g in again["groups"]] == ["already", "already"] and not again["created"]
    assert [(g["ds_id"], g["version"]) for g in again["groups"]] == [(g["ds_id"], g["version"]) for g in first["groups"]]
    assert all(len(catalog.versions(g["ds_id"], tmp_path / "h")) == 1 for g in again["groups"])


def test_a_file_whose_symbol_cannot_be_determined_is_listed_and_skipped(tmp_path):
    _two_by_two(tmp_path / "f")
    _csv(tmp_path / "f" / "prices.csv", A["ES"], 0, 100)  # no symbol in the file or its name
    lines: list[str] = []
    m = _add(tmp_path / "f", tmp_path / "h", lines)
    assert [s["file"] for s in m["skipped"]] == ["prices.csv"] and "symbol can't be determined" in m["skipped"][0]["reason"]
    assert any(x.startswith("skipped prices.csv") and "Nothing is guessed" in x for x in lines)
    assert {g["symbol"] for g in m["groups"]} == {"ES", "NQ"} and "prices.csv" not in sum((g["files"] for g in m["groups"]), [])


def test_a_conflicting_overlap_refuses_that_group_only_and_names_the_files(tmp_path):
    _two_by_two(tmp_path / "f", edit={5100: 4000.0})
    lines: list[str] = []
    m = _add(tmp_path / "f", tmp_path / "h", lines)
    by = {g["symbol"]: g for g in m["groups"]}
    assert by["ES"]["status"] == "refused" and "ES_a.csv" in by["ES"]["reason"] and "ES_b.csv" in by["ES"]["reason"]
    assert "ds_id" not in by["ES"] and by["NQ"]["status"] == "added"
    assert any(x.startswith("ES 1m: refused") and "Nothing is added for ES 1m" in x for x in lines)
    assert catalog.versions(by["NQ"]["ds_id"], tmp_path / "h") and not (tmp_path / "h" / "raw" / "x").exists()


def test_a_tradingview_export_in_the_folder_is_routed_away(tmp_path):
    _two_by_two(tmp_path / "f")
    F.tradingview_list(tmp_path / "f", 0)
    m = _add(tmp_path / "f", tmp_path / "h")
    assert m["skipped"][0]["file"] == "tv0.csv" and m["skipped"][0]["routed"] and "TradingView" in m["skipped"][0]["reason"]
    assert [g["status"] for g in m["groups"]] == ["added", "added"]


def test_a_folder_with_nothing_to_add_is_refused_plainly(tmp_path):
    (tmp_path / "f").mkdir()
    F.tradingview_list(tmp_path / "f", 0)
    with pytest.raises(Refused, match="Nothing was added"):
        _add(tmp_path / "f", tmp_path / "h")


def test_the_cli_takes_a_folder_without_a_recipe_and_prints_the_plan_first(tmp_path):
    _two_by_two(tmp_path / "f")
    out = io.StringIO()
    deps = cli.Deps(home=tmp_path / "h", out=out, err=out)
    assert cli.main(["data", "add", str(tmp_path / "f")], deps) == 0
    text = out.getvalue()
    assert text.index("Will be added") < text.index("Added ds_")
    assert cli.main(["data", "add", str(tmp_path / "f")], deps) == 0 and "Already in catalog as ds_" in out.getvalue()


def test_must_fail_a_merge_that_lets_the_first_file_win(tmp_path, monkeypatch):
    _two_by_two(tmp_path / "f", edit={5100: 4000.0})
    assert _add(tmp_path / "f", tmp_path / "h")["groups"][0]["status"] == "refused"

    def first_wins(parts):  # the planted defect: a differing overlap is merged instead of refused
        key = np.concatenate([a["ts"] for _, a in parts])
        _, first = np.unique(key, return_index=True)
        return {c: np.concatenate([a[c] for _, a in parts])[first] for c in parts[0][1]}, 0, [], None
    monkeypatch.setattr(folder, "merge", first_wins)
    assert _add(tmp_path / "f", tmp_path / "h2")["groups"][0]["status"] == "added"
