# SPDX-License-Identifier: MIT
"""SKILLS7 (7-7): data-audit, session-align and the prop-rules-sim twin. Fixtures only; nothing leaves the machine."""
from __future__ import annotations

import hashlib
import io
import json
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from helpers7 import NS, bars, rth_utc_ns, wall_as_utc_ns, write  # noqa: E402
from quantwright import cli, dataaudit, proprules, sessionalign  # noqa: E402
from quantwright.util import Refused  # noqa: E402

CASES = json.loads((HERE / "prop_rules_sim_20.json").read_text(encoding="utf-8"))["cases"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a request was made")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def qwk(argv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------- prop-rules-sim: the twin matches the server on 20 cases ----------

def test_there_are_20_server_cases_and_they_cover_every_ending():
    assert len(CASES) == 20 and len({c["id"] for c in CASES}) == 20
    ends = {c["expected"]["passReason"] for c in CASES}
    assert {"target-hit", "static-dd", "trailing-dd", "intraday-dd", "daily-loss", "min-days", "consistency",
            "time-expiry", "news"} <= ends


def test_fixture_covers_every_rule_kind_the_twin_has():
    """Kinds come from proprules itself: drawdown types, endings, and the optional profile fields in replay's docstring."""
    import re
    assert {c["profile"].get("drawdownType") for c in CASES} >= set(proprules.DD_TYPES)
    # session-flat and position-size are only ever set from outside through breachOn; the 20 cases never used them
    reachable = set(proprules.BREACH_TYPES) - {"session-flat", "position-size"}
    assert {c["expected"]["passReason"] for c in CASES} >= reachable
    named = re.search(r"field names: (.*?)\)\.", proprules.replay.__doc__, re.S).group(1)
    optional = set(re.findall(r"[A-Za-z]+", named)) - set(proprules.NEEDS) - {"drawdownType"}
    assert optional, "the docstring no longer lists the profile fields"
    used = {k for c in CASES for k in c["profile"]}
    assert optional <= used
    assert {c["profile"].get("dailyLossBreach", {}).get("action") for c in CASES} >= {"pause-day"}
    assert {c["profile"].get("consistencyAppliesTo") for c in CASES} >= {"funded", None}
    assert {(c["profile"].get("dailyLossFrom") or {}).get("amountOf") for c in CASES} >= {"base", None}
    assert any(c["profile"].get("hasDailyLossLimit") is False for c in CASES)
    assert any(c["opened"] for c in CASES) and any(c["breachOn"] for c in CASES)
    assert any(c["collectCurve"] for c in CASES) and any(c["collectRoom"] for c in CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_twin_matches_the_server_answer(case):
    got = proprules.replay(case["profile"], case["days"], case["opened"], case["breachOn"],
                           case["collectCurve"], case["collectRoom"])
    assert json.loads(json.dumps(got)) == case["expected"]


def test_cli_prop_rules_sim_reads_a_file_and_says_it_is_a_path(tmp_path):
    c = CASES[0]
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"profile": c["profile"], "days": c["days"]}))
    code, out, _ = qwk(["prop-rules-sim", str(f)])
    assert code == 0 and "not a forecast" in out and "target-hit" in out
    code, out, _ = qwk(["prop-rules-sim", str(f), "--json"])
    assert json.loads(out)["result"]["passed"] is True


@pytest.mark.parametrize("doc", [{"days": []}, {"profile": {"accountSize": 1}, "days": []},
                                 {"profile": CASES[0]["profile"], "days": [["x"]]},
                                 {"profile": CASES[0]["profile"], "days": [[1]], "breachOn": ["nonsense"]}])
def test_prop_rules_sim_refuses_what_it_cannot_read(tmp_path, doc):
    f = tmp_path / "p.json"
    f.write_text(json.dumps(doc))
    code, out, err = qwk(["prop-rules-sim", str(f)])
    assert code == 2 and out == "" and "Nothing was computed" in err


# ---------- data-audit ----------

