# SPDX-License-Identifier: MIT
"""The independent review of KA, trade lists: the words people write for a side, the shapes they write times and numbers in, and
trades without an exit. What can't be told is a line that names it."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

import ka_fixtures as ka
from quantwright import card
from quantwright.util import Refused

NS = 10**9
IN, OUT = "2024-01-03T14:30:00Z", "2024-01-04T15:00:00Z"
T_IN, T_OUT = (int(dt.datetime.fromisoformat(x).timestamp()) * NS for x in (IN, OUT))


def row(side="long", a=IN, b=OUT, qty=10, ep=100, xp=101, **more):
    return {"entry_ts": a, "exit_ts": b, "side": side, "qty": qty, "entry_price": ep, "exit_price": xp, "symbol": "AAA", **more}


def read(tmp_path, *rows, **kw):
    return card.read_trades(ka.write(tmp_path / "t.csv", list(rows)), **kw)


@pytest.mark.parametrize("word", ["long", "L", "B", "Buy ", "Long Entry", "+1", "buy to open", "BUY_TO_OPEN", "1"])
def test_a_long_by_any_common_word(tmp_path, word):
    assert read(tmp_path, row(word), row("short"))["side"].tolist() == [1, -1]


@pytest.mark.parametrize("word", ["short", "S", "SELL", "sell short", "-1", "Short Entry", "sell to open"])
def test_a_short_by_any_common_word_with_the_absolute_quantity(tmp_path, word):
    tr = read(tmp_path, row(word, qty=-10), row("long"))
    assert tr["side"].tolist() == [-1, 1] and tr["qty"].tolist() == [10, 10]
    assert card.net_pnl(tr, None, None, 1.0).tolist() == [-10, 10]


@pytest.mark.parametrize("word", ["", "sell to close", "flat"])
def test_a_side_that_cannot_be_told_is_left_out_and_named(tmp_path, word):
    tr = read(tmp_path, row(), row(word), row("short"))
    said = " ".join(tr.notes)
    assert tr["side"].tolist() == [1, -1] and "1 row(s) left out" in said and "trade 2's is" in said and (word or "blank") in said
    with pytest.raises(Refused) as e:
        read(tmp_path, row(word), row(word))
    assert "2 row(s) left out" in e.value.text and "No trade is left" in e.value.text


@pytest.mark.parametrize("column", ["qty", "entry_price", "exit_price", "pnl", "stop"])
def test_a_cell_that_is_no_number_leaves_its_row_out(tmp_path, column):
    more = {"pnl": 10, "stop": 95}
    keys = {"entry_price": "ep", "exit_price": "xp"}
    bad = row(**{**more, keys.get(column, column): "abc"})
    tr = read(tmp_path, row(**more), row(**more), bad)
    assert tr.kept.tolist() == [0, 1] and f"1 {'row' if column == 'entry_price' else 'trade'}(s) left out: a cell that isn't a number (trade 3's {column} is 'abc')." in tr.notes
    with pytest.raises(Refused) as e:
        read(tmp_path, bad)
    assert "No trade is left" in e.value.text


def test_the_card_says_what_it_left_out(tmp_path):
    p = ka.write(tmp_path / "t.csv", [row(), row("flat"), row(qty="x")])
    c = ka.card(["--trades", str(p), "--capital", ka.CAP], tmp_path / "home")
    said = json.dumps(c, ensure_ascii=False)
    assert "a side qwk doesn't read" in said and "a cell that isn't a number" in said


def sixty(shape=lambda d, h: f"{d}T{h}:00Z"):
    d = ka.weekdays("2024-01-02", 62)
    return [row(a=shape(d[i], "14:30"), b=shape(d[i + 1], "15:00"), xp=100 + i % 3) for i in range(60)]


SHAPES = {
    "iso": lambda d, h: f"{d}T{h}:00Z", "day first": lambda d, h: f"{d[8:]}/{d[5:7]}/{d[:4]} {h}", "month first": lambda d, h: f"{d[5:7]}/{d[8:]}/{d[:4]} {h}",
    "seconds": lambda d, h: int(dt.datetime.fromisoformat(f"{d}T{h}:00+00:00").timestamp()), "20240314": lambda d, h: d.replace("-", ""),
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_one_trade_that_exits_before_it_enters_is_left_out(tmp_path, shape):
    rows, good = sixty(SHAPES[shape]), card.read_trades(ka.write(tmp_path / "good.csv", sixty(SHAPES[shape])))
    rows[7].update(entry_ts=rows[7]["exit_ts"], exit_ts=rows[7]["entry_ts"])
    tr = read(tmp_path, *rows)
    assert tr.kept.tolist() == [i for i in range(60) if i != 7] and "1 trade(s) left out: an exit before its entry (first in trade 8)." in tr.notes
    assert tr["entry_ts"].tolist() == np.delete(good["entry_ts"], 7).tolist()


@pytest.mark.parametrize("column", ["entry_ts", "exit_ts"])
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_one_time_that_cannot_be_read_leaves_its_row_out(tmp_path, shape, column):
    rows, good = sixty(SHAPES[shape]), card.read_trades(ka.write(tmp_path / "good.csv", sixty(SHAPES[shape])))
    rows[7][column] = "soon"
    tr = read(tmp_path, *rows)
    assert tr.kept.tolist() == [i for i in range(60) if i != 7] and tr["exit_ts"].tolist() == np.delete(good["exit_ts"], 7).tolist()
    assert any(n.startswith(f"1 {'row' if column == 'entry_ts' else 'trade'}(s) left out: a time qwk doesn't read (trade 8's {column} is 'soon'") for n in tr.notes)


def test_a_date_written_the_other_way_round_is_one_row(tmp_path):
    rows = sixty(SHAPES["day first"])
    rows[7]["exit_ts"] = "01/25/2024 15:00"  # every other row is day first
    assert read(tmp_path, *rows).kept.tolist() == [i for i in range(60) if i != 7]


def test_when_most_rows_are_like_that_the_list_is_refused(tmp_path):
    back = [{**r, "entry_ts": r["exit_ts"], "exit_ts": r["entry_ts"]} for r in sixty()]
    with pytest.raises(Refused) as e:
        read(tmp_path, *back[:31], *sixty()[31:])
    assert "31 of 60 trades exit before they enter" in e.value.text and "misread" in e.value.text
    assert len(read(tmp_path, *back[:30], *sixty()[30:])["side"]) == 30
    with pytest.raises(Refused) as e:
        read(tmp_path, *[{**r, "exit_ts": "soon"} for r in sixty()[:31]], *sixty()[31:])
    assert "'soon'" in e.value.text and "Nothing was made" in e.value.text


def test_most_rows_counts_both_kinds_together(tmp_path):
    rows = sixty()[:20]
    back = [{**r, "entry_ts": r["exit_ts"], "exit_ts": r["entry_ts"]} for r in rows]
    soon = [{**r, "exit_ts": "soon"} for r in rows]
    with pytest.raises(Refused) as e:
        read(tmp_path, *soon[:9], *back[9:18], *rows[18:])
    assert "18 of 20 trades" in e.value.text and "trade 1's exit_ts is 'soon'" in e.value.text and "9 exit before they enter" in e.value.text
    assert len(read(tmp_path, *soon[:5], *back[5:10], *rows[10:])["side"]) == 10  # half: the rest is read


def test_the_card_counts_the_trades_that_are_left(tmp_path):
    rows = sixty()
    rows[7].update(entry_ts=rows[7]["exit_ts"], exit_ts=rows[7]["entry_ts"])
    rows[9]["exit_ts"] = "soon"
    c = ka.card(["--trades", str(ka.write(tmp_path / "t.csv", rows)), "--capital", ka.CAP], tmp_path / "home")
    assert c["metrics"]["trades"] == 58 and "an exit before its entry (first in trade 8)" in " ".join(c["report"]) and "trade 10's exit_ts is 'soon'" in " ".join(c["report"])


def test_a_run_with_no_bars_file_runs_and_says_so(tmp_path, monkeypatch):
    import sys
    root = ka.lab(tmp_path)
    monkeypatch.chdir(root)
    (root / "bt.py").write_text("import json, sys\njson.dump({'net': 0.1, 'trades': 1}, open('results.json', 'w'))\n"
                                "if len(sys.argv) > 1: open(sys.argv[1], 'w').write('x')\n")
    code, out = ka.cli_run(["run", "--bars", "nope.csv", "--", sys.executable, "bt.py"], tmp_path / "home")
    assert code == 0 and "version 1" in out and "there is no bars file at nope.csv: --bars was left out" in out
    code, out = ka.cli_run(["run", "--bars", "made.csv", "--", sys.executable, "bt.py", "made.csv"], tmp_path / "home")
    assert code == 0 and "no bars file" not in out  # the run wrote it


@pytest.mark.parametrize("a,b,said", [
    (T_IN // NS, T_OUT // NS, "seconds"), (T_IN // 10**6, T_OUT // 10**6, "milliseconds"), (T_IN, T_OUT, None),
    (IN, OUT, None), ("2024-01-03 09:30:00-05:00", "2024-01-04 17:00+02:00", None),
    ("2024-01-03 14:30", "2024-01-04 15:00:00", "no time zone"), ("3/1/2024 14:30", "14/03/2024 15:00", "no time zone"),
    ("01/03/2024 02:30 PM", "01/04/2024 03:00 PM", None),
])
def test_times_as_people_write_them(tmp_path, a, b, said):
    p = ka.write(tmp_path / "t.csv", [row(a=a, b=b)])
    if a == "01/03/2024 02:30 PM":  # 3 January or 1 March: both fit
        with pytest.raises(Refused) as e:
            card.read_trades(p)
        assert "day first or month first" in e.value.text
        return
    tr = card.read_trades(p, open_ok=True)
    assert tr["entry_ts"][0] == T_IN and tr["exit_ts"][0] == (T_OUT if "/" not in str(b) else T_OUT + 70 * 86400 * NS)
    assert (said in " ".join(tr.notes)) if said else tr.notes == []


def test_a_time_in_no_known_shape_is_one_line(tmp_path):
    with pytest.raises(Refused) as e:
        read(tmp_path, row(a="yesterday", b="today"))
    assert "yesterday" in e.value.text


def test_thousands_separators_in_a_trade_list(tmp_path):
    tr = read(tmp_path, row(qty="1,100", ep="100.5", xp="101.25"))
    assert tr["qty"].tolist() == [1100]


def listed(tmp_path, n=60, last=None):
    d = ka.weekdays("2024-01-02", n + 5)
    rng = np.random.default_rng(3)
    rows = [row(a=f"{d[i]}T14:30:00Z", b=f"{d[i + 1]}T15:00:00Z", xp=round(100 * (1 + rng.normal(0.002, 0.01)), 4)) for i in range(n)]
    return rows + ([last] if last else []), d


def test_only_a_blank_time_and_price_is_a_trade_still_open(tmp_path):
    rows, d = listed(tmp_path)
    half = row(a=f"{d[61]}T14:30:00Z", b=f"{d[62]}T15:00:00Z", xp="")
    c = ka.card(["--trades", ka.write(tmp_path / "t.csv", rows + [half]), "--capital", "100000"], tmp_path)
    assert not c.get("open_at_end") and "1 trade(s) left out: an exit time but no exit price" in " ".join(c["report"])
    assert c["metrics"]["trades"] == 60


@pytest.mark.parametrize("cmd", [["band", "--trades"], ["snooping", "erase", "--trades"],
                                 ["slices", "--dims", "weekday,symbol", "--trades"]])
def test_checks_of_closed_trades_leave_the_open_one_out_and_say_so(tmp_path, capsys, monkeypatch, cmd):
    monkeypatch.chdir(tmp_path)  # `slices` logs its tries in the lab it runs in
    rows, d = listed(tmp_path, last=None)
    still = row(a=f"{d[61]}T14:30:00Z", b="", xp="")
    p, q = ka.write(tmp_path / "t.csv", rows + [still]), ka.write(tmp_path / "closed.csv", rows)
    capsys.readouterr()
    code, out = ka.cli_run([*cmd, str(p)], tmp_path)
    err = capsys.readouterr().err
    assert code == 0 and "1 trade(s) in the list were still open" in err, out
    assert ka.cli_run([*cmd, str(q)], tmp_path)[1].replace("closed.csv", "t.csv") == out


def test_robustness_rows_and_mae_leave_the_open_trade_out(tmp_path, capsys):
    rows, d = listed(tmp_path)
    p = ka.write(tmp_path / "t.csv", rows + [row(a=f"{d[61]}T14:30:00Z", b="", xp="")])
    bars, lab = ka.write(tmp_path / "b.csv", ka.daily_bars("2024-01-02", 80)), ka.lab(tmp_path)
    assert ka.cli_run(["record", "--label", "v1", "--trades", p, "--bars", bars, "--lab", lab], tmp_path)[0] == 0
    capsys.readouterr()
    code, out = ka.cli_run(["robustness", "rows", "latest", "--json", "--lab", lab], tmp_path)
    assert code == 0 and "still open" in capsys.readouterr().err, out
    code, out = ka.cli_run(["mae", "--trades", p, "--bars", bars, "--lab", lab], tmp_path)
    assert code == 0 and "still open" in capsys.readouterr().err, out


def test_mae_is_logged_for_a_list_with_a_trade_still_open(tmp_path):
    from quantwright import records
    rows, d = listed(tmp_path)
    p = ka.write(tmp_path / "t.csv", rows + [row(a=f"{d[61]}T14:30:00Z", b="", xp="")])
    lab = ka.lab(tmp_path)
    records.mae_shown("s", p, lab)
    assert records.tested_exit("s", p, lab) is None


def test_two_lists_that_differ_in_a_left_out_trades_exit_are_two_tested_exits(tmp_path):
    from quantwright import records
    rows, lab = sixty(), ka.lab(tmp_path)
    rows[7].update(entry_ts=rows[7]["exit_ts"], exit_ts=rows[7]["entry_ts"])
    p = ka.write(tmp_path / "t.csv", rows)
    records.mae_shown("s", p, lab)
    assert records.tested_exit("s", p, lab) is None
    q = ka.write(tmp_path / "u.csv", [{**r, "exit_price": 90} if i == 7 else r for i, r in enumerate(rows)])
    assert records.tested_exit("s", q, lab)


@pytest.mark.parametrize("entry", ["", "-"])
def test_a_blank_entry_is_no_exit_before_its_entry(tmp_path, entry):
    rows = sixty()[:20]
    blank = [{**r, "entry_ts": entry} for r in rows]
    tr = read(tmp_path, *rows[:7], blank[7], *rows[8:])
    assert tr.kept.tolist() == [i for i in range(20) if i != 7]
    assert "1 row(s) left out: no entry time, entry price or quantity." in tr.notes and "exit before" not in " ".join(tr.notes)
    with pytest.raises(Refused) as e:
        read(tmp_path, *blank[:12], *rows[12:])
    assert "12 of 20 trades have no entry time" in e.value.text and "before they enter" not in e.value.text
    back = [{**r, "entry_ts": r["exit_ts"], "exit_ts": r["entry_ts"]} for r in rows]
    with pytest.raises(Refused) as e:
        read(tmp_path, *blank[:6], *back[6:12], *rows[12:])
    assert "12 of 20 trades" in e.value.text and "6 have no entry time" in e.value.text and "6 exit before they enter" in e.value.text


def test_an_unreadable_entry_is_named_as_that(tmp_path):
    rows = sixty()[:20]
    tr = read(tmp_path, *rows[:7], {**rows[7], "entry_ts": "soon"}, *rows[8:])
    assert "trade 8's entry_ts is 'soon'" in " ".join(tr.notes) and "exit before" not in " ".join(tr.notes)
    with pytest.raises(Refused) as e:
        read(tmp_path, *[{**r, "entry_ts": "soon"} for r in rows[:12]], *rows[12:])
    assert "trade 1's entry_ts is 'soon'" in e.value.text and "before they enter" not in e.value.text
