# SPDX-License-Identifier: MIT
"""Options-chain and order-book contract shapes. Synthetic rows only."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from quantwright.data import convert, shapes
from quantwright.util import Refused


def _chain(**bad):
    rows = {"as_of": ["2024-03-05T15:00:00"] * 4, "available_at": ["2024-03-05T15:00:01"] * 4,
            "underlying": ["SIMX"] * 4, "expiry": ["2024-03-15"] * 4, "strike": [95.0, 100.0, 95.0, 100.0],
            "right": ["C", "C", "P", "P"], "bid": [5.1, 1.9, 0.4, 2.0], "ask": [5.3, 2.1, 0.5, 2.2]}
    for k, (i, v) in bad.items():
        rows[k] = list(rows[k])
        rows[k][i] = v
    return rows


def _book(cross=False, disorder=False):
    rows = {"ts": [], "side": [], "level": [], "price": [], "size": []}
    for t in (1_700_000_000 * 10**9, 1_700_000_001 * 10**9):
        for lvl in range(3):
            for side, px in (("B", 99.75 - 0.25 * lvl), ("A", 100.0 + 0.25 * lvl)):
                rows["ts"].append(t)
                rows["side"].append(side)
                rows["level"].append(lvl)
                rows["price"].append(px)
                rows["size"].append(10)
    if cross:
        rows["price"][1] = 99.5   # first ask below the best bid
    if disorder:
        rows["price"][2] = 99.9   # a deeper bid above the best bid
    return rows


def test_a_clean_chain_and_book_pass():
    assert shapes.verify_options(_chain()).ok
    assert shapes.verify_book(_book()).ok


@pytest.mark.parametrize("bad,text", [({"bid": (1, 3.0)}, "bid above the ask"), ({"right": (0, "X")}, "right other"),
                                      ({"strike": (0, 0.0)}, "strike of 0"), ({"expiry": (0, "2024-03-01")}, "expired"),
                                      ({"available_at": (0, "2024-03-05T14:00:00")}, "available before")])
def test_each_planted_chain_defect_is_refused(bad, text):
    r = shapes.verify_options(_chain(**bad))
    assert not r.ok and any(text in x for x in r.refusals)


def test_duplicates_crossed_and_disordered_books_are_refused():
    c = _chain()
    for k in c:
        c[k] = c[k] + c[k][:1]
    assert any("duplicate" in x for x in shapes.verify_options(c).refusals)
    assert any("crossed" in x for x in shapes.verify_book(_book(cross=True)).refusals)
    assert any("price order" in x for x in shapes.verify_book(_book(disorder=True)).refusals)


def test_a_planted_verifier_that_trusts_the_quote_is_caught(monkeypatch):
    """Must-fail: dropping the bid <= ask check lets a crossed quote through."""
    real = shapes.verify_options

    def lax(cols):
        cols = dict(cols)
        cols["ask"] = [max(a, b) for a, b in zip(cols["ask"], cols["bid"])]
        return real(cols)
    monkeypatch.setattr(shapes, "verify_options", lax)
    assert shapes.verify_options(_chain(bid=(1, 3.0))).ok  # the plant passes it; the real check refuses (above)


def _write(folder: Path, kind: str, rows: dict) -> Path:
    import pyarrow as pa
    import pyarrow.parquet as pq
    folder.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(rows), folder / "data.parquet")
    (folder / "dataset.toml").write_text(f'contract = "qw-data-1"\nkind = "{kind}"\nsource = "synthetic"\n'
                                         'retrieved_at = "2030-01-01T00:00:00Z"\ndata = "data.parquet"\n')
    return folder


def test_data_add_checks_both_kinds(tmp_path):
    m = convert.add(recipe="contract", out_dir=_write(tmp_path / "c", "options_chain", _chain()), home=tmp_path / "h")
    assert m["kind"] == "options_chain" and m["report"]["ok"]
    with pytest.raises(Refused, match="crossed book"):
        convert.add(recipe="contract", out_dir=_write(tmp_path / "b", "order_book", _book(cross=True)),
                    home=tmp_path / "h")
