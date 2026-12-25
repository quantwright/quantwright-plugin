# SPDX-License-Identifier: MIT
"""The independent review of KA, hidden years: a look is recorded whatever the study is called and whichever command reads them,
once per result. Nothing is blocked."""
from __future__ import annotations

import csv
import json
import sys

import pytest

import ka_fixtures as ka
from quantwright import records
from quantwright.lab import hooks

RUNNER = """
import json, shutil, sys
shutil.copy(sys.argv[1], "trades.csv")
doc = {"net": 0.1, "id": sys.argv[1]}
if len(sys.argv) > 3:
    doc.update(start=sys.argv[2], end=sys.argv[3])
json.dump(doc, open("results.json", "w"))
sys.exit(int(sys.argv[4]) if len(sys.argv) > 4 else 0)
"""
SEAL = "2014-06-02"
DATES = ("2013-01-02", "2014-12-31")


class Lab:
    def __init__(self, tmp_path, monkeypatch, name="lab"):
        self.home, self.mp = tmp_path / "home", monkeypatch
        monkeypatch.setenv("QWK_HOME", str(self.home))
        self.root = ka.lab(tmp_path / name)
        monkeypatch.chdir(self.root)
        (self.root / "bt.py").write_text(RUNNER)
        self.bars = ka.daily_bars()
        i = next(k for k, b in enumerate(self.bars) if b["session_date"] >= SEAL)
        ka.write(self.root / "early.csv", ka.swing_trades(self.bars, ((5, 60, "long"), (80, 30, "long"))))
        ka.write(self.root / "late.csv", ka.swing_trades(self.bars, ((5, 60, "long"), (i - 20, 60, "long"))))
        ka.write(self.root / "bars.csv", self.bars)

    def seal(self, study="hy"):
        code, out = ka.cli_run(["data", "add", "bars.csv", "--recipe", "auto", "--answer", "symbol=AAA", "--seal", SEAL, "--study", study], self.home)
        assert code == 0, out
        return self

    def qwk(self, *args, code=0):
        got, out = ka.cli_run(args, self.home)
        assert got == code, out
        return out

    def run(self, name, *more, opts=(), code=0):
        return self.qwk("run", *opts, "--trades", "trades.csv", "--", sys.executable, "bt.py", name, *more, code=code)

    def looks(self):
        return [e for e in records.read(self.root) if e.get("kind") == "holdout_look"]


def test_a_run_without_the_study_or_with_a_typo_is_a_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    out = lab.run("late.csv", *DATES)
    assert f"this run read the hidden years (from {SEAL}): look 1" in out and "study 'hy'" in out
    assert "look 2" in lab.run("early.csv", *DATES, opts=("--study", "HY"))
    assert "look 2" in lab.run("early.csv", *DATES, opts=("--study", "hy")) and len(lab.looks()) == 2  # the same result, now in hy
    card = ka.card(["latest", "--study", "HY", "--capital", ka.CAP], lab.home)
    assert "looked at 2 times" in card["holdout"] and "study 'hy'" in card["holdout"]


def test_another_symbol_in_the_same_lab_is_not_covered(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "other.csv", [{**t, "symbol": "BBB"} for t in ka.swing_trades(ka.daily_bars(seed=9), ((300, 200, "long"),))])
    assert "hidden years" not in lab.run("other.csv", *DATES)


def nameless(bars, *spans, times=1.0):
    """Trades on these bars, in a list without a symbol column."""
    return [{**{k: v for k, v in t.items() if k != "symbol"}, **{k: round(t[k] * times, 4) for k in ("entry_price", "exit_price")}}
            for t in ka.swing_trades(bars, spans)]


SPANS = [(i, 8, "long") for i in range(5, 500, 25)]


@pytest.mark.parametrize("times", [1.0, 20.0])
def test_a_run_on_another_market_is_no_look(tmp_path, monkeypatch, times):
    lab = Lab(tmp_path, monkeypatch).seal()
    gold = ka.daily_bars(seed=9)
    ka.write(lab.root / "gold.csv", gold)
    for k, step in enumerate((25, 30)):
        ka.write(lab.root / f"gold{k}.csv", nameless(gold, *[(i, 8, "long") for i in range(5, 500, step)], times=times))
        assert "hidden years" not in lab.run(f"gold{k}.csv", *DATES, opts=("--study", "gold", "--bars", "gold.csv"))
    card = ka.card(["latest", "--study", "gold", "--capital", ka.CAP], lab.home)
    assert card["holdout"] == "no hold-out set" and not lab.looks()
    assert "hidden years" not in lab.qwk("band", "--trades", "gold0.csv")


