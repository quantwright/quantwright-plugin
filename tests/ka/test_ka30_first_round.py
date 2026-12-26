# SPDX-License-Identifier: MIT
"""From the first customer round: the hidden years opened with the kept rule are no other version, the drawdown says when no costs are in it,
and price rows on days the exchange was shut are named."""
from __future__ import annotations

import json
import sys

import numpy as np
import pytest

import ka_fixtures as ka
from quantwright import records
from quantwright.data.calendars import rows_while_shut

SEAL = "2014-06-02"
RUNNER = """
import csv, json, sys
import signals
rule, start, end = json.load(open("params.json")), sys.argv[sys.argv.index("--from") + 1], sys.argv[sys.argv.index("--to") + 1]
hold = signals.HOLD + rule["more"] + (int(sys.argv[sys.argv.index("--hold") + 1]) if "--hold" in sys.argv else 0)
rows = [r for r in csv.DictReader(open("bars.csv")) if start <= r["session_date"] <= end]
with open("trades.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol"])
    for i in range(0, len(rows) - hold - 1, 20):
        a, b = rows[i], rows[i + hold]
        w.writerow([a["session_date"] + "T00:00:00Z", b["session_date"] + "T00:00:00Z", "long", 1, a["close"], b["close"], "AAA"])
json.dump({"net": 0.1, "trades": 3, "start": start, "end": end, "tries": 1}, open("results.json", "w"))
"""
SEEN, UNSEEN = ("--from", "2013-01-02", "--to", "2014-05-30"), ("--from", SEAL, "--to", "2014-12-31")


