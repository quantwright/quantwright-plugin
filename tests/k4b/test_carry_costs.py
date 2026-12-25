# SPDX-License-Identifier: MIT
"""Borrow and financing costs in costs.toml: notional x rate x days held / 365."""
from __future__ import annotations

import numpy as np
import pytest

from quantwright import card
from quantwright.costs import load, parse
from quantwright.util import Refused


def _trades(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol\n"
                 "2024-01-02T15:00:00,2024-01-12T15:00:00,short,100,50,50,SIMSTOCK\n"
                 "2024-01-02T15:00:00,2024-01-04T03:00:00,long,10,200,200,SIMSTOCK\n")
    return p


def test_carry_equals_the_hand_reference(tmp_path):
    c = parse({"borrow": {"rate_bp_per_year": 365}, "financing": {"rate_bp_per_year": 730, "side": "both"}})
    tr = card.read_trades(_trades(tmp_path))
    pnl = card.net_pnl(tr, c, None, 1.0)
    short = 50 * 100 * (365 + 730) / 1e4 * 10 / 365        # 10 days: borrow + financing on the short
    long_ = 200 * 10 * 730 / 1e4 * 1.5 / 365                # 1.5 days: financing only on the long
    assert np.allclose(pnl, [-short, -long_], rtol=0, atol=1e-9)
    assert "borrow 365 bp a year on shorts" in c.text() and "financing 730 bp" in c.text()


def test_borrow_is_never_charged_on_longs_and_default_financing_is_longs_only(tmp_path):
    tr = card.read_trades(_trades(tmp_path))
    b = card.net_pnl(tr, parse({"borrow": {"rate_bp_per_year": 100}}), None, 1.0)
    assert b[1] == 0 and b[0] < 0
    f = card.net_pnl(tr, parse({"financing": {"rate_bp_per_year": 100}}), None, 1.0)
    assert f[0] == 0 and f[1] < 0


def test_a_planted_carry_on_the_wrong_side_is_caught(tmp_path, monkeypatch):
    """Must-fail: borrow charged on longs moves the long trade's P&L off the reference."""
    from quantwright import costs as C
    real = C.Costs.carry
    monkeypatch.setattr(C.Costs, "carry", lambda self, p, q, m, side, d, s=1.0: real(self, p, q, m, -abs(side), d, s))
    tr = card.read_trades(_trades(tmp_path))
    b = card.net_pnl(tr, parse({"borrow": {"rate_bp_per_year": 100}}), None, 1.0)
    assert b[1] != 0


@pytest.mark.parametrize("doc,msg", [({"borrow": {"rate_bp_per_year": -1}}, "negative"),
                                     ({"borrow": {"rate_bp_per_year": 1, "side": "long"}}, "shorts only"),
                                     ({"financing": {"rate_bp_per_year": 1, "side": "sideways"}}, "long, short or both"),
                                     ({"financing": 5}, "rate_bp_per_year")])
def test_bad_carry_fields_are_refused(doc, msg):
    with pytest.raises(Refused, match=msg):
        parse(doc)


def test_toml_round_trip(tmp_path):
    p = tmp_path / "costs.toml"
    p.write_text('borrow = { rate_bp_per_year = 50 }\nfinancing = { rate_bp_per_year = 500, side = "long" }\n')
    c = load(p)
    assert c.borrow == {"rate_bp_per_year": 50.0} and c.financing["side"] == "long"


def _card(tmp_path, toml: str | None, rows: str):
    t = tmp_path / "trades.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol\n" + rows)
    c = None
    if toml is not None:
        c = tmp_path / "costs.toml"
        c.write_text(toml)
    return card.build(t, capital=100000, costs_path=c, lab=tmp_path)


ROWS = ("2024-01-02T15:00:00,2024-01-12T15:00:00,short,100,50,48,SIMSTOCK\n"
        "2024-01-02T15:00:00,2024-01-04T03:00:00,long,10,200,205,SIMSTOCK\n")


def test_at_1b_222_the_card_states_the_borrow_and_financing_amounts(tmp_path):
    out = _card(tmp_path, 'commission = { value = 1, unit = "per_share" }\nborrow = { rate_bp_per_year = 365 }\n'
                          'financing = { rate_bp_per_year = 730, side = "both" }\n', ROWS)
    borrow = 50 * 100 * 365 / 1e4 * 10 / 365                                     # the short, 10 days
    financing = 50 * 100 * 730 / 1e4 * 10 / 365 + 200 * 10 * 730 / 1e4 * 1.5 / 365  # both trades, 10 and 1.5 days
    cc = out["carry_costs"]
    assert abs(cc["borrow"] - borrow) <= 1e-9 and abs(cc["financing"] - financing) <= 1e-9
    assert set(cc) == {"borrow", "financing", "text"}
    assert cc["text"] == ("Carry costs taken from these results, in your trade list's currency: stock borrow on shorts "
                          f"{borrow:,.2f}; financing on every position {financing:,.2f}. Each is your stated yearly "
                          "rate over the calendar days each trade was held.")
    # the amounts are what net P&L lost to carry: gross - commission - carry, by hand
    gross = (50 - 48) * 100 + (205 - 200) * 10
    commission = 2 * (100 + 10)
    assert abs(out["metrics"]["strategy_return"] - (gross - commission - borrow - financing) / 100000) <= 1e-9


def test_at_1b_222_only_what_applied_is_stated(tmp_path):
    out = _card(tmp_path, 'borrow = { rate_bp_per_year = 365 }\nfinancing = { rate_bp_per_year = 100 }\n',
                "2024-01-02T15:00:00,2024-01-12T15:00:00,short,100,50,48,SIMSTOCK\n")   # longs-only financing, no long
    assert set(out["carry_costs"]) == {"borrow", "text"} and "financing" not in out["carry_costs"]["text"]


LONG_ONLY = "2024-01-02T15:00:00,2024-01-12T15:00:00,long,100,50,48,SIMSTOCK\n"


@pytest.mark.parametrize("toml,rows", [(None, ROWS), ('commission = { value = 1, unit = "per_share" }\n', ROWS),
                                       ('borrow = { rate_bp_per_year = 365 }\n', LONG_ONLY),    # no short to borrow
                                       ('borrow = { rate_bp_per_year = 0 }\nfinancing = { rate_bp_per_year = 0 }\n', ROWS),
                                       ('costs_included = true\nborrow = { rate_bp_per_year = 365 }\n', ROWS)])
def test_at_1b_222_the_card_states_nothing_when_no_carry_applied(tmp_path, toml, rows):
    out = _card(tmp_path, toml, rows)
    assert "carry_costs" not in out and "Carry costs" not in card.dumps(out)

