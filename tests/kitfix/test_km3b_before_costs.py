# SPDX-License-Identifier: MIT
"""A card made without costs says "before costs" beside its figures. Seen once: `qwk card` run
without `--costs` gave a deflated Sharpe on pre-cost trades, and the agent set it beside a net return (-6.7% card,
-9.9% net) without reconciling them. The card now says "before costs" next to its figures wherever they show (the JSON,
its report lines, the tear sheet, the mode-2 preview text), and idea says to make the card with the study's costs and
never to pair a before-costs card with a net return."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path

from quantwright import artifact, cli
from quantwright import card as card_mod

ROOT = Path(__file__).resolve().parents[2]
TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price\n"
          "2024-01-02T15:00:00Z,2024-01-03T15:00:00Z,long,1,100,101\n"
          "2024-01-04T15:00:00Z,2024-01-05T15:00:00Z,short,1,101,100.5\n")
BEFORE = ("Before costs: no costs file was found (no --costs given, and none at .quant/costs.toml), so no commission, "
          "slippage or other costs were taken off these figures.")  # the path the card checked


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


def test_a_card_with_no_costs_says_before_costs_next_to_its_figures(tmp_path):
    cd = card(tmp_path)
    assert card_mod.BEFORE_COSTS.format(path=".quant/costs.toml") == BEFORE
    keys = list(cd)
    assert cd["before_costs"] == BEFORE and keys.index("before_costs") + 1 == keys.index("metrics")
    rep = cd["report"]
    assert [l.split(":", 1)[0] for l in rep] == ["Tries", "Trades", "Before costs", "Costs", "Hold-out",
                                                "Sharpe and drawdown", "Dates", "Buy-and-hold"]
    assert rep[2] == BEFORE


def test_a_card_with_costs_carries_no_before_costs_line(tmp_path):
    (tmp_path / "costs.toml").write_text('commission = { value = 1, unit = "bp_notional" }\n', encoding="utf-8")
    cd = card(tmp_path, "--costs", "costs.toml")
    assert "before_costs" not in cd and not any(l.startswith("Before costs") for l in cd["report"])


def test_the_lab_costs_file_counts_as_costs_passed(tmp_path):
    (tmp_path / ".quant").mkdir()
    (tmp_path / ".quant" / "costs.toml").write_text('commission = { value = 1, unit = "bp_notional" }\n', encoding="utf-8")
    assert "before_costs" not in card(tmp_path)


def test_a_card_that_drops_its_figures_drops_before_costs(tmp_path):
    t = tmp_path / "t.csv"
    t.write_text(TRADES, encoding="utf-8")
    c = card_mod.build(t, capital=10000, lab=tmp_path)
    assert c["before_costs"] == BEFORE  # relative to the lab folder
    c2 = card_mod.apply_mode({**c, "mode": 2, "mode2_share_text": False})
    assert c2["metrics"] is None and "before_costs" not in c2


def test_the_tear_sheet_shows_before_costs_above_its_figure_tiles():
    html = (ROOT / "templates" / "artifact" / "tear-sheet.html").read_text(encoding="utf-8")
    sheet = html[html.index('<section data-section="tear-sheet">'):]
    assert sheet.index("data-qw-before-costs") < sheet.index("data-tiles")
    assert 'qs("[data-qw-before-costs]")' in html and "card.before_costs" in html


def test_the_mode2_preview_text_says_before_costs():
    c = {"mode": 2, "metrics": {"sharpe": 0.5}, "before_costs": BEFORE}
    assert artifact.preview_text(c) == "Sharpe: 0.50 (before costs)"
    assert artifact.preview_text({"mode": 2, "metrics": {"sharpe": 0.5}}) == "Sharpe: 0.50"