@pytest.fixture
def lab(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("QWK_HOME", str(home))
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    (home / "seals").mkdir(parents=True)
    (home / "seals" / "s.json").write_text(json.dumps({"schema": "qw-seal-1", "kind": "self", "study": "s", "symbol": "AAA",
                                                       "ds_id": "ds_1", "version": 1, "seal_date": SEAL}))
    (root / "bt.py").write_text(RUNNER)
    (root / "signals.py").write_text("HOLD = 5\n")
    (root / "params.json").write_text('{"more": 0}')
    ka.write(root / "bars.csv", ka.daily_bars())

    def run(*words, study="s"):
        code, out = ka.cli_run(["run", "--study", study, "--trades", "trades.csv", "--", sys.executable, "bt.py", *words], home)
        assert code == 0, out
        return next(x for x in out.splitlines() if x.startswith("qwk run:"))
    return root, run, home


def test_the_kept_rule_on_the_hidden_years_is_no_other_version(lab):
    root, run, home = lab
    assert "version 1 of study 's'" in run(*SEEN)
    first = records.find("latest", root)["run_id"]
    said = run(*UNSEEN)
    assert f"the same rule as logged run {first}, on other dates: not another version or try (1 version logged in study 's')" in said
    assert "look 1" in said and "version 2" not in said
    assert records.logged_tries("s", root) == records.logged_versions("s", root) == 1
    # it is in the log, `latest` finds it and its card counts one try; the same run again changes nothing
    ev = records.find("latest", root)
    assert ev["tested"]["start"] == SEAL and ev["same_rule_as"] == first
    c = ka.card(["latest", "--study", "s", "--capital", ka.CAP], home)
    assert c["tries"]["n"] == 1 and c["holdout"].endswith("looked at once") and c["versions_read"]["logged"] == 1
    run(*UNSEEN)
    assert records.logged_tries("s", root) == 1
    # a third rule is version 2
    assert "version 2 of study 's'" in run(*SEEN, "--hold", "3")


@pytest.mark.parametrize("change", ["setting", "module", "file", "script", "environment"])
def test_a_changed_rule_on_the_hidden_years_counts(lab, change):
    root, run, _ = lab
    if change == "environment":  # what a script takes from outside can't be compared
        (root / "bt.py").write_text("import os\nos.environ.get('HOLD')\n" + RUNNER)
    run(*SEEN)
    if change == "module":
        (root / "signals.py").write_text("HOLD = 6\n")
    if change == "file":
        (root / "params.json").write_text('{"more": 1}')
    if change == "script":
        (root / "bt.py").write_text(RUNNER.replace("20)", "10)"))
    assert "version 2 of study 's'" in run(*UNSEEN, *(["--hold", "1"] if change == "setting" else []))
    assert records.logged_tries("s", root) == 2


@pytest.mark.parametrize("read", ["open('{out}/levels.json')", "open('{out}/' + 'levels.json')", "__import__('glob').glob('{out}/*.json')",
                                  "open(f'{out}/{{\"levels\"}}.csv')", "open('{out}/levels.xlsx')", "open('{out}/levels.any')", "open({own!r})", "f'{{1}}.h5'"])
def test_a_file_from_outside_the_project_is_part_of_the_rule(lab, tmp_path, read):
    root, run, _ = lab
    out = tmp_path / "elsewhere"
    out.mkdir()
    for name in ("levels.json", "levels.csv", "levels.xlsx", "levels.any"):
        (out / name).write_text("1")
    (root / "bt.py").write_text('"""Reads notes.json."""\n' + read.format(out=out.as_posix(), own=str(out / "levels.json")) + "\n" + RUNNER)
    run(*SEEN)
    for name in ("levels.json", "levels.csv", "levels.xlsx", "levels.any"):
        (out / name).write_text("2")
    assert "version 2 of study 's'" in run(*UNSEEN)


def test_a_file_from_outside_that_stayed_the_same_is_no_other_rule(lab, tmp_path):
    root, run, _ = lab
    (tmp_path / "levels.json").write_text("1")
    (root / "bt.py").write_text(f'"""Reads levels.json."""\nopen("{tmp_path.as_posix()}/levels.json")\nprint("wrote trades.csv")\n' + RUNNER)
    run(*SEEN)
    assert "not another version" in run(*UNSEEN)


def test_only_the_first_look_is_free_and_other_dates_before_it_count(lab):
    root, run, _ = lab
    run(*SEEN)
    assert "version 2" in run("--from", "2013-06-03", "--to", "2014-05-30")  # picking the dates is a try
    assert "not another version" in run(*UNSEEN)
    assert "version 3" in run("--from", "2014-07-01", "--to", "2014-12-31") and records.logged_tries("s", root) == 3


def test_a_rule_never_run_before_counts_when_it_opens_them(lab):
    root, run, _ = lab
    assert "version 1 of study 's'" in run(*UNSEEN) and records.logged_tries("s", root) == 1


def test_a_date_that_belongs_to_the_rule_is_part_of_it():
    from quantwright.samerule import _without_dates
    assert _without_dates(["--from", "2013-01-02", "--to=2014-05-30", "--fast", "10", "--hidden"]) == ["--fast", "10"]
    assert _without_dates(["2013-01-02", "2014-05-30", "x"]) == ["x"]
    assert _without_dates(["--halving", "2020-05-11", "--split=2020-05-11"]) == ["--halving", "2020-05-11", "--split=2020-05-11"]


def test_the_drawdown_says_when_no_costs_are_in_it(tmp_path):
    bars = ka.daily_bars()
    ka.write(tmp_path / "b.csv", bars)
    basis = {}
    (tmp_path / "costs.toml").write_text('commission = { value = 3, unit = "bp_notional" }\n')
    for name, pnl, more in (("none", None, []), ("own", 2, []), ("taken", None, ["--costs", tmp_path / "costs.toml"])):
        trades = ka.swing_trades(bars, ((0, 60, "long"), (80, 30, "short")), **({"pnl_bp": pnl} if pnl else {}))
        basis[name] = ka.card(["--trades", ka.write(tmp_path / f"{name}.csv", trades), "--capital", ka.CAP, "--lab", tmp_path,
                               "--bars", tmp_path / "b.csv", *more], tmp_path)["drawdown_basis"]
    assert basis == {"none": "marked daily, before costs", "own": "marked daily, qwk took no costs off", "taken": "marked daily"}


def _days(first, last, weekdays=True):
    d = np.arange(np.datetime64(first), np.datetime64(last))
    return d[np.is_busday(d)] if weekdays else d


def test_rows_on_days_the_exchange_was_shut_are_named_where_that_is_known():
    year = _days("2023-01-02", "2024-02-01")
    said = rows_while_shut("XNYS", year, "AAA")
    assert "days XNYS was shut (2023-01-02, 2023-01-16, 2023-02-20 and 9 more)" in said
    from quantwright.data.calendars import trading_days
    assert rows_while_shut("XNYS", trading_days("XNYS", "2023-01-02", "2024-02-01"), "AAA") is None
    guess = rows_while_shut("unknown", year, "HOLM")
    assert guess.startswith("2 daily price rows are dated on 25 December or 1 January") and "If this one was too" in guess
    for venue, days, symbol in (("unknown", year, "EURUSD"), ("unknown", year, "ES"), ("unknown", _days("2023-01-02", "2024-02-01", False), "X"),
                                ("CRYPTO_24_7", _days("2023-01-02", "2024-02-01", False), "BTCUSD"), (None, year, "SIM-1")):
        assert rows_while_shut(venue, days, symbol) is None, (venue, symbol)


def test_the_card_names_them(tmp_path):
    bars = ka.daily_bars()
    trades = ka.swing_trades(bars, ((0, len(bars) - 1, "long"),))
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", trades), "--capital", ka.CAP, "--lab", tmp_path,
                 "--bars", ka.write(tmp_path / "b.csv", bars)], tmp_path)
    there = [b["session_date"] for b in bars if b["session_date"][5:] in ("12-25", "01-01")]
    assert any("dated on 25 December or 1 January" in x for x in c["report"]) is bool(there)


def test_the_runs_own_tries_are_told_apart_from_the_count(lab):
    root, run, _ = lab
    assert "its own `tries" not in run(*SEEN)
    assert "its own `tries: 1` is the settings inside this one run, not the 2 so far" in run(*SEEN, "--hold", "3")
