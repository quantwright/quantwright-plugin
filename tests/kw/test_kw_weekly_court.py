# SPDX-License-Identifier: MIT
"""The rule-vs-you diff split by ISO week for the fills court.
Synthetic data only; the network is shut and nothing is sent."""
from __future__ import annotations

import datetime as dt
import io
import json
import socket
import sys
import urllib.request
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kx"))
from test_kx_rule_vs_you import freeze_it, make_bars, planted  # noqa: E402

from quantwright import cli, courtintake, fillscourt, rulevsyou  # noqa: E402

KEYS = {"iso_week", "net_sum", "k", "baseline_sum", "missed", "extra", "early", "late_fills", "long_holds"}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a request was made")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


@pytest.fixture
def case(tmp_path):
    bars = make_bars()
    S, trades, want, skipped = planted(bars)
    rec = freeze_it(tmp_path)
    return {"bars": bars, "S": S, "trades": trades, "rec": rec, "lab": tmp_path,
            "rule": {**rec, "bars": bars}, "stmt": {"statement": {"trades": trades}}}


def weeks(case):
    return fillscourt.ruleVsYou(case["rule"], case["stmt"])["weeks"]


def iso(day):
    y, w, _ = dt.date.fromisoformat(day[:10]).isocalendar()
    return f"{y:04d}-W{w:02d}"


def shifted(trades, idx, bars_back):
    """The same fills with one exit moved `bars_back` business days (negative: later)."""
    import numpy as np
    out = [dict(t) for t in trades]
    d = str(np.busday_offset(out[idx]["closeTime"][:10], -bars_back, roll="backward"))
    out[idx]["closeTime"] = d + out[idx]["closeTime"][10:]
    return out


def moved(case):
    """Planted exits 2 bars early (beyond the one-bar tolerance) on 3 trades and 2 bars late on one."""
    t = case["trades"]
    for i in (0, 2, 3):
        t = shifted(t, i, 1)
    return shifted(t, 1, -2)


def test_the_planted_case_split_by_week_adds_up_to_the_whole_period(case):
    trades = moved(case)
    whole = rulevsyou.compare(case["rec"], case["bars"], trades)
    ws = fillscourt.ruleVsYou(case["rule"], {"statement": {"trades": trades}})["weeks"]
    assert len(ws) > 6 and all(set(w) == KEYS for w in ws)
    assert sum(w["missed"] for w in ws) == whole["signals_not_taken"] == 4
    assert sum(w["extra"] for w in ws) == whole["trades_the_rule_didnt_make"] == 2
    assert sum(w["early"] for w in ws) == whole["exits"]["earlier"] == 3
    assert sum(w["late_fills"] for w in ws) == whole["exits"]["later"] == 1
    assert sum(w["k"] for w in ws) == len(trades) == 7
    assert [w["iso_week"] for w in ws] == sorted(w["iso_week"] for w in ws)


def test_a_fill_one_bar_off_is_on_time(case):
    ws = weeks(case)  # the planted early exits are 1 bar early: inside the tolerance
    assert sum(w["early"] for w in ws) == 0 and sum(w["late_fills"] for w in ws) == 0


def test_a_late_entry_beyond_one_bar_counts_late(case):
    import numpy as np
    t = [dict(x) for x in case["trades"]]
    t[0]["openTime"] = str(np.busday_offset(t[0]["openTime"][:10], 2)) + t[0]["openTime"][10:]
    ws = fillscourt.ruleVsYou({**case["rule"], "tolerance_days": 3}, {"statement": {"trades": t}})["weeks"]
    assert sum(w["late_fills"] for w in ws) == 1


