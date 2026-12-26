# SPDX-License-Identifier: MIT
"""Rule vs you in the fills court, client half: weekly counts only, a missing week shows as missing.

These tests swap in a fake diff behind `fillscourt.ruleVsYou`; tests/kw run the real one."""
from __future__ import annotations

import argparse
import hashlib
import json

import pytest
from frozen_rule import lab_args
from kb_fixtures import FLEX, run

from quantwright import courtintake, fillscourt, kbcli
from quantwright.util import Refused

STATEMENT = FLEX / "flex_futures.xml"
SHA = hashlib.sha256(STATEMENT.read_bytes()).hexdigest()
# 6 weeks, W03 missing from the diff; planted counts per week, and trade-level detail that must never leave.
PLANTED = {"2029-W01": (1.5, 4, 0.5, 1, 0, 2, 0, 0), "2029-W02": (-0.5, 3, 0.1, 0, 2, 0, 1, 1),
           "2029-W04": (2.0, 5, 0.9, 3, 1, 1, 2, 2), "2029-W05": (0.0, 0, 0.0, 0, 0, 0, 0, 0),
           "2029-W06": (-1.25, 2, -0.3, 0, 0, 4, 0, 0)}


def fake_diff(frozen_rule, statement):
    assert statement["format"] == "ibkr_flex"
    return {"weeks": [{"iso_week": w, "net_sum": v[0], "k": v[1], "baseline_sum": v[2], "missed": v[3], "extra": v[4],
                       "early": v[5], "late_fills": v[6], "long_holds": v[7],
                       "trades": [{"openPrice": 6000.25, "symbol": "MESZ6"}], "prices": [6001.5], "detail": "kept local"}
                      for w, v in PLANTED.items()]}


class Server:
    def __init__(self):
        self.stored = []

    def court_week(self, body):
        self.stored.append(body)


@pytest.fixture
def rule(tmp_path):
    return lab_args(tmp_path)


def args(rule, *extra):
    return ["fills", "court", *rule, "--statement", str(STATEMENT),
            "--from-week", "2029-W01", "--to-week", "2029-W06", *extra]


def test_six_weeks_are_stored_as_counts_only_and_the_missing_week_shows_as_missing(rule, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)
    srv = Server()
    code, out, err = run(args(rule, "--send"), court_server=srv)
    assert code == 0, err
    assert [b["iso_week"] for b in srv.stored] == ["2029-W01", "2029-W02", "2029-W04", "2029-W05", "2029-W06"]
    for b in srv.stored:  # a schema check: exactly the eleven fields, no row, no price, no detail
        assert tuple(b) == courtintake.FIELDS and courtintake.check_body(b) is b
        assert b["statement_sha256"] == SHA and b["freeze_id"] == "f-1"
    w4 = srv.stored[2]
    assert (w4["net_sum"], w4["k"], w4["baseline_sum"], w4["missed"], w4["extra"], w4["early"], w4["late_fills"],
            w4["long_holds"]) == (2.0, 5, 0.9, 3, 1, 1, 2, 2)
    assert "2029-W03: no numbers (counted as missing)" in out        # shown, never skipped
    assert "2029-W03" not in json.dumps(srv.stored)                  # and never sent as a zero row
    assert "6000.25" not in json.dumps(srv.stored) and "MESZ6" not in json.dumps(srv.stored)
    assert "kept local" not in out


def test_a_gap_in_the_middle_is_missing_even_without_a_range(rule, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)
    res = fillscourt.weekly_bodies("f-1", {}, {"format": "ibkr_flex"}, b"x")
    assert res["missing"] == ["2029-W03"] and len(res["bodies"]) == 5


def test_a_week_over_a_year_boundary_is_counted_in_calendar_order(monkeypatch):
    def diff(r, s):
        return {"weeks": [dict(iso_week=w, net_sum=0, k=0, baseline_sum=0, missed=0, extra=0, early=0, late_fills=0,
                               long_holds=0)
                          for w in ("2028-W52", "2029-W02")]}
    res = fillscourt.weekly_bodies("f", {}, {}, b"x", diff=diff)
    assert res["missing"] == ["2029-W01"]


def test_nothing_is_sent_without_send_and_without_a_server(rule, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)
    srv = Server()
    code, out, _ = run(args(rule), court_server=srv)
    assert code == 0 and srv.stored == [] and "Not sent" in out
    code, out, _ = run(args(rule, "--send"), court_server=None)
    assert code == 2 and "Nothing was sent" in out


def test_a_rule_with_no_frozen_copy_or_no_bars_says_so(rule):
    code, _, err = run(args(["--freeze-id", "f-2", *rule[2:]], "--send"), court_server=Server())
    assert code == 2 and "freeze a rule first" in err
    code, _, err = run(args([*rule[:2], *rule[4:]], "--send"), court_server=Server())
    assert code == 2 and "--bars" in err


def test_too_many_weeks_at_once_stop_and_say_how_to_go_on(rule, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)

    class Busy(Server):
        def court_week(self, body):
            if len(self.stored) == 2:
                return {"ok": False, "error": "Too many requests in a minute. Wait a minute and send again. Nothing was kept."}
            return super().court_week(body)
    srv = Busy()
    code, out, _ = run(args(rule, "--send"), court_server=srv)
    assert code == 2 and [b["iso_week"] for b in srv.stored] == ["2029-W01", "2029-W02"]
    assert "2029-W04: Too many requests" in out and "--from-week 2029-W04" in out and "2029-W05: Sent" not in out


def test_a_tradingview_statement_is_refused(rule, tmp_path, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)
    tv = tmp_path / "tv.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n1,Entry Long,L,2029-01-02 10:00,1,1,0\n")
    srv = Server()
    code, _, err = run(["fills", "court", *rule, "--statement", str(tv), "--send"], court_server=srv)
    assert code == 2 and "TradingView" in err and srv.stored == []


def test_a_licence_row_that_keeps_numbers_home_stops_the_send(rule, monkeypatch):
    monkeypatch.setattr(fillscourt, "ruleVsYou", fake_diff)
    srv = Server()
    code, _, err = run(args(rule, "--send", "--licence-row", "no-such-row"), court_server=srv)
    assert code == 2 and srv.stored == []


def test_a_diff_week_missing_a_number_is_refused_whole(monkeypatch):
    def diff(r, s):
        return {"weeks": [{"iso_week": "2029-W01", "net_sum": 1.0}]}
    with pytest.raises(Refused):
        fillscourt.weekly_bodies("f", {}, {}, b"x", diff=diff)


def test_court_is_the_only_fills_command():
    sub = argparse.ArgumentParser().add_subparsers()
    kbcli.add_parsers(sub)
    [act] = [a for a in sub.choices["fills"]._actions if isinstance(a, argparse._SubParsersAction)]
    assert set(act.choices) == {"court"}
