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


def _frozen(lab, n=40):
    from quantwright import freeze, normalrange
    days = [f"2028-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(0, 7 * n, 7)]
    normal = normalrange.normal_range([{"exit": d, "ret": 0.01 if i % 3 else -0.01, "account": None} for i, d in enumerate(days)], days[0], days[-1], 7)
    return freeze.freeze_rule(freeze.OWN, {}, 3, str(lab), freeze_id="fz-normal", code_hash="a" * 64, server={"server_freeze_id": "11", "normal_range": normal})


def _check(lab, tmp_path, results, *extra):
    import json
    rows = [f"2029-03-{5 + i:02d}T15:00:00,2029-03-{5 + i:02d}T16:00:00,long,1,100,101,{r}" for i, r in enumerate(results)]
    f = trades_file(tmp_path, TRADES.splitlines()[0] + "\n" + "\n".join(rows) + "\n")
    code, out, err = run(["forward-check", "run", "--trades", str(f), "--registered-at", REG, "--freeze-id", "fz-normal", "--lab", str(lab), *extra])
    assert code == 0, err
    return json.loads(out)


def test_a_frozen_rules_trades_since_are_compared_with_what_normal_looks_like(lab, tmp_path):
    _frozen(lab)
    assert _check(lab, tmp_path, [1, -1, 1])["text"].count("that takes 10 trades or 13 whole weeks (with --bars) since the freeze.") == 1
    ok = _check(lab, tmp_path, [1, -1] * 5)
    assert ok["normal_check"] == {"pace": None, "next": {"trades": 10, "losing_run": "inside", "drop": None}}
    assert "Since the freeze it looks normal: its last 10 trades stayed inside those limits." in ok["text"]
    odd = _check(lab, tmp_path, [-1] * 10)
    assert odd["normal_check"]["next"]["losing_run"] == "outside" and "So it is a reason to look, not a verdict." in odd["text"]
    assert "Described, not a verdict" in odd["text"]


def test_how_often_it_trades_is_compared_over_whole_weeks_the_bars_cover(lab, tmp_path):
    import datetime as dt
    _frozen(lab)
    day = dt.date(2029, 3, 1)
    bars = tmp_path / "bars.csv"
    bars.write_text("session_date,open,high,low,close,volume\n" + "".join(
        f"{d},1,1,1,1,1\n" for i in range(110) if (d := day + dt.timedelta(days=i)).weekday() < 5))
    r = _check(lab, tmp_path, [1, -1], "--bars", str(bars))
    assert r["normal_check"] == {"pace": {"weeks": 13, "trades": "fewer"}, "next": None}
    assert "trades in its last 13 weeks" in r["text"] and "unusual for this rule: fewer than " in r["text"]


def test_a_rule_that_has_not_changed_seldom_leaves_the_limits():
    """Two years of weekly looks at made-up rules that go on as in their backtest: about 1 in 10 leaves the limits once, and the text says so."""
    import datetime as dt

    import numpy as np

    from quantwright import normalrange
    rng, first = np.random.default_rng(11), dt.date(2020, 1, 6)

    def weeks_of(n, start):
        return [{"exit": (first + dt.timedelta(days=7 * (start + w) + int(rng.integers(0, 5)))).isoformat(), "ret": float(r), "account": float(r)}
                for w in range(n) for r in rng.normal(0.002, 0.012, int(rng.poisson(2)))]

    left = 0
    for rule in range(25):
        r = normalrange.normal_range(weeks_of(104, 1), first.isoformat(), (first + dt.timedelta(days=7 * 105 + 3)).isoformat(), rule)
        w0 = normalrange._week(first.isoformat()) + 110
        since = [dict(t, week=normalrange._week(t["exit"])) for t in weeks_of(104, 110)]
        looks = [normalrange.normal_check(r, [t for t in since if t["week"] < w0 + k], (w0, w0 + k - 1)) for k in range(1, 105)]
        left += any(c and ("outside" in (c["next"] or {}).values() or (c["pace"] or {}).get("trades") in ("fewer", "more")) for c in looks)
    assert left <= 6


def test_the_whole_weeks_start_after_the_freeze_and_end_with_a_friday():
    at = lambda s: forwardcheck._utc_ns(s)  # noqa: E731
    assert forwardcheck._whole_weeks(at("2029-03-01T00:00:00Z"), at("2029-03-08T00:00:00Z")) is None
    a, b = forwardcheck._whole_weeks(at("2029-03-01T00:00:00Z"), at("2029-03-09T00:00:00Z"))
    assert a == b
    assert forwardcheck._whole_weeks(at("2029-03-01T00:00:00Z"), at("2029-03-15T00:00:00Z")) == (a, a)
