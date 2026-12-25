# SPDX-License-Identifier: MIT
"""The `firstrate` row lets a court week's counts and weekly
net sums leave the machine, and nothing that could rebuild bars. Read through the court intake's own field map."""
from __future__ import annotations

import pytest

from quantwright import courtintake
from quantwright.data import licences
from quantwright.util import Refused

WEEK = courtintake.make_body("frz_1", "2026-W48", 1.25, 7, 0.75, "ab" * 32, missed=1, extra=0, early=0,
                            late_fills=2, long_holds=0)


def leaves(body: dict, rows: list[str]) -> set[str]:
    """The body's fields that the rows' egress lets out, by the intake's category for each field."""
    probe = {f: courtintake._CATEGORY.get(f, f) for f in body}
    allowed = set(licences.egress_filter({c: True for c in probe.values()}, rows))
    return {f for f, c in probe.items() if c in allowed}


def test_the_row_is_the_legal_reads():
    r = licences.row("firstrate")
    assert r["context_ok"] == "yes" and r["date_read"] == "2026-12-06" and r["redistribution"] == "no"
    assert r["terms_url"] == "https://firstratedata.com/about/license"
    assert r["egress"] == ["code_hash", "dates", "run_commitment", "counts", "weekly_sums"]
    assert licences.context_ok("firstrate")


def test_a_firstrate_week_lets_counts_and_weekly_sums_out():
    out = leaves(WEEK, ["firstrate"])
    assert {"net_sum", "baseline_sum", "k", "missed", "extra", "early", "late_fills", "long_holds"} <= out
    # the firstrate row itself lets no hash out; the intake judges statement_sha256 (a fingerprint of the user's own
    # broker statement) against the broker_statement row instead, below
    assert "statement_sha256" not in out


def test_a_bars_payload_still_does_not_leave():
    bars = dict(WEEK, bars=[[1, 100.0, 101.0, 99.5, 100.5]], close=[100.5])
    assert not {"bars", "close"} & leaves(bars, ["firstrate"])
    with pytest.raises(Refused, match="exactly these fields"):
        courtintake.check_body(bars)


# ---------- the intake routes statement_sha256 to the broker_statement row ----------

import io  # noqa: E402

from quantwright import cli  # noqa: E402

SHA = "a" * 64
ARGS = ["court", "send", "--freeze-id", "f-1", "--week", "2029-W01", "--net-sum", "1.5", "--k", "4",
        "--baseline-sum", "0.7", "--statement-sha256", SHA, "--missed", "1", "--late-fills", "2"]


class Server:
    def __init__(self):
        self.sent = []

    def court_week(self, body):
        self.sent.append(body)


def send(argv, srv):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(argv, cli.Deps(out=out, err=err, court_server=srv)), out.getvalue(), err.getvalue()


def test_a_firstrate_week_with_its_statement_fingerprint_counts_and_sums_is_sent():
    srv = Server()
    code, out, err = send(ARGS + ["--licence-row", "firstrate"], srv)
    assert code == 0 and courtintake.was_sent(out.splitlines()[0]), out + err
    (body,) = srv.sent
    assert body["statement_sha256"] == SHA and body["net_sum"] == 1.5 and body["k"] == 4 and body["late_fills"] == 2


@pytest.mark.parametrize("extra", [{"data_sha256": SHA}, {"bars_root": SHA}, {"leaves": [SHA]}])
def test_a_hash_of_the_data_or_any_unknown_field_is_still_refused_under_firstrate(extra):
    srv = Server()
    with pytest.raises(Refused) as e:
        courtintake.send({**WEEK, **extra}, ["firstrate"], server=srv)
    assert e.value.text == courtintake.LICENCE_REFUSED and srv.sent == []
    with pytest.raises(Refused):
        courtintake.check_sources(["firstrate"], fields=list(WEEK) + list(extra))


@pytest.mark.parametrize("rows,sources", [(["firstrate"], ["my TradingView List of trades"]),
                                          (["tradingview_trades"], None), (["firstrate", "tradingview_chart_export"], None)])
def test_a_tradingview_sourced_run_is_still_refused(rows, sources):
    srv = Server()
    with pytest.raises(Refused) as e:
        courtintake.send(dict(WEEK), rows, sources, server=srv)
    assert e.value.text == courtintake.TV_REFUSED and srv.sent == []
