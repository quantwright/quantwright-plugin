# SPDX-License-Identifier: MIT
"""`qwk costs from-fills`: medians equal a hand computation; too few fills write nothing; a TradingView
file is refused; an existing costs.toml is never overwritten without --replace."""
from __future__ import annotations

import io
import tomllib

import pytest

from quantwright import cli, costs

MEDIAN_ONE = [0, 1, 1, 1, 1, 1, 1, 1, 1, 12, 12]  # ticks adverse: hand median 1, hand mean 32/11 (about 2.9)


def fills_csv(path, buy=MEDIAN_ONE, sell=MEDIAN_ONE, comm=0.62, extra_header="", extra_cell=""):
    rows = ["time,symbol,side,qty,fill_price,intended_price,commission,session" + extra_header]
    for i, t in enumerate(buy):
        rows.append(f"2029-03-{i + 1:02d}T14:30:00,MNQZ9,buy,1,{20000 + t * 0.25},20000,{comm if i else 5.0},RTH{extra_cell}")
    for i, t in enumerate(sell):
        rows.append(f"2029-04-{i + 1:02d}T14:30:00,MNQZ9,sell,1,{20000 - t * 0.25},20000,{comm},ETH{extra_cell}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def test_medians_equal_the_hand_computation(tmp_path):
    f = fills_csv(tmp_path / "fills.csv")
    out = tmp_path / "costs.toml"
    code, _, _ = run(["costs", "from-fills", str(f), "--out", str(out)])
    assert code == 0
    text = out.read_text()
    doc = tomllib.loads(text)
    assert doc["slippage"] == {"value": 1.0, "unit": "ticks", "tick_size": 0.25}  # the median; a mean would be 2.9
    assert doc["commission"] == {"value": 0.62, "unit": "per_contract"}  # the median; the 5.0 outlier is ignored
    assert "median slippage, MNQ buy: 1 ticks (n = 11)" in text
    assert "median slippage, MNQ sell: 1 ticks (n = 11)" in text
    assert "median slippage, MNQ both RTH: 1 ticks (n = 11)" in text
    assert "n = 22 fills" in text and "2029-03-01T14:30:00 to 2029-04-11T14:30:00" in text
    costs.parse(doc)  # the kit's own reader accepts what was written


def test_a_fill_better_than_intended_is_not_written_as_a_gain(tmp_path):
    f = fills_csv(tmp_path / "fills.csv", buy=[-2] * 11, sell=[-2] * 11)
    out = tmp_path / "costs.toml"
    assert run(["costs", "from-fills", str(f), "--out", str(out)])[0] == 0
    assert tomllib.loads(out.read_text())["slippage"]["value"] == 0.0


def test_too_few_fills_say_so_and_write_nothing(tmp_path):
    f = fills_csv(tmp_path / "fills.csv", buy=[1] * 9, sell=[1] * 10)
    out = tmp_path / "costs.toml"
    code, _, err = run(["costs", "from-fills", str(f), "--out", str(out)])
    assert code == 2 and "Only 19 fills" in err and "Nothing was written" in err
    assert not out.exists()


@pytest.mark.parametrize("name,head,cell", [("fills.csv", ",source", ",my TradingView List of trades"),
                                            ("tradingview-fills.csv", "", "")])
def test_tradingview_rows_are_refused(tmp_path, name, head, cell):
    f = fills_csv(tmp_path / name, extra_header=head, extra_cell=cell)
    out = tmp_path / "costs.toml"
    code, _, err = run(["costs", "from-fills", str(f), "--out", str(out)])
    assert code == 2 and "TradingView" in err and "Nothing was written" in err and not out.exists()


def test_tradingview_trade_list_is_refused(tmp_path):
    f = tmp_path / "list.csv"
    f.write_text("Trade #,Type,Date/Time,Signal,Price USD,Profit USD\n1,Entry long,2029-01-01 10:00,L,100,5\n")
    code, _, err = run(["costs", "from-fills", str(f), "--out", str(tmp_path / "c.toml")])
    assert code == 2 and "TradingView" in err


def test_an_existing_costs_toml_is_not_overwritten_without_replace(tmp_path):
    f = fills_csv(tmp_path / "fills.csv")
    out = tmp_path / "costs.toml"
    mine = 'commission = { value = 9, unit = "per_contract" }\n'
    out.write_text(mine)
    code, _, err = run(["costs", "from-fills", str(f), "--out", str(out)])
    assert code == 2 and "--replace" in err and "-commission = { value = 9" in err
    assert out.read_text() == mine
    assert run(["costs", "from-fills", str(f), "--out", str(out), "--replace"])[0] == 0
    assert "slippage" in tomllib.loads(out.read_text())


def test_default_target_is_the_labs_costs_toml(tmp_path):
    f = fills_csv(tmp_path / "fills.csv")
    assert run(["costs", "from-fills", str(f), "--lab", str(tmp_path)])[0] == 0
    assert (tmp_path / ".quant" / "costs.toml").exists()
