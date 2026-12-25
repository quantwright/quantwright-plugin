# SPDX-License-Identifier: MIT
"""What a card, a peek, an audit and a verify say for a list that holds its own fills, a German price file and someone else's bundle."""
import csv
import datetime as dt
import math
import subprocess
import sys

import pytest

from quantwright import card, verify
from quantwright.data import contract, peek
from quantwright.util import Refused

BARS = []
_d = dt.date(2020, 1, 1)
for _i in range(120):
    _d += dt.timedelta(days=3 if _d.weekday() == 4 else 1)
    _o, _c = 100 + 10 * math.sin(_i / 9), 100 + 10 * math.sin((_i + 0.7) / 9)
    BARS.append((_d.isoformat(), round(_o, 2), round(max(_o, _c) + 1, 2), round(min(_o, _c) - 1, 2), round(_c, 2)))
TRADES = [(i, i + 7) for i in range(5, 104, 9)] + [(112, 119)]  # signal bar + 1 is the entry; the last exit is on the last bar


def lab(tmp_path, entry, fill=True, trades=TRADES, end=BARS[-1][0]):
    """entry(a, b) -> (entry stamp, exit stamp, entry price, exit price)"""
    with open(tmp_path / "bars.csv", "w", newline="") as f:
        csv.writer(f).writerows([("session_date", "open", "high", "low", "close", "volume"), *((*b, 1000) for b in BARS)])
    with open(tmp_path / "t.csv", "w", newline="") as f:
        csv.writer(f).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol"),
                                 *((e, x, "long", 50, p, q, "SIM-X") for e, x, p, q in (entry(a, b) for a, b in trades))])
    (tmp_path / "costs.toml").write_text('commission = { value = 2.5, unit = "bp_notional" }\n' + ('fill = "next_bar_open"\n' if fill else ""))
    return card.build(tmp_path / "t.csv", capital=10_000, bars_path=tmp_path / "bars.csv", costs_path=tmp_path / "costs.toml", lab=tmp_path,
                      start=BARS[0][0], end=end)


def filled(a, b):
    return BARS[a][0], BARS[b][0], BARS[a][1], BARS[b][1]


def net_of(trades, cost=2.5e-4):
    return sum(50 * (q - p) - 50 * cost * (p + q) for _, _, p, q in trades) / 10_000


def test_a_list_filled_again_says_so_and_what_its_own_prices_give(tmp_path):
    """The list may hold fills or signals; its prices can't tell which, so the card does what costs.toml says and shows both returns."""
    trades = [filled(a, b) for a, b in TRADES[:-1]]
    again = [filled(a + 1, b + 1) for a, b in TRADES[:-1]]
    c = lab(tmp_path, filled, trades=TRADES[:-1])
    assert c["metrics"]["strategy_return"] == pytest.approx(net_of(again), abs=1e-4)
    (note,) = [n for n in c["notes"] if n.startswith("`fill = ")]
    assert "in costs.toml filled every entry and exit again, at the next bar's open" in note and f"the return is {net_of(trades):+.1%}." in note
    kept = lab(tmp_path, filled, fill=False, trades=TRADES[:-1])
    assert kept["metrics"]["strategy_return"] == pytest.approx(net_of(trades), abs=1e-4) and not any(n.startswith("`fill = ") for n in kept["notes"])
    assert kept["metrics"]["buy_hold_return"] == pytest.approx(BARS[-1][4] / BARS[0][4] - 1, abs=1e-4)
    assert kept["buy_hold_note"].startswith("Buy-and-hold: from the first tested bar's close to the last one's.")


def test_a_list_filled_past_the_tested_dates_says_why_the_drawdown_is_missing(tmp_path):
    """The last exit is on the last tested day, a Friday with bars after it (hidden years): a bar later it is outside the tested dates."""
    friday = next(i for i in range(105, 118) if dt.date.fromisoformat(BARS[i][0]).weekday() == 4)
    c = lab(tmp_path, filled, trades=[*TRADES[:-1], (100, friday)], end=BARS[friday][0])
    (note,) = [n for n in c["notes"] if n.startswith("`fill = ")]
    assert "bars_not_used" in c and note.endswith("That is why the daily drawdown and buy-and-hold are missing here.")
    c = lab(tmp_path, filled, trades=[*TRADES[:-1], (100, friday)], end=BARS[friday][0], fill=False)
    assert "bars_not_used" not in c and c["metrics"]["buy_hold_return"] is not None


def test_a_list_whose_last_exit_has_no_next_bar_is_told_the_way_out(tmp_path):
    with pytest.raises(Refused) as e:
        lab(tmp_path, filled)
    assert "take `fill` out" in e.value.text


def test_a_rule_that_knew_its_bar_gets_no_better_headline(tmp_path):
    """Priced at the open of the bar whose close it was decided on: the figure on top stays the one a bar later."""
    up = [(i, i + 1) for i in range(1, 110, 3) if BARS[i][4] > BARS[i][1]]
    c = lab(tmp_path, filled, trades=up)
    a_bar_later = net_of([filled(a + 1, b + 1) for a, b in up])
    assert c["metrics"]["strategy_return"] == pytest.approx(a_bar_later, abs=1e-4) and a_bar_later < net_of([filled(a, b) for a, b in up])
    assert any("only if the list holds your fills and the rule knew each one before it happened" in n for n in c["notes"])


GERMAN = "Datum;Eröffnung;Hoch;Tief;Schluss;Stück\n02.01.2020;84,10;85,00;83,90;84,70;1200\n03.01.2020;84,60;85,40;84,20;85,10;1300\n"


def test_a_german_file_keeps_its_names_and_is_sent_to_the_converter(tmp_path):
    (tmp_path / "h.csv").write_text(GERMAN, encoding="utf-8")
    assert [c["name"] for c in peek.peek(tmp_path / "h.csv")["columns"]] == ["Datum", "Eröffnung", "Hoch", "Tief", "Schluss", "Stück"]
    with pytest.raises(Refused) as e:
        contract.bars_table(tmp_path / "h.csv")
    assert "qwk data add h.csv --recipe auto" in e.value.text and "parse error" not in e.value.text


def test_a_broken_comma_file_is_not_called_a_semicolon_file(tmp_path):
    (tmp_path / "x.csv").write_text("date,open,high,low,close\n2020-01-02,1,2,1\n")
    with pytest.raises(Refused) as e:
        contract.bars_table(tmp_path / "x.csv")
    assert "semicolon" not in e.value.text


def test_hidden_characters_still_leave_a_column_name():
    assert peek.sanitise("clo\u200bse\u202e", 0) == "close"


def test_verify_says_when_only_the_labels_differ_and_names_figures_first():
    theirs = {"metrics": {"sharpe": 1.0, "max_dd": -0.2}, "run_id": "run-a", "inputs": {"bars": "a.csv"}}
    assert verify._same_figures(theirs, {**theirs, "run_id": "run-b"}) == "; the card's 2 figures are the same as yours"
    other = {**theirs, "metrics": {"sharpe": 1.1, "max_dd": -0.2}, "inputs": {"bars": "b.csv"}}
    assert verify._same_figures(theirs, other) == ""
    assert verify._card_diffs(theirs, other) == ["metrics.sharpe", "inputs.bars"]


def test_the_converter_template_still_compiles():
    from pathlib import Path
    p = Path(__file__).resolve().parents[2] / "data-adapter" / "converter_template.py"
    assert subprocess.run([sys.executable, "-I", "-c", f"compile(open({str(p)!r}, encoding='utf-8').read(), 'x', 'exec')"]).returncode == 0