def _intraday(tmp_path: Path):
    ts = rth_utc_ns("2024-01-08", "2024-01-12", 5)           # five RTH days of 5-minute bars
    b = bars(ts)
    return ts, b


def test_data_audit_finds_each_planted_fact_and_changes_nothing(tmp_path):
    ts, b = _intraday(tmp_path)
    keep = np.ones(len(ts), bool)
    keep[40:46] = False                                       # six bars missing inside a day
    ts2 = np.concatenate([ts[keep], ts[10:12]])               # two duplicated timestamps appended: they go backwards too
    b2 = {k: (np.concatenate([v[keep], v[10:12]])) for k, v in b.items()}
    b2["ts"] = ts2
    b2["close"][100] = -1.0                                   # a negative price
    b2["low"][101] = 0.0                                      # a zero price
    b2["close"][200:] = b2["close"][200:] * 0.5               # a halving between adjacent closes
    f = write(tmp_path / "bars.parquet", b2)
    before = sha(f)
    r = dataaudit.audit(f, "XNYS")
    assert r["duplicate_timestamps"]["count"] == 2
    assert r["time_goes_backwards"]["count"] >= 1
    assert r["gaps"]["within_a_day"]["count"] == 1 and r["gaps"]["within_a_day"]["missing_bars"] == 6
    assert r["prices"]["zero_or_negative"]["count"] == 2
    assert r["jumps"]["count"] >= 1 and r["jumps"]["first"][0]["near_split_ratio"] == "1 for 2"
    assert r["session_coverage"]["bars_outside_session"] == 0
    assert set(r["findings"]) >= {"duplicate_timestamps", "time_goes_backwards", "gaps", "zero_or_negative", "jumps"}
    assert sha(f) == before and sorted(p.name for p in tmp_path.iterdir()) == ["bars.parquet"]


def test_data_audit_finds_nothing_in_a_plain_file_and_says_what_it_did_not_check(tmp_path):
    ts, b = _intraday(tmp_path)
    f = write(tmp_path / "ok.csv", b)
    code, out, _ = qwk(["data-audit", str(f)])
    assert code == 0 and "in what was checked" in out and "Session coverage not checked" in out
    assert "clean" not in out.lower()


def test_data_audit_session_coverage_counts_bars_outside(tmp_path):
    ts, b = _intraday(tmp_path)
    b["ts"] = ts + 5 * 3600 * NS                              # stamped five hours late
    f = write(tmp_path / "late.parquet", b)
    code, out, _ = qwk(["data-audit", str(f), "--venue", "XNYS", "--json"])
    assert code == 1
    sc = json.loads(out)["session_coverage"]
    assert sc["bars_outside_session"] > 0 and sc["share_outside"] > 0.5


def test_data_audit_daily_file_and_not_checked_cases(tmp_path):
    f = tmp_path / "d.csv"
    f.write_text("session_date,open,high,low,close,volume\n2024-01-02,10,11,9,10,5\n2024-01-03,10,11,9,5,5\n"
                 "2024-01-04,10,11,9,5.1,5\n2024-01-12,5,6,4,5,5\n")
    r = dataaudit.audit(f)
    assert r["kind"] == "daily" and r["jumps"]["first"][0]["near_split_ratio"] == "1 for 2"
    assert r["gaps"]["longer_than_4_days"]["count"] == 1
    g = tmp_path / "x.csv"
    g.write_text("a,b\n1,2\n")
    code, _, err = qwk(["data-audit", str(g)])
    assert code == 2 and "Not checked" in err
    with pytest.raises(Refused):
        dataaudit.audit(f, venue="NASDAQ")


# ---------- session-align ----------

