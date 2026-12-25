# SPDX-License-Identifier: MIT
"""`qwk card --json` carries the report's first lines in order (tries, trades, costs,
hold-out), each copied from the card's own fields, right after the header, so the agent copies one block."""
import io
import json
import os
from pathlib import Path

from quantwright import cli

TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price\n"
          "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\n"
          "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5\n")


def card(tmp_path: Path, *args) -> dict:
    (tmp_path / "t.csv").write_text(TRADES, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    os.chdir(tmp_path)
    try:
        assert cli.main(["card", "--json", "--trades", "t.csv", "--capital", "10000", *args],
                        cli.Deps(out=out, err=err)) == 0, err.getvalue()
    finally:
        os.chdir(old)
    return json.loads(out.getvalue())


def test_the_report_is_in_order_and_copied_from_the_card(tmp_path):
    cd = card(tmp_path, "--tries-declared", "7")
    rep = cd["report"]
    assert [l.split(":", 1)[0] for l in rep] == ["Tries", "Trades", "Before costs", "Costs", "Hold-out",
                                                "Sharpe and drawdown", "Dates", "Buy-and-hold"]  # no bars, no dates
    assert rep[0] == f"Tries: {cd['tries']['text']}" == "Tries: 7 typed by you (0 logged in this study on your machine)"
    assert rep[1] == f"Trades: 2 ({cd['cannot_judge'][0]['text']})"
    assert rep[2] == cd["before_costs"]
    assert rep[3] == f"Costs: {cd['assumptions']['text']}"
    assert rep[4] == f"Hold-out: {cd['holdout']}"
    keys = list(cd)
    assert keys.index("report") == keys.index("record_url") + 1 < keys.index("tries")  # met before the figures


def test_cost_flags_ride_on_the_costs_line(tmp_path):
    (tmp_path / "costs.toml").write_text('commission = { value = 0, unit = "bp_notional" }\n'
                                         'slippage = { value = 0, unit = "bp_notional" }\n', encoding="utf-8")
    cd = card(tmp_path, "--costs", "costs.toml")
    assert cd["cost_flags"] and cd["report"][2].endswith(f"(flags: {', '.join(cd['cost_flags'])})")