def test_the_same_market_without_a_symbol_column_is_a_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "same.csv", nameless(lab.bars, *SPANS))
    assert "look 1" in lab.run("same.csv", *DATES, opts=("--study", "gold")) and len(lab.looks()) == 1
    assert "looked at once" in ka.card(["latest", "--study", "gold", "--capital", ka.CAP], lab.home)["holdout"]


@pytest.mark.parametrize("spans,times", [(SPANS, 0.9), ([(300, 200, "long")], 1.05)])  # adjusted prices; one trade
def test_a_market_that_cannot_be_told_gets_a_note_and_no_look(tmp_path, monkeypatch, spans, times):
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "adjusted.csv", nameless(lab.bars, *spans, times=times))
    out = lab.run("adjusted.csv", *DATES, opts=("--study", "gold"))
    assert "can't tell" in out and "no look was logged" in out and "--study hy" in out and not lab.looks()


def test_the_leak_probe_on_another_market_says_nothing_of_hidden_years(tmp_path, monkeypatch):
    from quantwright import hiddenyears
    lab = Lab(tmp_path, monkeypatch).seal()
    ka.write(lab.root / "gold.csv", ka.daily_bars(seed=9))
    assert hiddenyears.of("", None, bars="gold.csv") is None and hiddenyears.of("", None, bars="bars.csv")["study"] == "hy"


def test_the_same_file_in_another_lab_is_covered(tmp_path, monkeypatch):
    Lab(tmp_path, monkeypatch).seal()
    lab = Lab(tmp_path, monkeypatch, "second")
    assert "look 1" in lab.run("late.csv", *DATES, opts=("--bars", "bars.csv"))


def test_the_same_study_in_another_folder_goes_on_counting(tmp_path, monkeypatch):
    assert "look 1" in Lab(tmp_path, monkeypatch).seal().run("late.csv", *DATES, opts=("--study", "hy"))
    lab = Lab(tmp_path, monkeypatch, "second")
    assert "look 1" in lab.run("late.csv", *DATES, opts=("--study", "hy"))  # the same trades
    assert "look 2" in lab.run("early.csv", *DATES, opts=("--study", "hy"))


def test_a_card_from_a_file_that_reads_them_is_a_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    args = ["--trades", "late.csv", "--study", "hy", "--capital", ka.CAP, "--start", DATES[0], "--end", DATES[1]]
    assert ka.card(args, lab.home)["holdout"] == f"self-sealed from {SEAL}, looked at once"
    assert ka.card(args, lab.home)["holdout"].endswith("looked at once") and len(lab.looks()) == 1
    lab.run("late.csv", *DATES, opts=("--study", "hy"))
    assert len(lab.looks()) == 1  # the run whose trades these are
    early = ["--trades", "early.csv", "--study", "hy", "--capital", ka.CAP, "--start", DATES[0], "--end", "2014-05-30"]
    assert "looked at once" in ka.card(early, lab.home)["holdout"] and len(lab.looks()) == 1
    assert ka.card([*early[:-1], DATES[1]], lab.home)["holdout"].startswith(f"self-sealed from {SEAL}, looked at 2 times")