def reference(case, trades=None):
    """The weekly sums written the long way: each trade's own R by its close's ISO week, the rule's R from its bars,
    a missed signal as minus the rule's R."""
    S, trades = case["S"], trades or case["trades"]
    net, base = {}, {}
    for s, t in zip([S[k] for k in (0, 2, 4, 7, 8)], trades[:5]):
        unit = s["entry"] * 0.01
        yours, rules = (t["closePrice"] - t["openPrice"]) / unit, (s["exit"] - s["entry"]) / unit
        w = iso(t["closeTime"])
        net[w] = net.get(w, 0.0) + yours
        base[w] = base.get(w, 0.0) + yours - rules
    for t in trades[5:]:
        r = (t["closePrice"] - t["openPrice"]) / (t["openPrice"] * 0.01)
        w = iso(t["closeTime"])
        net[w] = net.get(w, 0.0) + r
        base[w] = base.get(w, 0.0) + r
    for k in (1, 3, 5, 6):
        s = S[k]
        w = iso(s["signal"])
        base[w] = base.get(w, 0.0) - (s["exit"] - s["entry"]) / (s["entry"] * 0.01)
    return net, base


def test_net_and_baseline_sums_equal_the_reference_to_1e_9(case):
    net, base = reference(case)
    got = {w["iso_week"]: w for w in weeks(case)}
    for w in set(net) | set(base):
        assert abs(got[w]["net_sum"] - net.get(w, 0.0)) <= 1e-9
        assert abs(got[w]["baseline_sum"] - base.get(w, 0.0)) <= 1e-9
    assert abs(sum(w["baseline_sum"] for w in got.values()) - sum(base.values())) <= 1e-9


def test_a_missed_signal_gives_minus_the_rules_r(case):
    s = case["S"][1]
    w = {x["iso_week"]: x for x in weeks(case)}[iso(s["signal"])]
    assert w["missed"] == 1 and w["k"] == 0 and w["net_sum"] == 0.0
    assert abs(w["baseline_sum"] + (s["exit"] - s["entry"]) / (s["entry"] * 0.01)) <= 1e-9


def test_a_quiet_week_sends_a_zero_row(case):
    ws = {w["iso_week"]: w for w in weeks(case)}
    quiet = ws["2020-W12"]                      # bars, no signal, no fill
    assert (quiet["k"], quiet["net_sum"], quiet["baseline_sum"], quiet["missed"], quiet["extra"], quiet["early"],
            quiet["late_fills"]) == (0, 0.0, 0.0, 0, 0, 0, 0)
    res = fillscourt.weekly_bodies("fz", case["rule"], case["stmt"], b"x", "2020-W07", "2020-W15")
    assert "2020-W12" in {b["iso_week"] for b in res["bodies"]} and res["missing"] == []
    assert all(tuple(b) == courtintake.FIELDS for b in res["bodies"])


def holiday(case, week="2020-W10"):
    bars = case["bars"]
    keep = [i for i, d in enumerate(bars["session_date"]) if iso(str(d)) != week]
    return {**case["rec"], "bars": {k: v[keep] for k, v in bars.items()}}


def test_a_holiday_week_is_absent_and_not_missing(case):
    rule = holiday(case, "2020-W12")             # a quiet week with no bars at all
    res = fillscourt.ruleVsYou(rule, case["stmt"])
    assert "2020-W12" not in {w["iso_week"] for w in res["weeks"]} and "2020-W12" in res["no_bars"]
    out = fillscourt.weekly_bodies("fz", rule, case["stmt"], b"x", "2020-W07", "2020-W15")
    assert "2020-W12" not in out["missing"] and "2020-W12" not in {b["iso_week"] for b in out["bodies"]}


def test_missing_means_a_week_with_bars_that_got_no_row(case):
    # the statement's weeks start at W07; a range reaching back to W05 asks for weeks with bars and no row
    res = fillscourt.weekly_bodies("fz", case["rule"], case["stmt"], b"x", "2020-W02", "2020-W15")
    first = min(b["iso_week"] for b in res["bodies"])
    assert res["missing"] == [w for w in ("2020-W02", "2020-W03", "2020-W04", "2020-W05", "2020-W06") if w < first] != []
    assert "2020-W02: no numbers (counted as missing)" in fillscourt.summary(res)


