# SPDX-License-Identifier: MIT
"""The weekly court intake in the kit: `qwk court send` sends only the allowed fields and refuses
TradingView-sourced and licence-forbidden runs, and the state is the server's on shared vectors."""
from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from helpers import same_result
from quantwright import cli, courtintake, vectors
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
SHA = "a" * 64
ARGS = ["court", "send", "--freeze-id", "f-1", "--week", "2029-W01", "--net-sum", "1.5", "--k", "4",
        "--baseline-sum", "0.7", "--statement-sha256", SHA, "--missed", "1", "--late-fills", "2",
        "--long-holds", "1"]


class Server:
    def __init__(self):
        self.sent = []

    def court_week(self, body):
        self.sent.append(body)


def run(argv, server=None):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, court_server=server)), out.getvalue(), err.getvalue()


def test_send_sends_exactly_the_eleven_fields_and_says_what_stayed_home():
    srv = Server()
    code, out, _ = run(ARGS + ["--licence-row", "broker_statement"], srv)
    assert code == 0
    assert len(srv.sent) == 1
    assert tuple(srv.sent[0]) == courtintake.FIELDS and len(courtintake.FIELDS) == 11
    assert srv.sent[0] == {"freeze_id": "f-1", "iso_week": "2029-W01", "net_sum": 1.5, "k": 4, "baseline_sum": 0.7,
                           "statement_sha256": SHA, "missed": 1, "extra": 0, "early": 0, "late_fills": 2,
                           "long_holds": 1}
    assert "numbers you sent; we checked the timing and the maths" in out
    assert "stayed on this machine" in out


def test_nothing_is_sent_without_a_server_client():
    srv = Server()
    code, out, _ = run(ARGS + ["--licence-row", "broker_statement"], None)
    assert code == 2 and "Nothing was sent" in out and srv.sent == []


@pytest.mark.parametrize("extra", [
    ["--licence-row", "tradingview_trades"],
    ["--licence-row", "broker_statement", "--source", "my TradingView List of trades"],
])
def test_refuses_rows_sourced_from_tradingview(extra):
    srv = Server()
    code, out, err = run(ARGS + extra, srv)
    assert code == 2 and srv.sent == []
    assert "TradingView" in (out + err) and "Nothing was sent" in (out + err)


@pytest.mark.parametrize("row", ["kibot", "unknown", "no-such-row"])
def test_refuses_a_licence_row_that_forbids_weekly_sums(row):
    srv = Server()
    code, out, err = run(ARGS + ["--licence-row", row], srv)
    assert code == 2 and srv.sent == []
    assert "licence row" in (out + err)


def test_the_strictest_row_wins_and_a_source_is_required():
    srv = Server()
    assert run(ARGS + ["--licence-row", "broker_statement", "--licence-row", "kibot"], srv)[0] == 2
    assert run(ARGS, srv)[0] == 2
    assert srv.sent == []
    assert run(ARGS + ["--licence-row", "sim"], srv)[0] == 0 and len(srv.sent) == 1


def test_a_body_with_rows_or_prices_is_never_built():
    good = courtintake.make_body("f-1", "2029-W01", 1.0, 3, 0.5, SHA)
    for extra in ({"trades": [1]}, {"price": 1.0}, {"received_at": "2029-01-08T00:00:00Z"}, {"late": False}):
        with pytest.raises(Refused):
            courtintake.check_body({**good, **extra})
    with pytest.raises(Refused):
        courtintake.check_body({k: v for k, v in good.items() if k != "k"})
    with pytest.raises(Refused):
        courtintake.check_body({**good, "net_sum": float("nan")})
    with pytest.raises(Refused):
        courtintake.check_body({**good, "iso_week": "2025-W53"})
    with pytest.raises(Refused):
        courtintake.send({**good, "trades": []}, ["broker_statement"], server=Server())


def test_calendar_settle_and_late():
    assert courtintake.settled_at("2029-W01").isoformat() == "2029-01-08T00:00:00+00:00"
    assert not courtintake.is_late("2029-W01", "2029-01-15T00:00:00Z")
    assert courtintake.is_late("2029-W01", "2029-01-15T00:00:01Z")
    assert courtintake.expected_weeks("2028-12-28T15:30:00Z", "2029-01-22T00:00:00Z") == ["2029-W01", "2029-W02", "2029-W03"]


# ---------- the shipped vectors ----------

def test_intake_vectors_match_regenerate_identically_and_reach_several_states(tmp_path):
    shipped = ROOT / "vectors/court-intake/intake.json"
    assert vectors.check_dir(ROOT / "vectors") == []
    vectors.generate(tmp_path)
    assert same_result((tmp_path / "court-intake/intake.json").read_text(), shipped.read_text())
    exp = json.loads(shipped.read_text())["expected"]
    sc = exp["scenarios"]
    assert len({s["state"] for s in sc}) >= 3
    assert any(s["missing"] for s in sc) and any(s["late"] for s in sc)
    assert all(s["line"].endswith("(numbers you sent; we checked the timing and the maths)") for s in sc)


