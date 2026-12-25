# SPDX-License-Identifier: MIT
"""When the hold-out runs out: a second request refuses, the forward check runs on bars after
registration and shows the look count, and no draw is inserted."""
from __future__ import annotations

import pytest
from kb_fixtures import run

from quantwright import forwardcheck, records
from quantwright.lab import graph
from quantwright.util import Refused

REG = "2029-03-01T00:00:00Z"
TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl\n"
          "2029-02-20T15:00:00,2029-02-20T16:00:00,long,1,100,101,10\n"          # before registration
          "2029-03-02T15:00:00,2029-03-02T16:00:00,long,1,100,103,30\n"
          "2029-03-03T15:00:00,2029-03-03T16:00:00,short,1,100,101,-10\n")


@pytest.fixture
def lab(tmp_path):
    return tmp_path


def trades_file(tmp_path, text=TRADES):
    p = tmp_path / "trades.csv"
    p.write_text(text)
    return p


def counts(lab):
    ev = graph.read(lab)
    return (len(ev), records.logged_tries("s", str(lab)), sum(1 for e in ev if e.get("type") in ("run", "version")))


def test_the_first_request_warns_and_the_second_refuses_without_logging(lab):
    code, out, _ = run(["forward-check", "hidden-years", "--window", "SIM-7", "--study", "s", "--lab", str(lab)])
    assert code == 0 and out.strip() == forwardcheck.FIRST_WARNING
    before = counts(lab)
    code, out, err = run(["forward-check", "hidden-years", "--window", "SIM-7", "--study", "s", "--lab", str(lab)])
    assert code == 2 and err.strip() == forwardcheck.SECOND_REFUSED and out == ""
    assert counts(lab) == before                                    # nothing logged, no draw
    code, out, _ = run(["forward-check", "hidden-years", "--window", "SIM-8", "--study", "s", "--lab", str(lab)])
    assert code == 0                                                # other hidden years are another window


def test_a_look_that_qwk_sim_already_logged_counts_as_the_first(lab):
    records.record("hold-out look 1 on SIM-3", "s", params={"seed": 3}, lab=str(lab), kind="holdout_look", mode=4)
    with pytest.raises(Refused):
        forwardcheck.request_hidden_years("SIM-3", "s", str(lab))


def test_forward_check_uses_only_trades_after_registration_and_shows_the_looks(lab, tmp_path):
    f = trades_file(tmp_path)
    before = counts(lab)
    code, out, _ = run(["forward-check", "run", "--trades", str(f), "--registered-at", REG, "--study", "s", "--lab", str(lab)])
    assert code == 0
    import json
    r = json.loads(out)
    assert (r["look"], r["trades_after_registration"], r["net_pnl"], r["trades_left_out_before_registration"]) == (1, 2, 20.0, 1)
    assert "look 1" in r["text"] and "1 earlier trade left out" in r["text"]
    _, out, _ = run(["forward-check", "run", "--trades", str(f), "--registered-at", REG, "--study", "s", "--lab", str(lab)])
    assert json.loads(out)["look"] == 2 and "look 2" in json.loads(out)["text"]
    after = counts(lab)
    assert after[1:] == before[1:]                                  # logged tries and draws did not move
    assert after[0] == before[0] + 2                                # only the two look notes were logged


def test_no_trades_yet_is_said_plainly(lab, tmp_path):
    f = trades_file(tmp_path, TRADES.split("\n")[0] + "\n" + TRADES.split("\n")[1] + "\n")
    r = forwardcheck.forward_check(f, REG, "s", str(lab))
    assert r["trades_after_registration"] == 0 and r["net_pnl"] is None and "No trades opened after you registered" in r["text"]


def test_a_bad_registration_stamp_is_refused_and_logs_nothing(lab, tmp_path):
    f = trades_file(tmp_path)
    before = counts(lab)
    with pytest.raises(Refused):
        forwardcheck.forward_check(f, "last tuesday", "s", str(lab))
    assert counts(lab) == before


@pytest.mark.parametrize("symbols, pnl, net, unit, says", [
    (("NQZ6", "NQZ6"), None, 4000, "money", "net 4000 before costs (20 for each point of NQZ6)."),       # (+300 - 100) x 20
    (("NQZ6", "ESZ6"), None, 1000, "money", "net 1000 before costs (50 for each point of ESZ6, 20 for each point of NQZ6)."),
    (("AAA", "AAA"), None, 200, "points", "net 200 points (price change times quantity, before costs: the list has no pnl column and qwk "
                                          "doesn't know what a point of AAA is worth)."),
    (None, None, 200, "points", "doesn't know what a point is worth)."),
    (("AAA", "AAA"), (5990, -2010), 3980, None, "net 3980."),
], ids=["a future", "two futures", "no known contract", "no symbol", "its own pnl"])
def test_the_net_is_money_only_where_the_contract_is_known(lab, tmp_path, symbols, pnl, net, unit, says):
    """A long of +300 points and a short of -100 points, one contract each."""
    f = tmp_path / "t.csv"
    rows = ["2026-12-01,2026-12-02,long,1,20000,20300", "2026-12-03,2026-12-04,short,1,20000,20100"]
    f.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price" + (",symbol" if symbols else "") + (",pnl" if pnl else "") + "\n" + "".join(
        r + (f",{symbols[k]}" if symbols else "") + (f",{pnl[k]}" if pnl else "") + "\n" for k, r in enumerate(rows)))
    r = forwardcheck.forward_check(f, "2026-11-01T00:00:00Z", "s", str(lab))
    assert (r["net_pnl"], r.get("net_unit")) == (net, unit) and says in r["text"]