def test_net_is_after_commission_and_swap(case):
    t = [dict(x) for x in case["trades"]]
    t[0].update(profit=100.0, commission=-4.0, swap=-1.0, taxes=0.0)   # money per price unit = 100 / the move
    s0 = case["S"][0]
    move = t[0]["closePrice"] - t[0]["openPrice"]
    unit = s0["entry"] * 0.01
    want = move / unit + (-5.0) / (abs(100.0 / move) * unit)
    ws = {w["iso_week"]: w for w in fillscourt.ruleVsYou(case["rule"], {"statement": {"trades": t}})["weeks"]}
    got = ws[iso(t[0]["closeTime"])]["net_sum"]
    net, _ = reference(case)
    assert abs(got - (net[iso(t[0]["closeTime"])] - move / unit + want)) <= 1e-9
    res = fillscourt.ruleVsYou(case["rule"], {"statement": {"trades": t}})
    assert res["costs"] == "in_statement"


def test_the_costs_absent_line(case):
    res = fillscourt.ruleVsYou(case["rule"], case["stmt"])
    assert res["costs"] == fillscourt.COSTS_NONE
    out = fillscourt.weekly_bodies("fz", case["rule"], case["stmt"], b"x", "2020-W07", "2020-W15")
    assert "costs not in your statement" in fillscourt.summary(out)
    assert all(tuple(b) == courtintake.FIELDS for b in out["bodies"])   # the intake body is the eleven fields, no more


def test_one_r_is_the_stop_distance_when_the_freeze_has_one(case):
    rule = {**case["rule"], "rule": {**case["rec"]["rule"], "params": {**case["rec"]["rule"]["params"], "stop": 5.0}}}
    s = case["S"][1]
    w = {x["iso_week"]: x for x in fillscourt.ruleVsYou(rule, case["stmt"])["weeks"]}[iso(s["signal"])]
    assert abs(w["baseline_sum"] + (s["exit"] - s["entry"]) / 5.0) <= 1e-9


def test_mode_2_keeps_aggregates_only(case, tmp_path):
    (tmp_path / "m2").mkdir()
    rec2 = freeze_it(tmp_path / "m2", 2)
    ws = fillscourt.ruleVsYou({**rec2, "bars": case["bars"]}, case["stmt"])["weeks"]
    assert ws and all(set(w) == KEYS for w in ws)
    blob = json.dumps(ws)
    assert not any(str(t["openPrice"]) in blob for t in case["trades"])
    assert not any(s["signal"] in blob for s in case["S"])  # no date inside the week either


def test_no_bars_or_no_freeze_says_so(case, tmp_path):
    with pytest.raises(fillscourt.Refused) as e:
        fillscourt.ruleVsYou({k: v for k, v in case["rule"].items() if k != "bars"}, case["stmt"])
    assert fillscourt.NO_BARS in str(e.value.args)
    with pytest.raises(fillscourt.Refused):
        fillscourt.ruleVsYou({"freeze_id": "nope", "lab": tmp_path / "empty", "bars": case["bars"]}, case["stmt"])


def test_the_fills_court_runs_end_to_end_on_fixtures_and_sends_nothing(case, tmp_path, monkeypatch):
    bars = case["bars"]
    pq.write_table(pa.table({"session_date": pa.array(bars["session_date"].astype("datetime64[D]")),
                             **{k: pa.array(bars[k]) for k in ("open", "high", "low", "close", "volume")}}),
                   tmp_path / "bars.parquet")
    (tmp_path / "rule.json").write_text(json.dumps({**case["rec"], "bars": str(tmp_path / "bars.parquet")}))
    (tmp_path / "stmt.csv").write_text("not a real statement")
    monkeypatch.setattr("quantwright.statement.read", lambda b, off=None, order=None: {"format": "synthetic",
                                                                          "statement": {"trades": case["trades"]}})

    class Server:
        stored: list = []

        def court_week(self, body):
            self.stored.append(body)
    srv = Server()
    out, err = io.StringIO(), io.StringIO()
    argv = ["fills", "court", "--freeze-id", case["rec"]["freeze_id"], "--rule", str(tmp_path / "rule.json"),
            "--statement", str(tmp_path / "stmt.csv"), "--from-week", "2020-W07", "--to-week", "2020-W15"]
    assert cli.main(argv, cli.Deps(out=out, err=err, court_server=srv)) == 0, err.getvalue()
    text = out.getvalue()
    assert "2020-W07: net " in text and "2020-W12: net 0, 0 trades" in text and "costs not in your statement" in text and "Not sent" in text
    assert srv.stored == []
