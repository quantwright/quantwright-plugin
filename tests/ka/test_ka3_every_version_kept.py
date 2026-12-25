# SPDX-License-Identifier: MIT
"""KA 3: every version's trade list is kept, missing versions are said, and the overfitting figure is the app's."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

import ka_fixtures as ka
from quantwright import records, stats

RUNNER = """
import json, shutil, sys
shutil.copy(sys.argv[1], "trades.csv")
json.dump({"net": 0.1, "trades": 2, "start": sys.argv[2], "end": sys.argv[3], "id": sys.argv[1]}, open("results.json", "w"))
"""


def _study(tmp_path, monkeypatch, n, dates=None, bars_n=600):
    """`n` runs of one runner that writes one trades.csv each time, each with other exits."""
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    bars = ka.daily_bars(n=bars_n)
    a, b = dates or (bars[0]["session_date"], bars[-1]["session_date"])
    (root / "bt.py").write_text(RUNNER)
    for i in range(n):
        ka.write(root / f"src{i}.csv", ka.swing_trades(bars, ((0, 20 + 9 * i, "long"), (300, 40 + 7 * i, "short"))))
        code, out = ka.cli_run(["run", "--study", "s", "--trades", "trades.csv", "--label", "same", "--", sys.executable, "bt.py",
                                f"src{i}.csv", a, b], tmp_path)
        assert code == 0, out
    return root, bars, ka.write(root / "b.csv", bars), a, b


def test_a_runner_that_overwrites_one_file_keeps_every_version(tmp_path, monkeypatch):
    root, bars, bp, *_ = _study(tmp_path, monkeypatch, 3)
    evs = [e for e in records.read(root) if e["kind"] == "version"]
    kept = [Path(e["result"]["trades"]["path"]) for e in evs]
    assert len(set(kept)) == 3 and all(p.parent == root.resolve() / ".quant" / "state" / "trades" for p in kept)
    assert [p.stem for p in kept] == [e["result"]["trades"]["sha256"] for e in evs]
    c = ka.card([evs[0]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)  # the first version still has a card
    assert c["versions_read"]["text"] == "3 of 3 versions read" and not any(x.startswith("Versions:") for x in c["report"])
    labels = c["series"]["variants"]["labels"]  # one label, three versions: told apart by run id
    assert len(set(labels)) == 3 and all(e["run_id"] in lab for e, lab in zip(evs, labels))


def test_missing_versions_are_said(tmp_path, monkeypatch):
    root, bars, bp, *_ = _study(tmp_path, monkeypatch, 4)
    evs = [e for e in records.read(root) if e["kind"] == "version"]
    Path(evs[0]["result"]["trades"]["path"]).unlink()
    records.record("no list", "s", lab=root)
    c = ka.card([evs[-1]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["versions_read"]["read"] == 3 and c["versions_read"]["logged"] == 5
    line = next(x for x in c["report"] if x.startswith("Versions:"))
    assert "3 of 5 versions read" in line and "1 with a trade list that changed or is gone" in line and "1 with no trade list" in line
    code, out = ka.cli_run(["validate", "--study", "s", "--method", "walk-forward", "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert code == 0 and json.loads(out)["versions_read"].startswith("3 of 5 versions read")
    code, out = ka.cli_run(["validate", "--study", "s", "--method", "walk-forward", "--capital", ka.CAP], tmp_path)
    assert code == 0 and "3 from closed trades only" in json.loads(out)["versions_read"]


def test_a_run_over_other_dates_is_not_compared(tmp_path, monkeypatch):
    root, bars, bp, a, b = _study(tmp_path, monkeypatch, 3, dates=("2013-01-02", "2014-10-01"))
    ka.write(root / "later.csv", ka.swing_trades(bars, ((500, 50, "long"),)))
    code, _ = ka.cli_run(["run", "--study", "s", "--trades", "trades.csv", "--", sys.executable, "bt.py", "later.csv", "2014-11-03",
                          bars[-1]["session_date"]], tmp_path)
    assert code == 0
    evs = [e for e in records.read(root) if e["kind"] == "version"]
    c = ka.card([evs[0]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["versions_read"]["text"] == "3 of 4 versions read (left out: 1 over other dates)"
    assert c["series"]["walk_forward"] and len(c["series"]["variants"]["labels"]) == 3


def test_the_overfitting_figure_needs_eleven_versions(tmp_path, monkeypatch):
    root, bars, bp, *_ = _study(tmp_path, monkeypatch, 11)
    evs = [e for e in records.read(root) if e["kind"] == "version"]
    c = ka.card([evs[-1]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["metrics"]["pbo"] is not None and "pbo_note" not in c
    Path(evs[0]["result"]["trades"]["path"]).unlink()
    c = ka.card([evs[-1]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["metrics"]["pbo"] is None and "at least 11 versions" in c["pbo_note"]


def test_pbo_equals_the_apps_function():
    # expected: cscvPbo of the app's lib/pbo.ts on the same tables
    a = np.random.default_rng(41007).normal(0, 0.01, (256, 12)).round(10)
    b = np.random.default_rng(3).normal(0.0003, 0.01, (503, 14))
    b[:, 2], b[:, 4] = b[:, 7], 0  # two equal versions and one that never trades; 7 days dropped so the blocks are equal
    assert stats.pbo_cscv(a) == 10127 / 12870 and stats.pbo_cscv(b) == 5365 / 12870
    assert stats.pbo_cscv(a[:, :10]) is None and stats.pbo_cscv(a[:159]) is None


def test_a_tradingview_export_is_not_copied(tmp_path):
    tv = tmp_path / "List of trades.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n1,Entry Long,L,2024-01-02 10:00,1,1,0\n")
    records.record("tv", "s", trades=tv, lab=tmp_path)
    assert not (tmp_path / ".quant" / "state" / "trades").exists()


def test_an_export_names_no_folder_of_yours(tmp_path):
    from quantwright import export
    t = ka.write(tmp_path / "t.csv", ka.swing_trades(ka.daily_bars()))
    rid = records.record("v", "s", trades=t, capital=ka.CAP, lab=tmp_path)
    assert str(tmp_path) not in json.dumps(export._clean(records.find(rid, tmp_path)))


@pytest.mark.parametrize("n", [2, 12])
def test_snooping_pbo_says_why_there_is_no_figure(tmp_path, n):
    m = np.random.default_rng(1).normal(0, 0.01, (200, n))
    p = tmp_path / "g.csv"
    p.write_text(",".join(f"v{j}" for j in range(n)) + "\n" + "\n".join(",".join(map(str, r)) for r in m) + "\n")
    code, out = ka.cli_run(["snooping", "pbo", "--matrix", p], tmp_path)
    assert code == 0 and (("needs at least 11 versions" in out) if n == 2 else out.startswith("Probability of backtest overfitting (CSCV, 16"))


CUT = "4 of 4 versions read; {n} trades left out"


@pytest.mark.parametrize("wrong", [{"exit_ts": "2010-01-01T00:00:00"}, {"exit_ts": "soon"}, {"side": "flat"}, {"exit_price": "abc"}])
def test_the_trades_left_out_of_a_comparison_are_said(tmp_path, monkeypatch, wrong):
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    bars = ka.daily_bars()
    bp, n = ka.write(root / "same.csv", bars), 0
    for k in range(4):
        rows = ka.swing_trades(bars, [(i, 5 + k, "long") for i in range(5, 580, 20)])
        for r in rows[2::3]:
            r.update(wrong)
            n += 1
        records.record(f"v{k}", "v1", trades=ka.write(root / f"t{k}.csv", rows), capital=ka.CAP, lab=root,
                       tested=(bars[0]["session_date"], bars[-1]["session_date"]))
    said = CUT.format(n=n)
    study = ["--study", "v1", "--bars", bp, "--capital", ka.CAP]
    code, out = ka.cli_run(["validate", "--method", "walk-forward", *study], tmp_path)
    assert code == 0 and json.loads(out)["versions_read"] == said, out
    for args in (["pbo"], ["grid", "--draws", 100]):
        code, out = ka.cli_run(["snooping", *args, *study], tmp_path)
        assert code == 0 and said + "." in out, out
        assert json.loads(ka.cli_run(["snooping", *args, *study, "--json"], tmp_path)[1])["versions_read"] == said
    c = ka.card(["latest", "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["versions_read"]["text"] == said and f"Versions: {said}." in c["report"]


def test_one_trade_left_out_of_a_comparison(tmp_path, monkeypatch):
    root, bars, bp, *_ = _study(tmp_path, monkeypatch, 2)
    rows = ka.swing_trades(bars)
    rows[1]["exit_ts"] = "soon"
    records.record("v", "s", trades=ka.write(root / "t.csv", rows), capital=ka.CAP, lab=root, tested=(bars[0]["session_date"], bars[-1]["session_date"]))
    evs = [e for e in records.read(root) if e["kind"] == "version"]
    c = ka.card([evs[0]["run_id"], "--capital", ka.CAP, "--bars", bp], tmp_path)
    assert c["versions_read"]["text"] == "3 of 3 versions read; 1 trade left out"


def reversed_versions(tmp_path, monkeypatch, wrong, of=4):
    """`of` versions; in those numbered in `wrong` every trade exits before it enters, so the list is refused as a whole."""
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    bars = ka.daily_bars()
    for k in range(1, of + 1):
        rows = ka.swing_trades(bars, [(i, 4 + k, "long") for i in range(5, 580, 20)])
        if k in wrong:
            rows = [{**r, "entry_ts": r["exit_ts"], "exit_ts": r["entry_ts"]} for r in rows]
        records.record(f"v{k}", "v1", trades=ka.write(root / f"t{k}.csv", rows), capital=ka.CAP, lab=root,
                       tested=(bars[0]["session_date"], bars[-1]["session_date"]))
    return ["--study", "v1", "--bars", ka.write(root / "same.csv", bars), "--capital", ka.CAP]


@pytest.mark.parametrize("wrong,left", [((2,), "version 2, a trade list qwk can't read"), ((2, 3), "versions 2 and 3, trade lists qwk can't read")])
def test_a_version_with_a_refused_list_does_not_stop_the_others(tmp_path, monkeypatch, wrong, left):
    study = reversed_versions(tmp_path, monkeypatch, wrong)
    said = f"{4 - len(wrong)} of 4 versions read (left out: {left})"
    c = ka.card(["latest", *study], tmp_path)
    assert c["versions_read"]["text"] == said and f"Versions: {said}." in c["report"]
    assert c["tries"]["n"] == 4 and c["metrics"]["trades"] == 29 and len(c["series"]["variants"]["labels"]) == 4 - len(wrong)
    code, out = ka.cli_run(["validate", "--method", "walk-forward", *study], tmp_path)
    assert code == 0 and json.loads(out)["versions_read"] == said, out
    for args in (["pbo"], ["grid", "--draws", 100]):
        code, out = ka.cli_run(["snooping", *args, *study], tmp_path)
        assert code == 0 and said + "." in out, out


def test_too_few_versions_left_is_said_instead_of_a_figure(tmp_path, monkeypatch):
    study = reversed_versions(tmp_path, monkeypatch, (1, 2, 3))
    said = "1 of 4 versions read (left out: versions 1, 2 and 3, trade lists qwk can't read)"
    for args in (["validate", "--method", "walk-forward"], ["snooping", "pbo"], ["snooping", "grid"]):
        code, out = ka.cli_run([*args, *study], tmp_path)
        assert code == 2 and said in out and "at least two versions" in out and "Nothing was computed" in out, out
    c = ka.card(["latest", *study], tmp_path)
    assert c["versions_read"]["text"] == said and c["tries"]["n"] == 4 and "walk_forward" not in c["series"]


def test_the_overfitting_figure_is_not_made_of_too_few(tmp_path, monkeypatch):
    c = ka.card(["latest", *reversed_versions(tmp_path, monkeypatch, (2,), of=11)], tmp_path)
    assert c["metrics"]["pbo"] is None and "at least 11 versions" in c["pbo_note"] and "10 of 11 versions read" in " ".join(c["report"])
