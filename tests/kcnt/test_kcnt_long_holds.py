# SPDX-License-Identifier: MIT
"""The 9th court intake field, `long_holds`, the kit half.

`long_holds` is the count of a week's closed trades held longer than the freeze's block b: more than 7 b calendar days
(court.py's rule). It is a count only; the server keeps b from the freeze. An older freeze reads as b = 1. Synthetic
data only."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

from quantwright import court, courtintake, fillscourt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kx"))
from frozen_rule import UNIT  # noqa: E402
from test_kx_rule_vs_you import freeze_it, make_bars, trade  # noqa: E402

SHA = "b" * 64


def _days(t):
    return (dt.date.fromisoformat(t["closeTime"][:10]) - dt.date.fromisoformat(t["openTime"][:10])).days


def _week(bars, close_i, open_is):
    d = [str(x) for x in bars["session_date"]]
    c = bars["close"]
    return [trade(d[o], d[close_i], float(c[o]), float(c[close_i])) for o in open_is], court.iso_week(d[close_i])


def _bodies(rec, bars, trades):
    return fillscourt.weekly_bodies("fz", {**rec, "bars": bars}, {"trades": trades}, b"stmt")


@pytest.fixture
def setup(tmp_path):
    bars = make_bars()
    rec = {**freeze_it(tmp_path), **UNIT}
    older = {k: v for k, v in rec.items() if k not in ("block_weeks", "block_basis")}   # a freeze from before block lengths
    return bars, older


def test_a_week_with_2_of_5_trades_held_past_7b_sends_long_holds_2(setup):
    bars, older = setup
    trades, week = _week(bars, 60, (59, 58, 57, 50, 45))   # 1, 2, 3 business days; 10 and 15 (14 and 21 days)
    assert [_days(t) > 7 for t in trades] == [False, False, False, True, True]
    res = _bodies(older, bars, trades)                      # an older freeze reads as b = 1
    body = next(b for b in res["bodies"] if b["iso_week"] == week)
    assert (body["k"], body["long_holds"]) == (5, 2)
    assert sum(b["long_holds"] for b in res["bodies"]) == 2 and res["block_weeks"] == 1
    assert res["long_holds"] == {week: 2}


def test_with_b_2_an_8_day_hold_does_not_count_and_a_15_day_hold_does(setup):
    bars, older = setup
    d = [str(x) for x in bars["session_date"]]
    close_i = 60
    close = dt.date.fromisoformat(d[close_i])
    opens = [d.index(str(close - dt.timedelta(days=n))) for n in (8, 15)]
    trades, week = _week(bars, close_i, opens)
    assert [_days(t) for t in trades] == [8, 15]
    two = _bodies({**older, "block_weeks": 2}, bars, trades)
    assert next(b for b in two["bodies"] if b["iso_week"] == week)["long_holds"] == 1 and two["block_weeks"] == 2
    one = _bodies(older, bars, trades)                       # b = 1: both are longer than 7 days
    assert next(b for b in one["bodies"] if b["iso_week"] == week)["long_holds"] == 2


class Server:
    def __init__(self):
        self.sent = []

    def court_week(self, body):
        self.sent.append(body)


def test_only_the_nine_week_fields_leave_the_machine(setup):
    bars, older = setup
    trades, week = _week(bars, 60, (59, 58, 57, 50, 45))
    res = _bodies(older, bars, trades)
    assert set(fillscourt.WEEK_KEYS) == set(courtintake.FIELDS) - {"freeze_id", "statement_sha256"}
    assert len(fillscourt.WEEK_KEYS) == 9 and "long_holds" in fillscourt.WEEK_KEYS
    srv = Server()
    body = dict(next(b for b in res["bodies"] if b["iso_week"] == week), statement_sha256=SHA)
    courtintake.send(body, ["broker_statement"], server=srv)
    assert len(srv.sent) == 1 and tuple(srv.sent[0]) == courtintake.FIELDS and srv.sent[0]["long_holds"] == 2
    blob = repr(srv.sent)
    assert not any(t["openTime"][:10] in blob or str(t["openPrice"]) in blob for t in trades)   # no date, no price
    with pytest.raises(courtintake.Refused):                 # a body with the field missing is refused, not sent
        courtintake.check_body({k: v for k, v in body.items() if k != "long_holds"})
    with pytest.raises(courtintake.Refused):
        courtintake.check_body({**body, "long_holds": -1})
