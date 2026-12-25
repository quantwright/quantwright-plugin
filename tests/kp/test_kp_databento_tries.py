# SPDX-License-Identifier: MIT
"""With a Databento dataset only the code hash, dates, the commitment and the number of
versions tried may leave. No trade count, no result. An unknown source: the same, minus the try count."""
from __future__ import annotations

from quantwright.data import licences

FIELDS = {"code_hash": "h", "dates": "d", "run_commitment": "c", "try_count": 12, "trade_count": 140,
          "counts": 7, "net_profit": 1234.5, "result": {"sharpe": 1.2}}
DERIVED = {"trade_count", "counts", "net_profit", "result"}


def derived_leaks(sent: dict) -> set:
    return DERIVED & set(sent)


def test_databento_lets_out_the_try_count_and_nothing_derived():
    out = licences.egress_filter(FIELDS, ["databento"])
    assert out == {"code_hash": "h", "dates": "d", "run_commitment": "c", "try_count": 12}
    assert not derived_leaks(out)


def test_unknown_source_sends_no_try_count():
    assert licences.egress_filter(FIELDS, ["unknown"]) == {"code_hash": "h", "dates": "d"}
    assert licences.egress_filter(FIELDS, ["databento", "unknown"]) == {"code_hash": "h", "dates": "d"}


def test_a_row_that_allows_counts_allows_the_try_count_and_the_strictest_still_wins():
    assert "try_count" in licences.egress_filter(FIELDS, ["kibot"])
    assert "try_count" in licences.egress_filter(FIELDS, ["kibot", "databento"])
    assert licences.egress_filter(FIELDS, ["tradingview_trades"]) == {}


def test_must_fail_a_build_that_sends_a_trade_count_for_a_databento_run(monkeypatch):
    """Planted defect: a build with no filter for a Databento run. The leak check sees the trade count and result."""
    assert derived_leaks(dict(FIELDS)) == DERIVED
    rows = licences.load()
    rows["databento"] = dict(rows["databento"], egress=rows["databento"]["egress"] + ["counts"])
    monkeypatch.setattr(licences, "load", lambda path=licences.FILE: rows)
    assert derived_leaks(licences.egress_filter(FIELDS, ["databento"]))  # a row that named counts would be caught
