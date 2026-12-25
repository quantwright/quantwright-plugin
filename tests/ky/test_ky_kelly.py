# SPDX-License-Identifier: MIT
"""Kelly on the shrunk claim only (Kelly half). The reference is written separately from the kit."""
from __future__ import annotations

import io
import json
import math
import re
import socket
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "k4"))
import k4_fixtures as fx  # noqa: E402

from quantwright import cli, court, kellycli  # noqa: E402

BANNED = re.compile(r"pass probability|probability|\bbest\b|optimal|recommend|\bedge\b|profitable|guaranteed|"
                    r"verified safe|secure|certified|tamper-proof|size down|trade smaller|use this|safe size|"
                    r"optimal size|\bshould\b|contracts|lots|\bsize\b", re.I)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    monkeypatch.setenv("QWK_HOME", str(home / ".qwk"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(work)

    def no_net(*a, **k):
        raise AssertionError("a network connection was attempted")
    monkeypatch.setattr(socket.socket, "connect", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    return tmp_path


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def trades(tmp_path, n=80, drift=0.0, risk=2.0):
    rows = fx.sim_trades(n)
    r = []
    for i, row in enumerate(rows):
        sgn = 1 if row["side"] == "long" else -1
        row["exit_price"] = round(row["entry_price"] + sgn * (drift + (0.7 if i % 3 else -0.5) * risk / 10 * (1 + (i % 5) / 4)), 4)
        row["risk"] = risk * 10
        r.append(sgn * (row["exit_price"] - row["entry_price"]) * row["qty"] / row["risk"])
    return fx.trades_csv(tmp_path / "t.csv", rows), r


def ref_c(r, tries):
    """Plain loops, written apart from the kit: mean, population variance, the expected maximum of N normals."""
    n = len(r)
    m = sum(r) / n
    s2 = sum((x - m) ** 2 for x in r) / n
    g = 0.5772156649
    from statistics import NormalDist
    nd = NormalDist()
    en = 0.0 if tries <= 1 else (1 - g) * nd.inv_cdf(1 - 1 / tries) + g * nd.inv_cdf(1 - 1 / (tries * math.e))
    return m, s2, m - math.sqrt(s2 / n) * en


def test_c_equals_the_reference_to_1e9_and_matches_court_claim(tmp_path, sandbox):
    path, r = trades(tmp_path, drift=0.35)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.25,0.5", "--tries-declared", "20"])
    assert code == 0, err
    res = json.loads(out)
    m, s2, c = ref_c(r, 20)
    assert abs(res["claim_c"] - c) <= 1e-9 and abs(res["per_trade_variance_s2"] - s2) <= 1e-9
    assert abs(res["claim_c"] - court.claim(m, s2, len(r), 20)) <= 1e-9
    assert c > 0 and c < m                                   # shrunk: below the raw mean


def test_figure_is_typed_multiple_times_c_over_s2_never_on_raw_mean(tmp_path, sandbox):
    path, r = trades(tmp_path, drift=0.35)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.5,0.25", "--tries-declared", "20"])
    m, s2, c = ref_c(r, 20)
    rows = json.loads(out)["rows"]
    assert [x["multiple"] for x in rows] == [0.5, 0.25]      # as typed, unsorted
    for x in rows:
        assert math.isclose(x["fraction_of_equity_per_1R"], x["multiple"] * c / s2, rel_tol=1e-9)
        assert abs(x["fraction_of_equity_per_1R"] - x["multiple"] * m / s2) > 1e-6   # not the raw mean


def test_both_warnings_every_time_and_only_typed_multiples_no_banned_words(tmp_path, sandbox):
    path, _ = trades(tmp_path, drift=0.35)
    for args in (["--kelly", "1", "--tries-declared", "20"], ["--kelly", "0.1,0.3,0.2", "--tries-declared", "3"],
                 ["--kelly", "0.5", "--tries-declared", "100000"]):
        code, out, err = run(["kelly", "--trades", str(path)] + args)
        assert code == 0, err
        res = json.loads(out)
        w = " ".join(res["warnings"])
        assert "overbets" in w and "trailing drawdown" in w
        typed = [float(x) for x in args[1].split(",")]
        assert [x["multiple"] for x in res["rows"]] == typed
        assert not BANNED.search(out) and not any(k in out for k in ("default", "marked", "$"))


def test_no_multiple_typed_is_refused_not_defaulted(tmp_path, sandbox):
    path, _ = trades(tmp_path)
    code, out, err = run(["kelly", "--trades", str(path), "--tries-declared", "5"])
    assert code != 0 and out == ""


def test_claim_not_above_zero_prints_kelly_is_0_and_why_with_warnings(tmp_path, sandbox):
    path, r = trades(tmp_path, drift=-0.4)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.25,0.5", "--tries-declared", "50000"])
    assert code == 0, err
    res = json.loads(out)
    assert ref_c(r, 50000)[2] <= 0 and res["claim_c"] <= 0
    assert [x["fraction_of_equity_per_1R"] for x in res["rows"]] == [0.0, 0.0]
    assert "Kelly on the shrunk estimate is 0" in res["kelly_is_0_because"] and "50000 tries" in res["kelly_is_0_because"]
    assert len(res["warnings"]) == 2 and not BANNED.search(out)


def test_tries_come_from_the_log_or_the_typed_count_and_none_is_refused(tmp_path, sandbox):
    path, _ = trades(tmp_path)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.5"])
    assert code == 2 and out == "" and "Tries not logged" in err
    a = json.loads(run(["kelly", "--trades", str(path), "--kelly", "0.5", "--tries-declared", "4"])[1])
    b = json.loads(run(["kelly", "--trades", str(path), "--kelly", "0.5", "--tries-declared", "40"])[1])
    assert a["tries"] == 4 and b["tries"] == 40 and b["claim_c"] < a["claim_c"]   # more tries, more shrink


def test_trades_without_risk_are_refused(tmp_path, sandbox):
    rows = fx.sim_trades(40)
    path = fx.trades_csv(tmp_path / "n.csv", rows)
    code, out, err = run(["kelly", "--trades", str(path), "--kelly", "0.5", "--tries-declared", "5"])
    assert code == 2 and out == "" and "risk" in err


def test_the_pitfalls_page_points_to_the_command_and_keeps_its_words():
    page = (HERE.parents[1] / "pitfalls" / "sizing-and-kelly.md").read_text()
    assert "qwk kelly" in page and "computed on the shrunk estimate of the edge, not the raw backtest" in page
