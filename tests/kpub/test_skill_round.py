# SPDX-License-Identifier: MIT
"""What the skills' sessions of 24 December showed: answers the agent has to work out for itself come out wrong, so qwk says them."""
import csv
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quantwright import cli, sessionalign
from quantwright.lab import initlab


def _weeks(*hours):
    return [{"first_day": f"Mon{i}", "last_day": f"Fri{i}", "correction_hours": h} for i, h in enumerate(hours)]


@pytest.mark.parametrize("hours,said", [
    ((0, -1, -1, -1, 0), "3 weeks, Mon1 through Fri3 (the file is 1 h ahead: add -1 h)"),
    ((0, 1, 0), "1 week, Mon1 through Fri1 (the file is 1 h behind: add +1 h)"),
    ((5, 5, 6, 6), "2 weeks, Mon0 through Fri1 (the file is 5 h behind: add +5 h); 2 weeks, Mon2 through Fri3 (the file is 6 h behind: add +6 h)"),
    ((0, -1, None, 0, -1), "1 week, Mon1 through Fri1 (the file is 1 h ahead: add -1 h); 1 week, Mon4 through Fri4 (the file is 1 h ahead: add -1 h)")])
def test_the_weeks_whose_clock_is_off_are_named_and_counted(hours, said):
    assert sessionalign._off_weeks(_weeks(*hours)) == said


def test_a_file_with_many_stretches_says_how_many_it_does_not_name():
    said = sessionalign._off_weeks(_weeks(*(0, -1) * 25))
    assert said.count("add -1 h)") == 5 and "; and 20 more stretches (" in said and "--write-aligned" in said
    assert "; and 1 more stretch (" in sessionalign._off_weeks(_weeks(*(0, -1) * 6))


def test_init_prints_how_an_edited_file_differs_and_keeps_both(tmp_path):
    initlab.apply(tmp_path)
    mine = tmp_path / ".quant" / "LAB.md"
    mine.write_text(mine.read_text(encoding="utf-8").replace("\n", "\nMy own rule.\n", 1), encoding="utf-8")
    before = mine.read_bytes()
    code, said = initlab.apply(tmp_path)
    assert code == 0 and "The difference in LAB.md (- only in yours, + only in the kit's):" in said and "\n-My own rule." in said
    assert mine.read_bytes() == before and mine.with_name("LAB.md.new").is_file()
    mine.write_text("x\n" * 200, encoding="utf-8")
    assert "more lines)" in initlab.apply(tmp_path)[1]


def _bars_with_europes_switch(path):
    """Half-hour bars of the New York session, an hour late from 11 to 28 March 2024, when only one of the two sides had switched."""
    rows, day = [], dt.date(2024, 2, 26)
    while day <= dt.date(2024, 4, 12):
        if day.weekday() < 5 and day != dt.date(2024, 3, 29):  # Good Friday
            late = dt.date(2024, 3, 11) <= day <= dt.date(2024, 3, 28)
            rows += [[(dt.datetime.combine(day, dt.time(9, 30)) + dt.timedelta(minutes=30 * i, hours=late)).strftime("%Y-%m-%d %H:%M"), 10, 11, 9, 10, 5]
                     for i in range(13)]
        day += dt.timedelta(1)
    _csv(path, ["datetime", "open", "high", "low", "close", "volume"], rows)


