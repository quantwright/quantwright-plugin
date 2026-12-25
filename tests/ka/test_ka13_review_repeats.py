# SPDX-License-Identifier: MIT
"""The independent review of KA, repeats and the count: a repeat takes the corrected account and bars, stays one try after
`qwk mae`, and is judged by its trades and settings; a line taken out of the log is said where the count is shown."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import ka_fixtures as ka
from quantwright import records, runner
from quantwright.lab import band, graph
from quantwright.util import file_sha256

RUNNER = """import csv, json, sys, time
rows = json.load(open('rows.json'))[int(sys.argv[1]):]
with open('trades.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, ['entry_ts', 'exit_ts', 'side', 'qty', 'entry_price', 'exit_price', 'symbol']); w.writeheader(); w.writerows(rows)
json.dump({'net': 0.1, 'made_at': time.time()}, open('results.json', 'w'))
"""




def make(tmp_path, monkeypatch):
    r = ka.lab(tmp_path)
    monkeypatch.chdir(r)
    (r / "bt.py").write_text(RUNNER)
    bars = ka.daily_bars()
    ka.write(r / "bars.csv", bars)
    ka.write(r / "other.csv", ka.daily_bars(seed=9))
    (r / "rows.json").write_text(json.dumps(ka.swing_trades(bars)))
    return r


def go(tmp_path, *opts, code="bt.py", skip="0", study="s"):
    rc, out = ka.cli_run(["run", "--study", study, "--trades", "trades.csv", *opts, "--", sys.executable, code, skip], tmp_path)
    assert rc == 0, out
    return out


def test_a_repeat_takes_the_corrected_account_and_bars(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    go(tmp_path, "--capital", "1000", "--bars", "other.csv")
    out = go(tmp_path, "--capital", "100000")
    assert "not a new try" in out and "account 100,000 (was 1,000)" in out and records.logged_tries("s", root) == 1
    out = go(tmp_path, "--bars", "bars.csv")
    assert "not a new try" in out and "bars bars.csv (were other.csv)" in out and records.logged_tries("s", root) == 1
    ev = records.find("latest", root)
    assert ev["capital"] == 100000 and Path(ev["result"]["bars"]["path"]).name == "bars.csv"
    c = ka.card(["latest"], tmp_path)
    assert c["metrics"]["buy_hold_return"] is None or c["drawdown_basis"] != "from closed trades only; the real drawdown is deeper"
    assert "was" not in go(tmp_path, "--capital", "100000", "--bars", "bars.csv").split("not a new try")[1]
    assert len(records.read(root)) == 3


def test_a_repeat_with_a_new_account_is_not_one_more_version_since(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    for i in "012":
        go(tmp_path, "--capital", "1000", skip=i)
    out = go(tmp_path, "--capital", "2000", skip="2")
    assert "(3 versions logged in study 's')" in out and "3 versions logged by qwk run since" in out


def test_a_repeat_of_a_run_logged_before_the_key_changed_is_no_new_try(tmp_path, monkeypatch):
    """Until 22 Dec 2026 the key was the command, the bytes of the files it names and all the run put out."""
    root = make(tmp_path, monkeypatch)
    (root / "bt.py").write_text(RUNNER.replace("time.time()", "1"))
    go(tmp_path)  # writes the files the older qwk would have read
    argv = [sys.executable, "bt.py", "0"]
    out = runner.output_id(file_sha256(root / "results.json"), file_sha256(root / "trades.csv"))
    old = records.record("old", "t", params={"runner": argv}, code=[root / "bt.py", sys.executable], output=out,
                         trades="trades.csv", source="qwk run", lab=root)
    assert f"as logged run {old}: not a new try" in go(tmp_path, study="t")
    assert "not a new try" in go(tmp_path, "--capital", "5000", study="t") and records.logged_tries("t", root) == 1
    assert "not a new try" not in go(tmp_path, skip="1", study="t") and records.logged_tries("t", root) == 2


def test_an_unchanged_repeat_after_mae_is_the_same_try(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    go(tmp_path, "--capital", ka.CAP, "--bars", "bars.csv")
    go(tmp_path, skip="1")
    rc, out = ka.cli_run(["mae", "--trades", "trades.csv", "--bars", "bars.csv", "--study", "s"], tmp_path)
    assert rc == 0, out
    assert "not a new try" in go(tmp_path) and records.logged_tries("s", root) == 2
    assert "not a new try" not in go(tmp_path, skip="2") and records.logged_tries("s", root) == 3  # its exits are new


def test_a_renamed_file_or_a_new_comment_with_the_same_trades_is_the_same_try(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    go(tmp_path)
    (root / "bt2.py").write_text(RUNNER + "# a comment\n")
    out = go(tmp_path, code="bt2.py")
    assert "same command settings and same figures and trade list" in out and records.logged_tries("s", root) == 1
    assert "not a new try" not in go(tmp_path, skip="1") and records.logged_tries("s", root) == 2


def test_two_rules_that_never_trade_are_two_tries(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    go(tmp_path, skip="99")
    (root / "bt2.py").write_text(RUNNER + "# another rule\n")
    go(tmp_path, code="bt2.py", skip="99")
    assert records.logged_tries("s", root) == 2


def test_a_repeat_that_is_not_the_newest_names_its_run(tmp_path, monkeypatch):
    make(tmp_path, monkeypatch)
    go(tmp_path)
    first = records.find("latest")["run_id"]
    assert "`latest`" not in go(tmp_path)
    go(tmp_path, skip="1")
    out = go(tmp_path)
    assert "not a new try" in out and f"`latest` is a newer run: name {first} to check this one" in out


def test_a_line_taken_out_of_the_log_is_said_with_the_count(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    for i in "012":
        go(tmp_path, "--capital", ka.CAP, skip=i)
    path = graph.events_path(root)
    assert "changed by hand" not in band.band(root) and "changed by hand" not in ka.card(["latest"], tmp_path)["report"][0]
    lines = path.read_text().splitlines(keepends=True)
    path.write_text("".join(lines[:1] + lines[2:]), newline="\n")
    assert "the log was changed by hand" in band.band(root)
    said = ka.card(["latest"], tmp_path)["report"][0]
    assert "2 logged in this study on your machine" in said and "changed by hand at line 2" in said and "too low" in said


def test_rows_of_latest_say_which_tries_were_passed_over(tmp_path, monkeypatch):
    root = make(tmp_path, monkeypatch)
    go(tmp_path, "--capital", ka.CAP, "--bars", "bars.csv")
    records.record("tuned", "s", lab=root)
    rc, out = ka.cli_run(["robustness", "rows", "latest", "--json"], tmp_path)
    assert rc == 0 and "1 newer try has none" in json.loads(out)["run"]
