# SPDX-License-Identifier: MIT
"""FOR-KA-FILES part 8: what KB found while running every command the skills name. Each test failed before its fix."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli

DAYS = [d for i in range(500) if (d := dt.date(2022, 1, 3) + dt.timedelta(days=i)).weekday() < 5][:300]


def run(argv, home=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main([str(a) for a in argv], cli.Deps(out=out, err=err, home=home)), out.getvalue(), err.getvalue()


def plain_bars(path: Path) -> Path:
    """The file a user has: Date,Open,High,Low,Close."""
    c = 100 * np.exp(np.cumsum(np.random.default_rng(4).normal(0.0003, 0.012, len(DAYS))))
    o = np.concatenate([[100.0], c[:-1]])
    rows = [[d.isoformat(), *(f"{x:.4f}" for x in (o[i], max(o[i], c[i]) * 1.004, min(o[i], c[i]) * 0.996, c[i]))] for i, d in enumerate(DAYS)]
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows([["Date", "Open", "High", "Low", "Close"], *rows])
    return path


def trades_of(path: Path, bars: Path) -> Path:
    px = list(csv.DictReader(open(bars)))
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"])
        for i in range(5, 290, 9):
            w.writerow([px[i]["Date"], px[i + 6]["Date"], "long", 10, px[i]["Open"], px[i + 6]["Open"]])
    return path


def test_mae_reads_daily_bars(tmp_path):
    b = plain_bars(tmp_path / "bars.csv")
    code, out, err = run(["mae", "--trades", trades_of(tmp_path / "t.csv", b), "--bars", b, "--lab", tmp_path])
    assert code == 0, err
    doc, px = json.loads(out), list(csv.DictReader(open(b)))
    assert doc["mae"][0] == pytest.approx(float(px[5]["Open"]) - min(float(r["Low"]) for r in px[5:12]))
    assert doc["mfe"][0] == pytest.approx(max(float(r["High"]) for r in px[5:12]) - float(px[5]["Open"]))
    assert "the whole entry day and exit day count" in doc["note"]


RUNNER = """import csv, sys
bars, out, peek, last = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
px = [(r["Date"], float(r["Open"]), float(r["Close"])) for r in csv.DictReader(open(bars))]
rows, pos = [], None
for i in range(20, len(px)):
    j = min(i + peek, len(px) - 1)
    if peek and i + peek > len(px) - 1:
        up = False
    else:
        up = px[j - 1][2] > sum(p[2] for p in px[j - 11:j - 1]) / 10
    if pos is None and up:
        pos = i
    elif pos is not None and i - pos >= 6:
        rows.append([px[pos][0], px[i][0], "long", 1, px[pos][1], px[i][1]]); pos = None
if pos is not None and last != "drop":
    rows.append([px[pos][0], "" if last == "blank" else px[-1][0], "long", 1, px[pos][1], "" if last == "blank" else px[-1][2]])