def _csv(path, head, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([head, *rows])


def _said(capsys, *argv):
    code = cli.main([str(a) for a in argv])
    return code, capsys.readouterr().out


def test_session_align_gives_the_last_day_and_says_the_copy_is_in_utc(tmp_path, capsys):
    _bars_with_europes_switch(tmp_path / "abc.csv")
    code, out = _said(capsys, "session-align", tmp_path / "abc.csv", "--venue", "XNYS", "--write-aligned", tmp_path / "new.csv")
    assert code == 1 and "3 weeks, 2024-03-11 through 2024-03-28 (the file is 1 h ahead: add -1 h)" in out and "2024-03-25" not in out
    assert "new.csv. Its times are in UTC" in out


def _page(path, commission=True):
    head = ["Time", "Position", "Symbol", "Type", "Volume", "Price", "S / L", "T / P", "Time", "Price", *(["Commission"] * commission), "Swap", "Profit"]
    rows = [[f"2024.05.0{d} 10:00:00", d, "EURUSD", "buy", 0.5, "1.08000", "", "", f"2024.05.0{d} 11:00:00", "1.08100", *(["-3.50"] * commission), "0.00", p]
            for d, p in ((6, "50.00"), (7, "-80.00"), (8, "2.00"))]
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>\n" for r in [head, *rows])
    path.write_text(f"<html><body><table><tr><td colspan=13><b>Trade History Report</b></td></tr><tr><td colspan=13><b>Positions</b></td></tr>{body}</table></body></html>",
                    encoding="utf-8")


def test_statement_says_the_net_after_costs_in_words(tmp_path, capsys):
    _page(tmp_path / "live.html")
    code, out = _said(capsys, "statement", tmp_path / "live.html")
    assert code == 0 and "live.html: 3 closed trades, 2024-05-06 to 2024-05-08: EURUSD (3)." in out
    assert "Net result \u221238.50, after commission \u221210.50, swap +0.00; before them \u221228.00." in out
    assert "1 won and 2 lost, by that result." in out
    code, out = _said(capsys, "statement", "--json", tmp_path / "live.html")
    assert code == 0 and round(json.loads(out)["week"]["net"], 2) == -38.5
    (tmp_path / "no.txt").write_text("nothing here")
    code, out = _said(capsys, "statement", tmp_path / "no.txt")
    assert code != 0 and out and not out.startswith("{")


DAYS = [d.isoformat() for d in (dt.date(2024, 1, 1) + dt.timedelta(i) for i in range(40)) if d.weekday() < 5]


def _rule_files(tmp_path, signals, trades, sides=None):
    _csv(tmp_path / "bars.csv", ["session_date", "open", "high", "low", "close", "volume"], [[d, 10, 11, 9, 10, 5] for d in DAYS])
    _csv(tmp_path / "signals.csv", ["session_date", *(["side"] if sides else [])], [[DAYS[i], *([sides[k]] if sides else [])] for k, i in enumerate(signals)])
    _csv(tmp_path / "trades.csv", ["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"], [[DAYS[a], DAYS[b], side, 1, 10, 10] for a, b, side in trades])
    return ["rule-vs-you", tmp_path / "trades.csv", "--bars", tmp_path / "bars.csv", "--signals", tmp_path / "signals.csv"]


def test_trades_are_counted_and_listed_against_any_rules_signal_days(tmp_path, capsys):
    argv = _rule_files(tmp_path, [2, 5, 12, 20], [(1, 2, "long"), (3, 8, "long"), (10, 11, "long"), (12, 14, "long"), (21, 22, "short")])
    code, out = _said(capsys, *argv, "--json")
    d = json.loads(out)
    assert code == 0 and (d["trades"], d["follow"], d["dont_follow"], d["follow_on"]) == (5, 1, 4, [DAYS[3]])
    assert [x["why"] for x in d["dont_follow_on"]] == ["no signal before it", "4 sessions late", "on the signal's own day", "no signal before it"]
    assert [(x["opened"], x["sessions_since_a_signal"]) for x in d["dont_follow_on"]] == [(DAYS[1], None), (DAYS[10], 4), (DAYS[12], 6), (DAYS[21], None)]
    assert d["signals_not_taken_while_flat"] == []   # the signal of day 5 came inside the second trade, that of day 12 inside the fourth
    assert d["follow_if_other_entry"] == 1           # day 12, opened on the signal's own day
    code, out = _said(capsys, *argv, "--enter", "same")
    assert out.startswith("1 of 5 trades follows the rule") and DAYS[12] in out.splitlines()[1]


def test_one_entry_with_two_exits_is_one_trade_and_an_open_one_counts(tmp_path, capsys):
    argv = _rule_files(tmp_path, [2, 7], [(3, 5, "long"), (3, 6, "long"), (8, 9, "long")])
    f = tmp_path / "trades.csv"
    f.write_text(f.read_text().replace(f"{DAYS[8]},{DAYS[9]},long,1,10,10", f"{DAYS[8]},,long,1,10,"))
    d = json.loads(_said(capsys, *argv, "--json")[1])
    assert (d["trades"], d["follow"], d["follow_on"]) == (2, 2, [DAYS[3], DAYS[8]])


def test_a_first_trade_on_the_signals_day_and_signals_beside_the_trades_are_said(tmp_path, capsys):
    out = _said(capsys, *_rule_files(tmp_path, [6], [(6, 8, "long")]))[1]
    assert f"Don't: {DAYS[6]} (on the signal's own day)." in out and "no signal before" not in out
    out = _said(capsys, *_rule_files(tmp_path, [2, 11, 27], [(6, 7, "long"), (12, 13, "long")]))[1]
    assert "Signals not taken between your first and last entry, while no trade was open: 0. 2 more signals lie before or after those entries" in out
    d = json.loads(_said(capsys, *_rule_files(tmp_path, [2, 11], [(3, 5, "long"), (12, 13, "short")], ["1.0", "-1.0"]), "--json")[1])
    assert d["follow"] == 2


def test_statement_says_which_rows_it_left_out_and_how_it_read_the_costs(tmp_path, capsys):
    f = next((Path(__file__).parents[2] / "vectors").rglob("planted/unknown_contract.csv"))
    out = _said(capsys, "statement", f)[1]
    assert "Read 4 of 6 rows" in out and "commission not in file" in out
    (tmp_path / "net.csv").write_text("Open time,Close time,Symbol,Type,Size,Net P&L,Commission\n"
                                      "2026-10-13 10:00,2026-10-13 11:00,EURUSD,buy,1,46.50,-3.50\n")
    out = _said(capsys, "statement", tmp_path / "net.csv")[1]
    assert "1 closed trade," in out and "costs are already in it" in out and "shows no" not in out


def test_the_days_are_those_of_the_files_own_clock(tmp_path, capsys):
    rows, day = [], dt.date(2024, 2, 5)
    while day <= dt.date(2024, 4, 30):
        if day.weekday() < 5 and day != dt.date(2024, 3, 29):
            for i in range(13):
                t = dt.datetime.combine(day, dt.time(9, 30), ZoneInfo("America/New_York")) + dt.timedelta(minutes=30 * i)
                rows.append([t.astimezone(ZoneInfo("Europe/Berlin")).strftime("%Y-%m-%d %H:%M"), 10, 11, 9, 10, 5])
        day += dt.timedelta(1)
    _csv(tmp_path / "berlin.csv", ["datetime", "open", "high", "low", "close", "volume"], rows)
    out = _said(capsys, "session-align", tmp_path / "berlin.csv", "--venue", "XNYS")[1]
    assert "2024-02-05 through 2024-03-08" in out and "2024-04-01 through 2024-04-30" in out and "the file's own" in out
    assert "it is probably in a European or a broker's time" in out and "2024-03-10 and Europe on 2024-03-31" in out and "a step on the way" not in out


def test_a_signal_can_be_short_and_one_nobody_took_is_named(tmp_path, capsys):
    argv = _rule_files(tmp_path, [2, 7, 20], [(3, 5, "long"), (21, 22, "short")], ["long", "long", "short"])
    d = json.loads(_said(capsys, *argv, "--json")[1])
    assert (d["follow"], d["dont_follow"], d["signals_not_taken_while_flat"]) == (2, 0, [DAYS[7]])


def test_signals_that_cannot_be_right_are_refused(tmp_path, capsys):
    argv = _rule_files(tmp_path, [2], [(3, 5, "long")])
    _csv(tmp_path / "signals.csv", ["session_date"], [["2024-01-06"]])
    assert cli.main([str(a) for a in argv]) != 0 and "on a day the bars don't have" in "".join(capsys.readouterr())
    _csv(tmp_path / "signals.csv", ["day"], [[DAYS[2]]])
    assert cli.main([str(a) for a in argv]) != 0 and "session_date column" in "".join(capsys.readouterr())
    assert cli.main([str(a) for a in [*argv, "--freeze", "x"]]) != 0 and "not both" in "".join(capsys.readouterr())


def _dated(first, hours):
    monday = dt.date.fromisoformat(first)
    return [{"week": str(monday + dt.timedelta(7 * i)), "correction_hours": h} for i, h in enumerate(hours)]


@pytest.mark.parametrize("weeks,dates", [
    (_dated("2024-03-04", (0, 1, 1, 1, 0)), ("2024-03-10 and Europe on 2024-03-31",)),
    (_dated("2024-03-04", (0, -1, -1, -1, 0)), ("2024-03-10 and Europe on 2024-03-31",)),
    (_dated("2024-02-26", (-6, -6, -5, -5, -5, -6)), ("2024-03-10 and Europe on 2024-03-31",)),
    (_dated("2023-10-23", (0, 1, 0)), ("New York changed on 2023-11-05 and Europe on 2023-10-29",)),
    (_dated("2024-02-05", (0,) * 5 + (1,) * 3 + (0,) * 30 + (1,) + (0,)), ("2024-03-31", "2024-11-03 and Europe on 2024-10-27"))])
def test_weeks_between_the_two_clock_changes_get_the_dates(weeks, dates):
    said = sessionalign._between_switches(weeks)
    assert said and all(d in said for d in dates), said
    assert ("a step on the way" in said) == (weeks[0]["correction_hours"] == 0)


@pytest.mark.parametrize("weeks", [
    _dated("2024-03-04", (0, 1, 1, 0, 0)),             # one week short
    _dated("2024-03-04", (0, 0, 1, 1, 1)),             # a week late
    _dated("2024-03-04", (0, 1, 1, 1, 1)),             # New York's whole summer: a clock that never changes
    _dated("2024-03-04", (0, 2, 2, 2, 0)),             # not an hour
    _dated("2024-06-03", (0, 0, 1, 0)), _dated("2024-06-03", (0, 0, 0))])
def test_other_weeks_get_no_cause(weeks):
    assert sessionalign._between_switches(weeks) is None


def test_the_other_way_to_count_is_said_to_be_instead(tmp_path, capsys):
    out = _said(capsys, *_rule_files(tmp_path, [2, 5, 6], [(3, 4, "long"), (6, 7, "long")]))[1]
    assert "The same 2 trades counted the other way, as opened on the signal's own day (`--enter same`): 1 of 2, instead of the 2 and not in addition to them." in out


def test_signals_entered_on_the_next_session_are_not_called_missed_for_good(tmp_path, capsys):
    argv = _rule_files(tmp_path, [2, 6, 10, 14, 17], [(1, 1, "long"), (3, 4, "long"), (7, 8, "long"), (11, 12, "short"), (18, 19, "long")])
    out = _said(capsys, *argv, "--enter", "same")[1]
    assert "while no trade was open: 5 (" in out and "But 3 of them were entered on the session after the signal: the other 2 had no trade of their own." in out
    d = json.loads(_said(capsys, *argv, "--enter", "same", "--json")[1])
    assert d["of_those_taken_if_other_entry"] == [DAYS[2], DAYS[6], DAYS[17]]   # the short of session 11 doesn't answer a signal to buy
    assert "But" not in _said(capsys, *argv)[1]


def test_a_trade_that_follows_its_own_signal_does_not_explain_away_another(tmp_path, capsys):
    argv = _rule_files(tmp_path, [16, 17], [(11, 11, "long"), (17, 18, "long")])   # two signals in a row, the second one bought on its day
    out = _said(capsys, *argv, "--enter", "same")[1]
    assert f"while no trade was open: 1 ({DAYS[16]})." in out and "But" not in out
    argv = _rule_files(tmp_path, [5, 16], [(1, 1, "long"), (6, 7, "long"), (17, 18, "long")])
    out = _said(capsys, *argv, "--enter", "same")[1]
    assert "But 2 of them were entered on the session after the signal." in out and "the other" not in out.split("But")[1].splitlines()[0]