def test_session_align_finds_one_constant_offset_and_writes_nothing_unasked(tmp_path):
    true = rth_utc_ns("2024-01-08", "2024-02-02")             # winter only
    b = bars(wall_as_utc_ns(true))                            # ET wall time written as UTC: five hours early
    f = write(tmp_path / "w.parquet", b)
    before = sha(f)
    r = sessionalign.align_file(f, "XNYS")
    assert r["status"] == "constant" and r["constant_correction_hours"] == 5 and r["written"] is None
    assert r["share_in_session_as_is"] < 0.3
    code, out, _ = qwk(["session-align", str(f), "--venue", "XNYS"])
    assert code == 1 and "+5 h" in out and "nothing" in out
    assert sha(f) == before and [p.name for p in tmp_path.iterdir()] == ["w.parquet"]


def test_session_align_sees_a_daylight_saving_mismatch(tmp_path):
    true = rth_utc_ns("2024-02-26", "2024-03-29")             # the US switch is on 10 March
    f = write(tmp_path / "fixed.parquet", bars(wall_as_utc_ns(true, fixed_hours=5)))   # a fixed UTC-5 conversion
    r = sessionalign.align_file(f, "XNYS")
    assert r["status"] == "switches" and r["weeks_changing"] == 1
    ch = r["changes"][0]
    assert (ch["from_hours"], ch["to_hours"]) == (0, -1) and ch["to_week"] == "2024-03-11"


def test_session_align_a_clock_that_fits_and_one_that_cannot_be_fitted(tmp_path):
    true = rth_utc_ns("2024-01-08", "2024-01-26")
    r = sessionalign.align_file(write(tmp_path / "ok.parquet", bars(true)), "XNYS")
    assert r["status"] == "constant" and r["constant_correction_hours"] == 0
    half = write(tmp_path / "half.parquet", bars(true + 1800 * NS))     # a half-hour zone: no whole-hour fit
    rep = sessionalign.align_file(half, "XNYS")
    assert rep["status"] in ("no_good_fit", "mixed") or rep["weeks_with_no_good_fit"] > 0


def test_session_align_writes_a_corrected_copy_only_on_the_flag_and_never_over_the_input(tmp_path):
    true = rth_utc_ns("2024-01-08", "2024-02-02")
    f = write(tmp_path / "w.parquet", bars(wall_as_utc_ns(true)))
    before = sha(f)
    out = tmp_path / "w_aligned.parquet"
    code, text, _ = qwk(["session-align", str(f), "--venue", "XNYS", "--write-aligned", str(out)])
    assert out.is_file() and sha(f) == before
    fixed = sessionalign.align_file(out, "XNYS")
    assert fixed["status"] == "constant" and fixed["constant_correction_hours"] == 0
    # refused: the input itself, a name that exists
    for target in (f, out):
        code, _, err = qwk(["session-align", str(f), "--venue", "XNYS", "--write-aligned", str(target)])
        assert code == 2 and "No aligned copy written" in err
    assert sha(f) == before


def test_session_align_refuses_daily_files_and_unknown_venues(tmp_path):
    d = tmp_path / "d.csv"
    d.write_text("session_date,open,high,low,close,volume\n2024-01-02,1,2,1,1,1\n")
    code, _, err = qwk(["session-align", str(d), "--venue", "XNYS"])
    assert code == 2 and "Daily bars" in err
    with pytest.raises(Refused):
        sessionalign.detect(np.array([1, 2], dtype=np.int64), "NASDAQ")


def test_prop_rules_sim_says_worst_completed_day(tmp_path):
    f = tmp_path / "path.json"
    f.write_text(json.dumps({"profile": {"accountSize": 100000, "profitTargetPct": 0.1, "maxDailyLossPct": 0.05,
                                         "maxTrailingLossPct": 0.1, "minTradingDays": 4, "drawdownType": "static"},
                             "days": [[1000, -2000], [-1000, 3000], [-4000, -2000, 2000], [-3000, 1000]]}))
    out = io.StringIO()
    assert cli.main(["prop-rules-sim", str(f)], cli.Deps(out=out, err=io.StringIO())) == 0
    assert "worst completed day " in out.getvalue() and "; worst day " not in out.getvalue()
