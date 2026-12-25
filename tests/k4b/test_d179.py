# SPDX-License-Identifier: MIT
"""The news window, the rule-change notice, the IBKR Flex recipe and no
broker converter, and the commitment client. Synthetic data only; the
calendar rows are invented for the test (their URLs point nowhere and nothing is fetched)."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import numpy as np
import pytest

from quantwright import card, cli, commitment, newswindow, records, rulenotice
from quantwright.data import catalog, convert
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "vectors" / "statement" / "fixtures" / "check-parsers"


def run(argv, home=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, home=home)), out.getvalue(), err.getvalue()


def _calendar(tmp: Path, at: str = "2026-10-01T09:40:00-04:00") -> Path:
    p = tmp / "calendar.csv"
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["at", "agency", "event", "source_url", "date_read"])
        w.writerow([at, "BLS", "Test release (invented)", "https://example.invalid/bls", "2026-11-26"])
    return p


# ---- news window ----

def test_news_window_counts_trades_near_a_release(tmp_path):
    # Tradovate times are as the file writes them; the user says the clock is US Eastern.
    f = FIX / "tradovate" / "tilt_performance.csv"
    code, out, _ = run(["news-window", str(f), "--calendar", str(_calendar(tmp_path)), "--statement-zone",
                        "America/New_York", "--minutes-before", "10", "--minutes-after", "5"])
    res = json.loads(out)
    assert code == 0 and res["checked"] and res["trades_near_a_release"] == 1
    assert {h["when"] for h in res["hits"]} == {"opened", "closed"} and newswindow.COPY in res["text"]


def test_unknown_clock_is_not_checked(tmp_path):
    f = FIX / "tradovate" / "tilt_performance.csv"
    code, out, _ = run(["news-window", str(f), "--calendar", str(_calendar(tmp_path)), "--minutes-before", "10",
                        "--minutes-after", "5"])
    assert code == 2 and json.loads(out)["text"] == newswindow.NOT_CHECKED
    code, out, _ = run(["news-window", str(f), "--calendar", str(_calendar(tmp_path)), "--utc-offset", "-240",
                        "--minutes-before", "10", "--minutes-after", "5"])  # an offset only moves NinjaTrader times
    assert code == 2


def test_at_1b_195_a_tradingview_shaped_file_is_refused(tmp_path):
    """A TradingView-shaped file is refused, the check never runs, and no trade is quoted."""
    tv = tmp_path / "tv.csv"
    tv.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n"
                  "1,Entry long,L,2026-10-01 09:35,100,1,0\n1,Exit long,L,2026-10-01 09:45,101,1,10\n")
    code, out, err = run(["news-window", str(tv), "--calendar", str(_calendar(tmp_path)), "--statement-zone",
                          "America/New_York", "--minutes-before", "10", "--minutes-after", "5"])
    assert code == 2 and "never runs on TradingView data" in out + err and "Nothing was checked" in out + err
    assert "trades_near_a_release" not in out and "Entry long" not in out + err


def test_a_planted_check_that_assumes_utc_is_caught(tmp_path, monkeypatch):
    """Must-fail: reading Eastern times as UTC moves every trade 4 hours and the release hit disappears."""
    f = FIX / "tradovate" / "tilt_performance.csv"
    monkeypatch.setattr(newswindow, "_utc", lambda s, z, o: newswindow.dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
                        .replace(tzinfo=newswindow.dt.timezone.utc))
    _, out, _ = run(["news-window", str(f), "--calendar", str(_calendar(tmp_path)), "--statement-zone",
                     "America/New_York", "--minutes-before", "10", "--minutes-after", "5"])
    assert json.loads(out)["trades_near_a_release"] != 1


def test_calendar_rows_need_agency_source_and_offset(tmp_path):
    bad = tmp_path / "c.csv"
    bad.write_text("at,agency,event,source_url,date_read\n2026-10-01T09:40:00-04:00,ForexSite,x,https://x,2026-11-26\n")
    with pytest.raises(Refused, match="BLS, BEA or FOMC"):
        newswindow.read_calendar(bad)
    bad.write_text("at,agency,event,source_url,date_read\n2026-10-01T09:40:00,BLS,x,https://x,2026-11-26\n")
    with pytest.raises(Refused, match="UTC offset"):
        newswindow.read_calendar(bad)


def test_firm_rows_set_the_window_with_their_source(tmp_path):
    rules = tmp_path / "firms.csv"
    rules.write_text("firm,account,phase,minutes_before,minutes_after,source_url,date_read\n"
                     "SimFirm,50k,evaluation,2,2,https://example.invalid/rules,2026-11-26\n")
    w = newswindow.firm_window(rules, "SimFirm", "50k", "evaluation")
    assert w["before"] == 2 and "read 2026-11-26" in w["source"]


# ---- rule-change notice ----

def _version(h, base, rv, effective, old, new):
    return rulenotice.append(h, dict(base, version=rv, effective=effective, rules_hash=rulenotice.rule_hash(new),
                                     changed=rulenotice.changed_fields(old, new) if old is not None else []))


def test_rule_change_notice_names_what_changed_by_rule_version(tmp_path):
    h = tmp_path / "history.jsonl"
    v1 = {"daily_loss": 1000, "max_drawdown": 2500, "news": "allowed"}
    v2 = dict(v1, news="no trades 2 minutes around tier-1 releases")
    base = {"firm": "SimFirm", "account": "50k", "phase": "evaluation", "source_url": "https://example.invalid/r"}
    _version(h, base, "sim-50k@2026-01-01", "2026-01-01", None, v1)
    _version(h, base, "sim-50k@2026-11-01", "2026-11-01", v1, v2)
    code, out, _ = run(["rules", "notice", "--history", str(h), "--rule-version", "sim-50k@2026-01-01"])
    res = json.loads(out)
    assert code == 0 and res["status"] == "changed" and res["changed"] == ["news"]
    assert res["text"] == "news changed by 2026-11-01; see the firm's rules page (https://example.invalid/r)."
    assert "should" not in res["text"].lower()
    same = rulenotice.notice(rulenotice.read(h), "sim-50k@2026-11-01")
    assert same["status"] == "same" and "no change since 2026-11-01" in same["text"]
    assert rulenotice.notice(rulenotice.read(h), "sim-50k@2025-01-01")["status"] == "unknown"


def test_a_re_read_with_no_rule_change_is_no_change(tmp_path):
    h = tmp_path / "history.jsonl"
    v1 = {"daily_loss": 1000}
    base = {"firm": "F", "account": "a", "phase": "evaluation", "source_url": "https://example.invalid/r"}
    _version(h, base, "f-a@2026-01-01", "2026-01-01", None, v1)
    _version(h, base, "f-a@2026-02-01", "2026-02-01", v1, v1)
    assert rulenotice.notice(rulenotice.read(h), "f-a@2026-01-01")["status"] == "same"


def test_no_rule_value_goes_in_the_history(tmp_path):
    """A line carries the rules' hash and the changed fields' names, never a value."""
    h = tmp_path / "history.jsonl"
    v1 = {"daily_loss": 1234.5, "news": "a secret clause"}
    base = {"firm": "F", "account": "a", "phase": "evaluation", "source_url": "https://example.invalid/r"}
    _version(h, base, "f-a@2026-01-01", "2026-01-01", None, v1)
    text = h.read_text()
    assert "1234.5" not in text and "secret" not in text and rulenotice.rule_hash(v1) in text
    with pytest.raises(Refused, match="exactly"):
        rulenotice.append(h, dict(base, version="f-a@2026-02-01", effective="2026-02-01", rules=v1, changed=[]))


def test_an_edited_history_is_refused(tmp_path):
    """Must-fail on the history: rewriting a past version breaks the chain."""
    h = tmp_path / "history.jsonl"
    base = {"firm": "F", "account": "a", "phase": "p", "source_url": "https://example.invalid/r"}
    _version(h, base, "f@1", "2026-01-01", None, {"x": 1})
    _version(h, base, "f@2", "2026-02-01", {"x": 1}, {"x": 2})
    lines = h.read_text().splitlines()
    first = json.loads(lines[0])
    first["changed"] = ["x"]
    h.write_text(json.dumps(first, sort_keys=True) + "\n" + lines[1] + "\n")
    with pytest.raises(Refused, match="append-only"):
        rulenotice.read(h)


# ---- IBKR Flex recipe and no broker converter ----

def test_ibkr_flex_recipe_writes_a_contract_trade_list(tmp_path):
    out = tmp_path / "trades.csv"
    code, _, _ = run(["statement", str(FIX / "ibkr" / "flex_futures.xml"), "--json", "--trades-out", str(out)])
    assert code == 0
    tr = card.read_trades(out)
    assert len(tr["entry_ts"]) == 2 and list(tr["side"]) == [1.0, -1.0]
    code, outp, _ = run(["statement", str(FIX / "tradovate" / "tilt_performance.csv"), "--json", "--trades-out",
                         str(tmp_path / "x.csv")])
    assert code == 2 and "IBKR Flex recipe only" in json.loads(outp)["error"]


@pytest.mark.parametrize("src", ["from ib_async import IB\n", "import alpaca\n", "url = 'https://api.tradovate.com/v1'\n"])
def test_a_converter_that_talks_to_a_broker_is_refused(src):
    with pytest.raises(Refused, match="broker"):
        convert.check_converter(src)


# ---- commitment client ----

def _run(tmp_path):
    a = {"ts": np.arange(1_700_000_000, 1_700_000_000 + 600 * 60, 60, dtype=np.int64) * 10**9,
         "open": np.full(600, 100.0), "high": np.full(600, 100.5), "low": np.full(600, 99.5),
         "close": np.full(600, 100.25), "volume": np.ones(600)}
    m = {"ds_id": "ds_sim", "symbol": "SIM-1", "version": 1, "source": "synthetic", "licence_row": "sim"}
    t = tmp_path / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 25)))
    code = tmp_path / "rule.py"
    code.write_text("x = 1\n")
    rid = records.record("v1", "s", trades=t, capital=1e4, mode=3, lab=tmp_path)
    return a, m, code, card.from_record(rid, lab=tmp_path)


def test_commitment_changes_with_each_input_and_never_carries_the_salt(tmp_path):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path, params={"n": 1})
    pay = commitment.payload(rec)
    assert set(pay) == {"run_commitment", "data_commitment", "code_hash"} and all(len(v) == 64 for v in pay.values())
    salt = commitment.salt("s", tmp_path).hex()
    assert salt not in json.dumps(pay) and rec["manifest"]["data_root"] not in json.dumps(pay)
    assert commitment.check(rec, "s", cd, [(a, m)], [code], lab=tmp_path, params={"n": 1}) == []
    assert any("params" in d for d in commitment.check(rec, "s", cd, [(a, m)], [code], lab=tmp_path, params={"n": 2}))
    b = dict(a, close=a["close"].copy())
    b["close"][5] += 0.25  # one tick in one month
    diffs = commitment.check(rec, "s", cd, [(b, m)], [code], lab=tmp_path, params={"n": 1})
    assert any("leaf month" in d and "2023-11" in d for d in diffs)
    code.write_text("x = 2\n")
    assert any("code" in d for d in commitment.check(rec, "s", cd, [(a, m)], [code], lab=tmp_path, params={"n": 1}))


def test_reencoding_the_data_keeps_the_commitment(tmp_path):
    a, m, code, cd = _run(tmp_path)
    r1 = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    again = {k: (np.array(v.tolist(), dtype=v.dtype)) for k, v in a.items()}  # same values, new arrays (as a CSV read)
    assert commitment.make("s", cd, [(again, m)], [code], lab=tmp_path)["run_commitment"] == r1["run_commitment"]


def test_no_commitment_over_tradingview_and_offline_sends_nothing(tmp_path):
    a, m, code, cd = _run(tmp_path)
    with pytest.raises(Refused, match="TradingView"):
        commitment.make("s", cd, [(a, dict(m, licence_row="tradingview_chart_export"))], [code], lab=tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    assert commitment.send(rec, None) == commitment.UNREACHABLE

    class Server:
        sent = []

        def register(self, p):
            self.sent.append(p)
    s = Server()
    commitment.send(rec, s)
    assert s.sent == [commitment.payload(rec)]


def test_lost_salt_refuses(tmp_path):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    (tmp_path / ".quant" / "salts" / "s.salt").unlink()
    with pytest.raises(Refused, match="salt"):
        commitment.check(rec, "s", cd, [(a, m)], [code], lab=tmp_path)


# ---- the commitment client talks to the server's seeds route (HTTP stubbed; no network) ----

class _Resp:
    def __init__(self, body: dict):
        self._b = json.dumps(body).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _stub(body, seen):
    def opener(req, timeout=None):
        seen.append(req)
        return _Resp(body)
    return opener


def test_seed_request_goes_to_the_seeds_route_keyed_by_env_name_only():
    seen = []
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok-123"}, opener=_stub({"status": "issued", "seed_id": "seed_a"}, seen))
    assert srv.issue_seed("st_1")["seed_id"] == "seed_a"
    req = seen[0]
    assert req.full_url == "https://quantwright.com/api/studies/st_1/seeds" and req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer tok-123"
    assert "tok-123" not in req.full_url and b"tok-123" not in (req.data or b"")  # never in the URL or the body


def test_no_key_means_nothing_is_sent():
    seen = []
    srv = commitment.HttpServer(env={}, opener=_stub({}, seen))
    with pytest.raises(Refused, match="Nothing was sent"):
        srv.issue_seed("st_1")
    assert seen == []


def test_there_is_no_register_route_and_the_client_says_so(tmp_path):
    a, m, code, cd = _run(tmp_path)
    rec = commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)
    with pytest.raises(Refused, match="run_held_out_test"):
        commitment.send(rec, commitment.HttpServer(env={commitment.TOKEN_ENV: "t"}, opener=_stub({}, [])))


def test_cli_seed_prints_the_answer_and_never_the_key(tmp_path):
    import io

    from quantwright import cli
    seen, out, err = [], io.StringIO(), io.StringIO()
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok-secret"},
                                opener=_stub({"status": "issued", "seed_id": "seed_b", "seed": "ab" * 32}, seen))
    code = cli.main(["commitment", "seed", "st_9"], cli.Deps(out=out, err=err, home=tmp_path, commitment_server=srv))
    assert code == 0 and "seed_b" in out.getvalue()
    assert "tok-secret" not in out.getvalue() + err.getvalue()


def test_a_planted_client_that_puts_the_key_in_the_url_is_caught(monkeypatch):
    seen = []
    real = commitment.urllib.request.Request

    def leaky(url, *a, **k):
        return real(url + "?key=tok-123", *a, **k)
    monkeypatch.setattr(commitment.urllib.request, "Request", leaky)
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok-123"}, opener=_stub({"status": "issued"}, seen))
    srv.issue_seed("st_1")
    with pytest.raises(AssertionError):
        assert "tok-123" not in seen[0].full_url


# ---- the shipped calendar rows come from primary sources, each cited and dated ----

def test_the_shipped_calendar_rows_all_cite_a_primary_source_and_the_date_read():
    rows = newswindow.read_calendar(newswindow.BUNDLED)
    assert {r["agency"] for r in rows} == {"BLS", "BEA", "FOMC"}
    assert all(r["date_read"] == "2026-11-27" for r in rows)
    hosts = {r["source_url"].split("/")[2] for r in rows}
    assert hosts == {"www.bls.gov", "apps.bea.gov", "www.federalreserve.gov"}
    years = {r["at"].year for r in rows}
    assert years == {2026, 2027}
    fomc = [r for r in rows if r["agency"] == "FOMC"]
    assert len(fomc) == 16
    assert [r["at"] for r in rows] == sorted(r["at"] for r in rows)


def test_a_calendar_row_without_its_source_is_refused(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("at,agency,event,source_url,date_read\n2026-12-04T08:30:00-05:00,BLS,Employment Situation,,2026-11-27\n")
    with pytest.raises(Refused, match="source_url"):
        newswindow.read_calendar(p)


def test_kit_rc2_the_seed_request_goes_to_the_set_server():
    """commitment's server client honours QW_SERVER_URL (stub opener; nothing leaves)."""
    seen = []
    srv = commitment.HttpServer(env={commitment.TOKEN_ENV: "tok-123", "QW_SERVER_URL": "http://127.0.0.1:9"},
                                opener=_stub({"status": "issued", "seed_id": "seed_a"}, seen))
    srv.issue_seed("st_1")
    assert seen[0].full_url == "http://127.0.0.1:9/api/studies/st_1/seeds"
