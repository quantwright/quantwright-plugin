# SPDX-License-Identifier: MIT
"""The card's no-costs lines name the costs path it actually checked (relative to the lab folder, so
the card's fingerprint does not depend on where it ran); the pnl-column line no longer leads with "Costs:" (the report already
has a Costs line); and qwk kelly, qwk import tv-csv and qwk risk-grid refuse a missing explicit --costs file the way
qwk card does, through one helper (costs.load_from)."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
for d in ("k4", "k4b", "ky"):
    sys.path.insert(0, str(HERE.parent / d))

import k4_fixtures as fx  # noqa: E402
from test_ky_kelly import trades as kelly_trades  # noqa: E402
from test_tvread import make_list  # noqa: E402

from quantwright import cli, costs  # noqa: E402

TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price\n"
          "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\n"
          "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5\n")
PNL_TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl\n"
              "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101,0.9\n"
              "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5,0.4\n")


def before(path: str) -> str:
    return (f"Before costs: no costs file was found (no --costs given, and none at {path}), so no commission, slippage "
            "or other costs were taken off these figures.")


def own_pnl(path: str) -> str:
    return (f"No costs taken off by qwk: no costs file was found (no --costs given, and none at {path}). These figures "
            "use your trade list's pnl column as it is, with whatever costs your own backtest charged.")


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setenv("QWK_HOME", str(tmp_path / "qwk"))
    monkeypatch.setenv("HOME", str(tmp_path))
    w = tmp_path / "work"
    w.mkdir()
    monkeypatch.chdir(w)
    return w


def card(work: Path, trades: str, *args) -> dict:
    (work / "t.csv").write_text(trades, encoding="utf-8")
    code, out, err = run(["card", "--json", "--trades", "t.csv", "--capital", "10000", *args])
    assert code == 0, err
    return json.loads(out)


def test_the_before_costs_line_names_the_path_it_checked(work):
    assert card(work, TRADES)["before_costs"] == before(".quant/costs.toml")
    lab = work.parent / "lab"
    lab.mkdir()
    assert card(work, TRADES, "--lab", str(lab))["before_costs"] == before(".quant/costs.toml")  # lab-relative


def test_the_pnl_column_line_names_the_path_and_does_not_lead_with_costs(work):
    cd = card(work, PNL_TRADES)
    assert cd["qwk_took_no_costs"] == own_pnl(".quant/costs.toml")
    assert [l.split(":", 1)[0] for l in cd["report"]] == ["Tries", "Trades", "No costs taken off by qwk", "Costs",
                                                         "Hold-out", "Sharpe and drawdown", "Dates", "Buy-and-hold"]


def test_the_shared_helper_refuses_only_a_missing_explicit_file(work):
    with pytest.raises(costs.Refused) as e:
        costs.load_from("nope.toml")
    assert e.value.text == "Not checked: no costs file at nope.toml. Nothing was made." and e.value.code == 2
    assert costs.load_from(None, lab=work) is None


MISSING = "Not checked: no costs file at nope.toml. Nothing was made."


def test_kelly_refuses_a_missing_costs_file(work):
    path, _ = kelly_trades(work)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.5", "--tries-declared", "20", "--costs", "nope.toml"])
    assert (code, out, err.strip()) == (2, "", MISSING)


def test_risk_grid_refuses_a_missing_costs_file(work):
    path = fx.trades_csv(work / "t.csv", fx.sim_trades(60))
    code, out, err = run(["risk-grid", "--trades", str(path), "--prop-drawdown", "500", "--prop-target", "300",
                          "--risk-levels", "1", "--costs", "nope.toml"])
    assert (code, out, err.strip()) == (2, "", MISSING)


def test_import_tv_csv_refuses_a_missing_costs_file(work):
    path, _ = make_list(work, 20)
    code, out, err = run(["import", "tv-csv", str(path), "--account", "personal", "--costs", "nope.toml"])
    assert (code, out, err.strip()) == (2, "", MISSING)
