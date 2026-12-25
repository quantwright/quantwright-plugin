# SPDX-License-Identifier: MIT
"""Two cases once made the "before costs" line false: a trade list with its own
pnl column (with no costs file the card uses that column as it is, often after the user's own costs), and an explicit
--costs path that does not exist (costs.load read it as "no costs"). The pnl case now says qwk took no costs off, and
a missing explicit --costs file is refused; a missing default .quant/costs.toml still means no costs file. The "No lab
here" lines say where to type init."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

from quantwright import artifact, cli
from quantwright import card as card_mod
from quantwright.lab import band, codex, guard
from quantwright.lab import cli as lab_cli

ROOT = Path(__file__).resolve().parents[2]
TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price\n"
          "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\n"
          "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5\n")
PNL_TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl\n"
              "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101,0.9\n"
              "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5,0.4\n")
BEFORE = ("Before costs: no costs file was found (no --costs given, and none at .quant/costs.toml), so no commission, "
          "slippage or other costs were taken off these figures.")  # the path the card checked
OWN_PNL = ("No costs taken off by qwk: no costs file was found (no --costs given, and none at .quant/costs.toml). "
           "These figures use your trade list's pnl column as it is, with whatever costs your own backtest charged.")
NO_LAB = "No lab here: type /quantwright:init in Claude Code ($quantwright:init in Codex) first."


def run(tmp_path: Path, trades: str, *args) -> tuple[int, str, str]:
    (tmp_path / "t.csv").write_text(trades, encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    os.chdir(tmp_path)
    try:
        code = cli.main(["card", "--json", "--trades", "t.csv", "--capital", "10000", *args], cli.Deps(out=out, err=err))
    finally:
        os.chdir(old)
    return code, out.getvalue(), err.getvalue()


def test_no_pnl_column_and_no_costs_file_says_before_costs(tmp_path):
    code, out, err = run(tmp_path, TRADES)
    cd = json.loads(out)
    assert code == 0 and card_mod.BEFORE_COSTS.format(path=".quant/costs.toml") == BEFORE and cd["before_costs"] == BEFORE
    assert "qwk_took_no_costs" not in cd and BEFORE in cd["report"]
    assert artifact.preview_text({**cd, "mode": 2}).endswith(" (before costs)")


def test_a_pnl_column_and_no_costs_file_says_qwk_took_no_costs_off(tmp_path):
    code, out, err = run(tmp_path, PNL_TRADES)
    cd = json.loads(out)
    assert code == 0 and card_mod.OWN_PNL_COSTS.format(path=".quant/costs.toml") == OWN_PNL
    assert "before_costs" not in cd and cd["qwk_took_no_costs"] == OWN_PNL
    keys = list(cd)
    assert keys.index("qwk_took_no_costs") + 1 == keys.index("metrics")
    assert cd["report"][2] == OWN_PNL and not any(l.startswith("Before costs") for l in cd["report"])
    assert artifact.preview_text({**cd, "mode": 2}).endswith(" (qwk took no costs off)")
    assert "before costs" not in artifact.preview_text({**cd, "mode": 2})


def test_a_card_that_drops_its_figures_drops_the_pnl_line_too(tmp_path):
    (tmp_path / "t.csv").write_text(PNL_TRADES, encoding="utf-8")
    c = card_mod.build(tmp_path / "t.csv", capital=10000, lab=tmp_path)
    c2 = card_mod.apply_mode({**c, "mode": 2, "mode2_share_text": False})
    assert c2["metrics"] is None and "qwk_took_no_costs" not in c2


def test_an_explicit_costs_path_that_does_not_exist_is_refused(tmp_path):
    code, out, err = run(tmp_path, TRADES, "--costs", "nope.toml")
    assert code == 2 and out == "" and err.strip() == "Not checked: no costs file at nope.toml. Nothing was made."


def test_a_missing_default_costs_file_still_means_no_costs_file(tmp_path):
    (tmp_path / ".quant").mkdir()
    code, out, _ = run(tmp_path, TRADES)
    assert code == 0 and json.loads(out)["before_costs"] == BEFORE


def test_the_tear_sheet_shows_either_line():
    html = (ROOT / "templates" / "artifact" / "tear-sheet.html").read_text(encoding="utf-8")
    assert "card.before_costs||card.qwk_took_no_costs" in html


def test_the_no_lab_lines_say_where_to_type_init(tmp_path):
    assert lab_cli.NOT_A_LAB == NO_LAB
    written = NO_LAB.replace(" first.", " first. Nothing was written.")
    assert guard.NO_LAB == written
    assert band.install(tmp_path) == (1, written)
    assert codex.install_hook(tmp_path, no_tradingview=True) == (1, written)