def test_late_week_is_not_counted_and_gaps_are_named():
    v = json.loads((ROOT / "vectors/court-intake/intake.json").read_text())
    s = next(x for x, e in zip(v["input"]["scenarios"], v["expected"]["scenarios"]) if e["late"])
    got = courtintake.intake_state(s["row"], s["weeks"], s["first_at"], s["now"])
    on_time = courtintake.intake_state(s["row"], [dict(w, late=False) for w in s["weeks"]], s["first_at"], s["now"])
    assert got["n"] < on_time["n"] and got["missing"]
    assert got["capped_by_gaps"] and got["state"] == "too_early" and on_time["state"] == "holding_up"


def test_must_fail_an_intake_vector_edited(tmp_path):
    vectors.generate(tmp_path)
    p = tmp_path / "court-intake/intake.json"
    v = json.loads(p.read_text())
    v["expected"]["scenarios"][0]["n"] += 1
    p.write_text(json.dumps(v))
    bad = vectors.check_dir(tmp_path)
    assert len(bad) == 1 and bad[0].startswith("intake.json: court_intake.scenarios expected")


# ---------- gaps block "holding up", never a negative state ----------

def _stream(seed, mean, n=150, drop=(), late=()):
    import numpy as np
    fwd = vectors._court_weeks(np.random.default_rng(seed), n, 2.0, mean, 1.0, start="2029-01-01")
    ws = [{"iso_week": w["week"], "net_sum": w["x_y"], "k": w["x_k"], "baseline_sum": w["z_y"], "late": j in late}
          for j, w in enumerate(fwd) if j not in drop]
    return fwd, ws


def _row():
    v = json.loads((ROOT / "vectors/court-intake/intake.json").read_text())
    return v["input"]["scenarios"][0]["row"], v["input"]["scenarios"][0]["first_at"]


def _now(n):
    import datetime as dt
    return (dt.date(2029, 1, 1) + dt.timedelta(days=7 * n)).isoformat() + "T00:00:01Z"


def test_a_complete_record_holds_up_and_five_percent_gaps_still_can():
    row, first = _row()
    _, ws = _stream(42402, 0.6)
    assert courtintake.intake_state(row, ws, first, _now(150))["state"] == "holding_up"
    _, ws = _stream(42407, 0.6, drop={j for j in range(150) if (j + 1) % 20 == 0})
    r = courtintake.intake_state(row, ws, first, _now(150))
    assert r["state"] == "holding_up" and not r["capped_by_gaps"]


def test_withholding_the_worst_15_percent_never_reaches_holding_up():
    row, first = _row()
    for seed in range(42420, 42432):
        fwd, _ = _stream(seed, 0.6)
        worst = set(sorted(range(150), key=lambda j: fwd[j]["x_y"])[:23])
        _, ws = _stream(seed, 0.6, drop=worst)
        r = courtintake.intake_state(row, ws, first, _now(150))
        assert r["state"] != "holding_up", seed
        # and the same stream with everything sent does hold up (the cap, not the data, is what stops it)
    full = [courtintake.intake_state(row, _stream(s, 0.6)[1], first, _now(150))["state"] for s in range(42420, 42432)]
    assert full.count("holding_up") >= 10


def test_three_missing_in_a_row_among_the_last_13_blocks_even_with_few_gaps():
    row, first = _row()
    _, ws = _stream(42408, 0.6, drop={140, 141, 142})
    r = courtintake.intake_state(row, ws, first, _now(150))
    assert r["capped_by_gaps"] and r["state"] == "too_early" and r["qualifier"] is False
    assert "3 of 150 weeks missing or late; holding up needs 90% on time" in r["line"]
    # three missing but older than the last 13 weeks, and under 10%: not blocked
    _, ws = _stream(42408, 0.6, drop={100, 101, 102})
    assert courtintake.intake_state(row, ws, first, _now(150))["state"] == "holding_up"
    # two in a row, twice, in the last 13: not blocked
    _, ws = _stream(42408, 0.6, drop={140, 141, 144, 145})
    assert courtintake.intake_state(row, ws, first, _now(150))["state"] == "holding_up"
    # late weeks count as bad the same way
    _, ws = _stream(42408, 0.6, late={140, 141, 142})
    assert courtintake.intake_state(row, ws, first, _now(150))["capped_by_gaps"]


def test_gaps_never_block_a_negative_state():
    row, first = _row()
    _, ws = _stream(42409, 0.0, drop={j for j in range(150) if (j + 1) % 4 == 0})   # 25% missing
    r = courtintake.intake_state(row, ws, first, _now(150))
    assert r["state"] == "looks_like_luck" and not r["capped_by_gaps"]
    r = courtintake.intake_state(dict(row, c=-0.05), ws, first, _now(150))
    assert r["state"] == "cant_reach" and not r["capped_by_gaps"]
