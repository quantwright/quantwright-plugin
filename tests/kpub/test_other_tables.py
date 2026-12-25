# SPDX-License-Identifier: MIT
"""`qwk data add` with a table that isn't bars (yields, CPI, COT): checked, its rows counted, and kept where the answer says."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ka"))
import ka_fixtures as ka  # noqa: E402
from quantwright.data import convert  # noqa: E402

CONV = """import csv, json, sys, pathlib
out = pathlib.Path(sys.argv[2])
rows = list(csv.DictReader(open(sys.argv[1])))
rows = [(r["Date"], r["Out"], t, r[t]) for r in rows for t in ("2 Yr", "10 Yr")]
rows, drops = ROWS, DROPS
csv.writer(open(out / "t.csv", "w", newline="")).writerows([("as_of", "available_at", "tenor", "yield"), *rows])
(out / "drops.jsonl").write_text("".join(json.dumps(d) + chr(10) for d in drops))
(out / "dataset.toml").write_text('contract = "qw-data-1"\\nkind = "macro"\\nsource = "US Treasury"\\nretrieved_at = "2026-12-24T10:00:00Z"\\ndata = "t.csv"\\n')
"""
SPLIT = '[{"op": "split", "rows": 3, "reason": "a row for each maturity"}]'


@pytest.fixture
def add(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "y.csv").write_text("Date,Out,2 Yr,10 Yr\n2025-01-02,2025-01-03,4.25,4.57\n2025-01-03,2025-01-06,4.28,4.60\n2025-01-06,2025-01-07,4.28,4.62\n")

    def go(*more, rows="rows", drops=SPLIT, conv=CONV):
        (tmp_path / "c.py").write_text(conv.replace("ROWS", rows).replace("DROPS", drops))
        return ka.cli_run(["data", "add", "y.csv", "--converter", "c.py", *more], tmp_path / "home")
    return go


def test_a_yield_table_is_kept_with_its_rows_counted_and_its_licence(add, tmp_path):
    code, out = add("--licence", "treasury")
    assert code == 0 and "Kept: 6 macro rows." in out and "rows in 3 (counted by qwk); 0 removed and 3 added, each logged" in out
    assert "licence: U.S. Department of the Treasury" in out
    [d] = (tmp_path / "home" / "tables").iterdir()
    assert (d / "table.csv").read_text().splitlines()[1] == "2025-01-02,2025-01-03,2 Yr,4.25" and f"tables/{d.name}/table.csv" in out.replace("\\", "/")
    m = json.loads((d / "manifest.json").read_text())
    assert m["licence_row"] == "treasury" and m["rows"] == 6 and (d / "converter.py").is_file() and (d / "drops.jsonl").is_file()
    code, out = add()  # again, without the licence: the same table, and the answer given before stays
    assert code == 0 and "Already kept: 6 macro rows." in out and "licence: U.S. Department of the Treasury" in out


def test_without_a_licence_it_gets_the_strictest_row_and_says_so(add):
    assert "the strictest row. If you know the source, add it again with `--licence <row>`" in add()[1]


@pytest.mark.parametrize("rows,drops,said", [
    ("rows[::2]", SPLIT, "changed without a log entry"), ("rows", "[]", "changed without a log entry"), ("[]", "[]", "has no rows"),
    ("[(a, a, t, y) for a, _, t, y in rows]", SPLIT, "available_at = as_of"), ("[(a, 'soon', t, y) for a, _, t, y in rows]", SPLIT, "isn't a date like"),
    ("[(a, b if i else '', t, y) for i, (a, b, t, y) in enumerate(rows)]", SPLIT, "1 row(s) have no `available_at`")])
def test_rows_that_went_missing_or_dates_that_are_none_refuse_it(add, tmp_path, rows, drops, said):
    code, out = add(rows=rows, drops=drops)
    assert code != 0 and said in out and "Nothing was added." in out and not (tmp_path / "home" / "tables").exists()


@pytest.mark.parametrize("name,content", [("a.xml", b"<feed>\n<entry/>\n<entry/>\n</feed>"), ("a.zip", b"PK\x03\x04 abc\ndef"), ("a.json", b'{"Results":\n {"series": []}\n}')])
def test_a_format_whose_lines_are_not_its_rows_is_not_counted(tmp_path, name, content):
    (tmp_path / name).write_bytes(content)
    assert convert.raw_rows(tmp_path / name, 0) is None
    (tmp_path / "l.jsonl").write_text('{"a": 1}\n{"a": 2}\n')
    assert convert.raw_rows(tmp_path / "l.jsonl", 0) == 2