w = csv.writer(open(out, "w", newline=""))
w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"]); w.writerows(rows)
"""


@pytest.mark.parametrize("peek,last,code,says", [
    (0, "blank", 0, "No difference at these"), (0, "last bar", 0, "No difference at these"),
    (0, "drop", 2, "your runner leaves out a trade that is still open"),
    (1, "blank", 1, "only with the later bars"), (1, "last bar", 1, "only with the later bars"),
])
def test_leak_probe_knows_a_trade_left_out_from_a_leak(tmp_path, peek, last, code, says):
    b = plain_bars(tmp_path / "bars.csv")
    (tmp_path / "bt.py").write_text(RUNNER)
    got, out, err = run(["leak-probe", "--bars", b, "--cuts", 4, "--", sys.executable, tmp_path / "bt.py", "{bars}", "{trades}", peek, last])
    assert (got, says in out) == (code, True), out + err


def test_every_bars_reader_takes_the_plain_file(tmp_path):
    from quantwright import card, dataaudit, forwardcheck, robustness
    b = plain_bars(tmp_path / "bars.csv")
    assert len(card.read_bars(b)["close"]) == 300 and robustness.read_bars(b)[1]["daily"]
    assert run(["data-audit", b])[0] == 0 and dataaudit.audit(b)
    code, out, err = run(["floor", "look-ahead", b, "-k", 1])
    assert "bars are missing" not in err and "column" not in err, err
    r = forwardcheck.forward_check(trades_of(tmp_path / "t.csv", b), "2022-06-01T00:00:00Z", lab=tmp_path, bars=b)
    assert r["bars_after_registration"] == sum(d > dt.date(2022, 6, 1) for d in DAYS)


@pytest.mark.parametrize("stamp,ok", [("2024-03-04T14:30:00Z", True), ("2024-03-04 14:30:00+00:00", True), ("2024-03-04 14:30:00", False), ("04/03/2024", False)])
def test_a_time_with_no_zone_is_asked_for_not_guessed(tmp_path, stamp, ok):
    from quantwright import card
    from quantwright.util import Refused
    f = tmp_path / "b.csv"
    f.write_text(f"Time,Open,High,Low,Close,Volume\n{stamp},1,2,0.5,1.5,10\n")
    if ok:
        assert str(np.datetime64(int(card.read_bars(f)["ts"][0]), "ns"))[:16] == "2024-03-04T14:30"
    else:
        with pytest.raises(Refused, match="qwk data add b.csv --recipe auto"):
            card.read_bars(f)


def lab_with_run(tmp_path, monkeypatch, *flags):
    b = plain_bars(tmp_path / "bars.csv")
    t = trades_of(tmp_path / "made.csv", b)
    (tmp_path / "bt.py").write_text(f"import shutil; shutil.copyfile({str(t)!r}, 'trades.csv')\n")
    monkeypatch.chdir(tmp_path)
    return b, lambda *f: run(["run", "--study", "s", "--lab", tmp_path, "--trades", "trades.csv", *f, "--", sys.executable, "bt.py"])


def test_qwk_run_keeps_the_bars_so_the_checks_need_no_second_record(tmp_path, monkeypatch):
    from quantwright import records
    b, go = lab_with_run(tmp_path, monkeypatch)
    assert go()[0] == 0
    code, _, err = run(["robustness", "rows", "latest", "--json", "--lab", tmp_path])
    assert code == 2 and "has no bars file" in err
    assert go("--bars", b, "--capital", 10000)[0] == 0
    assert records.logged_tries("s", tmp_path) == 1  # the same version, now with its bars
    assert run(["robustness", "rows", "latest", "--json", "--lab", tmp_path])[0] == 0
    assert run(["card", "--json", "latest", "--study", "s", "--lab", tmp_path])[0] == 0  # the capital came with it
    assert go("--bars", b, "--capital", 10000)[0] == 0 and records.logged_tries("s", tmp_path) == 1
    code, out, _ = go("--bars", tmp_path / "none.csv")  # it runs, and says the bars aren't there
    assert code == 0 and "there is no bars file at" in out and records.logged_tries("s", tmp_path) == 1


@pytest.mark.parametrize("argv,says", [
    (["news-window", "junk.txt", "--minutes-before", 5, "--minutes-after", 5], "no trade table found"),
    (["news-window", "none.csv", "--minutes-before", 5, "--minutes-after", 5], "none.csv: No such file"),
    (["review-packet", "--spec", "none.md", "junk.txt"], "none.md: No such file"),
    (["review-packet", "--spec", "junk.bin", "junk.txt"], "isn't text"),
    (["data", "add", "none.csv", "--recipe", "list"], "none.csv: No such file"),
])
def test_a_file_that_cannot_be_read_is_one_line_not_a_traceback(tmp_path, monkeypatch, argv, says):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "junk.txt").write_text("hello\n")
    (tmp_path / "junk.bin").write_bytes(b"\xff\xd8\x00\x01")
    code, out, err = run(argv, tmp_path / "home")
    assert code == 2 and says in err and len(err.strip().splitlines()) == 1


def test_the_grid_check_prints_no_numpy_warning():
    import warnings
    from quantwright import snooping
    x = np.random.default_rng(1).normal(0, 0.01, (286, 3))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert np.isfinite(snooping.bootstrap_means(x, np.random.default_rng(2).integers(0, 286, (1000, 286)))).all()


def test_hidden_years_show_under_the_symbol_they_were_set_on(tmp_path):
    b, home = plain_bars(tmp_path / "bars.csv"), tmp_path / "home"
    for extra in (["--answer", "symbol=SPY"], ["--answer", "symbol=ABC", "--seal", "2022-10-03", "--study", "s2"]):
        code, _, err = run(["data", "add", b, "--recipe", "auto", *extra], home)
        assert code == 0, err
    out = run(["data", "ls"], home)[1]
    [line] = [ln for ln in out.splitlines() if "study s2" in ln]
    assert " ABC " in line