def test_every_check_on_a_trade_list_says_it(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    for cmd in (["band"], ["slices", "--dims", "weekday"], ["mae", "--bars", "bars.csv"], ["snooping", "erase"]):
        out = lab.qwk(*cmd, "--trades", "late.csv")
        assert f"these trades reach the hidden years (from {SEAL}): look 1" in out.lower(), cmd
        assert "hidden years" not in lab.qwk(*cmd, "--trades", "early.csv"), cmd
    lab.qwk("record", "--label", "v", "--trades", "late.csv", "--bars", "bars.csv", "--study", "hy")
    assert "look 1" in lab.qwk("robustness", "rows", "latest", "--json") and len(lab.looks()) == 1


def test_a_failed_run_that_wrote_hidden_results_is_a_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    out = lab.run("late.csv", *DATES, "3", opts=("--study", "hy"), code=3)
    assert "nothing was logged" not in out and "exited with code 3" in out and "look 1" in out and len(lab.looks()) == 1
    assert "nothing was logged" in lab.run("early.csv", DATES[0], "2014-05-30", "3", opts=("--study", "hy"), code=3)


def test_no_stated_dates_are_said_when_the_bars_cover_the_hidden_years(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    out = lab.run("early.csv", opts=("--study", "hy", "--bars", "bars.csv"))
    assert "didn't state its dates" in out and not lab.looks()
    ka.write(lab.root / "short.csv", [b for b in lab.bars if b["session_date"] < SEAL])
    assert "hidden years" not in lab.run("early.csv", opts=("--study", "hy", "--bars", "short.csv"))


def test_the_words_promise_no_stop(tmp_path):
    code, out = ka.cli_run(["lab", "seal", "set", SEAL, "--lab", ka.lab(tmp_path)], tmp_path)
    assert code == 0 and "are stopped" not in out and "asks you first" in out
    assert "from {date} on" in hooks.H12_ASK and "after {date}" not in hooks.H12_ASK


def test_the_leak_probe_says_its_bars_hold_them_and_logs_no_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    (lab.root / "rule.py").write_text("""import csv, sys
b = list(csv.DictReader(open(sys.argv[1])))
w = csv.writer(open(sys.argv[2], 'w', newline=''))
w.writerow(['entry_ts', 'exit_ts', 'side', 'qty', 'entry_price', 'exit_price'])
for i in range(5, len(b) - 3, 20):
    w.writerow([b[i]['session_date'] + 'T00:00:00', b[i + 2]['session_date'] + 'T00:00:00', 'long', 1, b[i]['close'], b[i + 2]['close']])
""")
    code, out = ka.cli_run(["leak-probe", "--bars", "bars.csv", "--", sys.executable, "rule.py", "{bars}", "{trades}"], lab.home)
    assert f"hold the hidden years (from {SEAL})" in out and "no look" in out and not lab.looks(), (code, out)


LEFT_OUT = [{"exit_ts": "2001-01-01T00:00:00"}, {"exit_ts": "soon"}, {"side": "flat"}, {"exit_price": "abc"}, {"exit_price": ""}]


def reached(lab, wrong, symbol="AAA"):
    """A list whose last five trades, all on sealed days, are left out."""
    i = next(k for k, b in enumerate(lab.bars) if b["session_date"] >= SEAL)
    rows = ka.swing_trades(lab.bars, [(k, 5, "long") for k in range(5, i - 10, 20)] + [(i + 10 * k, 5, "long") for k in range(5)], symbol=symbol)
    for r in rows[-5:]:
        r.update(wrong)
    assert len(rows) > 15
    return ka.write(lab.root / "reached.csv", rows)


@pytest.mark.parametrize("wrong", LEFT_OUT)
def test_a_left_out_trade_on_a_sealed_day_is_a_look(tmp_path, monkeypatch, wrong):
    lab = Lab(tmp_path, monkeypatch).seal()
    reached(lab, wrong)
    out = lab.run("reached.csv")  # no dates in the results file, no --bars
    assert f"this run read the hidden years (from {SEAL}): look 1" in out and len(lab.looks()) == 1, out
    assert "looked at once" in ka.card(["latest", "--capital", ka.CAP], lab.home)["holdout"] and len(lab.looks()) == 1


@pytest.mark.parametrize("wrong", LEFT_OUT)
def test_a_card_from_a_file_counts_it_too(tmp_path, monkeypatch, wrong):
    lab = Lab(tmp_path, monkeypatch).seal()
    c = ka.card(["--trades", reached(lab, wrong), "--capital", ka.CAP], lab.home)
    assert "looked at once" in c["holdout"] and len(lab.looks()) == 1


def test_a_left_out_trade_on_a_sealed_day_of_a_market_that_cannot_be_told(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    p = reached(lab, {"exit_ts": "soon"}, symbol="")
    rows = [{**r, **{k: r[k] and round(float(r[k]) * 0.9, 4) for k in ("entry_price", "exit_price")}} for r in csv.DictReader(open(p))]
    c = ka.card(["--trades", ka.write(p, rows), "--capital", ka.CAP], lab.home)
    assert "can't tell" in c["holdout"] and not lab.looks()


def test_a_left_out_trade_before_the_seal_is_no_look(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    rows = ka.swing_trades(lab.bars, [(k, 5, "long") for k in range(5, 300, 20)])
    rows[-1]["exit_ts"], rows[3]["entry_ts"] = "soon", "later"
    ka.write(lab.root / "before.csv", rows)
    assert "hidden years" not in lab.run("before.csv", DATES[0], "2014-05-30") and not lab.looks()


def refused_list(lab):
    """The sealed market's trades on sealed days, most of them with an exit that can't be read: refused as a whole."""
    rows = ka.swing_trades(lab.bars, [(k, 5, "long") for k in range(380, 560, 20)])
    for r in rows[:6]:
        r["exit_ts"] = "soon"
    return ka.write(lab.root / "refused.csv", rows)


UNKNOWN = f"idden years start on {SEAL}; this run didn't state its dates (start and end in the results file), so qwk can't tell whether it read them"


def test_a_refused_list_without_dates_says_it_cannot_be_told(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    refused_list(lab)
    assert UNKNOWN in lab.run("refused.csv") and not lab.looks()
    out = lab.qwk("card", "--json", "latest", "--capital", ka.CAP, code=2)
    assert "Most times in the trade list" in out and UNKNOWN in out and not lab.looks()
    assert UNKNOWN in lab.qwk("record", "--label", "r", "--trades", "refused.csv") and not lab.looks()
    assert UNKNOWN in lab.run("refused.csv", opts=("--study", "hy", "--label", "named")) and not lab.looks()


def test_a_refused_list_says_nothing_where_no_hidden_years_can_be_meant(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch)
    refused_list(lab)
    assert "idden years" not in lab.run("refused.csv")  # none set
    lab.seal()
    ka.write(lab.root / "short.csv", [b for b in lab.bars if b["session_date"] < SEAL])
    ka.write(lab.root / "gold.csv", ka.daily_bars(seed=9))
    for bars in ("short.csv", "gold.csv"):  # its bars end before them, or are another market's
        assert "idden years" not in lab.run("refused.csv", opts=("--bars", bars, "--label", bars))
    assert "idden years" not in lab.run("refused.csv", DATES[0], "2014-05-30", opts=("--label", "dated")) and not lab.looks()
    second = Lab(tmp_path, monkeypatch, "second")
    refused_list(second)
    assert "idden years" not in second.run("refused.csv")


def typo(lab, symbol="AAA"):
    """Trades that all end before the hidden years; the fourth one's entry has a year typed wrong."""
    rows = ka.swing_trades(lab.bars, [(k, 5, "long") for k in range(5, 300, 20)], symbol=symbol)
    rows[3]["entry_ts"] = "2032-03-07T00:00:00"
    ka.write(lab.root / "short.csv", [b for b in lab.bars if b["session_date"] < SEAL])
    return ka.write(lab.root / "typo.csv", rows)


STRAY = f"rade 4 of the list, which was left out, has a date in the hidden years (from {SEAL}): 2032-03-07"


@pytest.mark.parametrize("dates,opts", [((DATES[0], "2014-05-30"), ("--bars", "short.csv")), ((DATES[0], "2014-05-30"), ()), ((), ("--bars", "short.csv"))])
def test_a_typo_in_a_left_out_row_is_said_and_is_no_look(tmp_path, monkeypatch, dates, opts):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)
    out = lab.run("typo.csv", *dates, opts=opts)
    assert STRAY in out and "no look was logged" in out and not lab.looks(), out
    card = ka.card(["latest", "--capital", ka.CAP], lab.home)
    assert "not looked at" in card["holdout"] and STRAY in card["holdout"] and not lab.looks()
    if dates and opts:
        out = lab.qwk("card", "--json", "--trades", "typo.csv", "--capital", ka.CAP, "--start", dates[0], "--end", dates[1], *opts)
        assert STRAY in out and not lab.looks()


def test_a_typo_with_no_end_known_or_a_later_one_is_a_look_as_before(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)
    assert "look 1" in lab.run("typo.csv", opts=("--label", "a"))  # nothing says where the run stopped
    assert len(lab.looks()) == 1
    lab = Lab(tmp_path / "b", monkeypatch).seal()
    typo(lab)
    assert "look 1" in lab.run("typo.csv", opts=("--bars", "bars.csv")) and len(lab.looks()) == 1  # its bars go there


EARLY = (DATES[0], "2014-05-30")
TIMES = [{"exit_ts": "2001-01-01T00:00:00"}, {"exit_ts": "soon"}]  # in doubt; the others are left out for something else
OTHER = [{"side": "zz"}, {"qty": "abc"}, {"exit_price": "abc"}, {"exit_price": ""}, {"entry_ts": ""}]


@pytest.mark.parametrize("opts", [("--bars", "bars.csv"), ("--study", "hy"), (), ("--bars", "short.csv")])
@pytest.mark.parametrize("wrong", TIMES + OTHER)
def test_five_left_out_rows_on_sealed_days_are_a_look_whatever_the_end_says(tmp_path, monkeypatch, wrong, opts):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)  # short.csv
    reached(lab, wrong)
    out = lab.run("reached.csv", *EARLY, opts=opts)
    assert "look 1" in out and len(lab.looks()) == 1, out
    assert "looked at once" in ka.card(["latest", "--capital", ka.CAP], lab.home)["holdout"]


@pytest.mark.parametrize("wrong", OTHER)
def test_one_row_left_out_for_something_else_than_its_times_counts_as_read(tmp_path, monkeypatch, wrong):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)
    rows = list(csv.DictReader(open(reached(lab, {}))))
    ka.write(lab.root / "one.csv", [*rows[:-5], {**rows[-1], **wrong}])
    assert "look 1" in lab.run("one.csv", *EARLY, opts=("--bars", "short.csv")) and len(lab.looks()) == 1


def test_two_rows_with_doubtful_times_are_a_look_and_one_is_not(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    rows = list(csv.DictReader(open(typo(lab))))
    ka.write(lab.root / "one.csv", [{**r, "side": "zz"} if i == 3 else r for i, r in enumerate(rows)])  # its side is wrong too
    assert STRAY in lab.run("one.csv", *EARLY, opts=("--bars", "short.csv")) and not lab.looks()
    ka.write(lab.root / "two.csv", [{**r, "exit_ts": "2032-03-09T00:00:00", "entry_ts": "soon"} if i == 6 else r for i, r in enumerate(rows)])
    assert "look 1" in lab.run("two.csv", *EARLY, opts=("--bars", "short.csv")) and len(lab.looks()) == 1


@pytest.mark.parametrize("dates,bars", [(EARLY, "bars.csv"), (DATES, "short.csv")])
def test_one_typo_is_a_look_when_the_bars_or_a_stated_end_go_there(tmp_path, monkeypatch, dates, bars):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)
    assert "look 1" in lab.run("typo.csv", *dates, opts=("--bars", bars)) and len(lab.looks()) == 1


def test_a_trade_that_is_read_on_a_sealed_day_is_a_look_whatever_the_end_says(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    typo(lab)
    assert "look 1" in lab.run("late.csv", DATES[0], "2014-05-30", opts=("--bars", "short.csv")) and len(lab.looks()) == 1


def test_a_typo_on_a_market_that_cannot_be_told(tmp_path, monkeypatch):
    lab = Lab(tmp_path, monkeypatch).seal()
    rows = [{**r, **{k: round(float(r[k]) * 0.9, 4) for k in ("entry_price", "exit_price")}} for r in csv.DictReader(open(typo(lab, symbol="")))]
    ka.write(lab.root / "typo.csv", rows)
    out = lab.run("typo.csv", DATES[0], "2014-05-30")
    assert STRAY in out and not lab.looks()
    assert STRAY in ka.card(["latest", "--capital", ka.CAP], lab.home)["holdout"]


@pytest.mark.parametrize("symbol", ["AAA", ""])
@pytest.mark.parametrize("wrong", [{"exit_ts": "soon"}, {"exit_ts": ""}, {"exit_ts": "", "exit_price": ""}])
def test_an_exit_that_is_not_known_and_no_dates_cannot_be_told(tmp_path, monkeypatch, wrong, symbol):
    lab = Lab(tmp_path, monkeypatch).seal()
    times = 1 if symbol else 0.9
    rows = [{**r, **{k: round(r[k] * times, 4) for k in ("entry_price", "exit_price")}}
            for r in ka.swing_trades(lab.bars, [(k, 5, "long") for k in range(5, 300, 20)], symbol=symbol)]
    rows[-1].update(wrong)
    ka.write(lab.root / "unknown.csv", rows)
    assert UNKNOWN in lab.run("unknown.csv") and not lab.looks()
    assert "idden years" not in lab.run("unknown.csv", DATES[0], "2014-05-30", opts=("--label", "dated"))
    typo(lab)
    assert "idden years" not in lab.run("unknown.csv", opts=("--label", "bars", "--bars", "short.csv")) and not lab.looks()
    assert "idden years" not in Lab(tmp_path / "none", monkeypatch).qwk("record", "--label", "r", "--trades", lab.root / "unknown.csv")
