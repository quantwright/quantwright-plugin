# SPDX-License-Identifier: MIT
"""The news-window firm-rule rows, kit half: every row has its source and the date it was read; a rule that
isn't recorded stays unknown and is never guessed."""
from __future__ import annotations

import csv
import json
import re

import pytest
from kb_fixtures import FLEX, run

from quantwright import newswindow
from quantwright.util import Refused

ROWS = list(csv.DictReader(open(newswindow.BUNDLED_FIRMS, encoding="utf-8")))


def test_every_row_has_its_source_and_date_or_is_unknown_with_a_todo():
    assert len(ROWS) >= 15
    for r in ROWS:
        key = (r["firm"], r["account"], r["phase"])
        assert r["restricted"] in ("yes", "no", "unknown"), key
        if r["restricted"] == "unknown":
            assert r["note"].startswith("TODO") and not r["source_url"] and not r["minutes_before"], key
            continue
        assert r["source_url"].startswith("https://") and re.fullmatch(r"20\d\d-\d\d-\d\d", r["date_read"]), key
        if r["restricted"] == "yes":
            assert float(r["minutes_before"]) >= 0 and float(r["minutes_after"]) >= 0, key
            assert r["restricts"] in ("open-close", "open", "flat"), key
            assert all(e in newswindow.EVENT_KEYS for e in r["events"].split("|") if e), key
        else:
            assert r["minutes_before"] == "" and r["minutes_after"] == "", key
    assert len({(r["firm"], r["account"], r["phase"]) for r in ROWS}) == len(ROWS)


def test_a_shipped_row_gives_its_window_with_source_and_date():
    w = newswindow.firm_window(newswindow.BUNDLED_FIRMS, "Example Firm A", "Standard", "funded")
    assert (w["before"], w["after"], w["restricts"], w["events"]) == (2.0, 2.0, "open-close", ["fomc", "nfp", "cpi"])
    assert "https://example.com/a/news-trading (read 2026-12-06)" in w["source"]


def test_unknown_is_refused_and_never_guessed():
    with pytest.raises(Refused, match="isn't recorded yet, and qwk doesn't guess"):
        newswindow.firm_window(newswindow.BUNDLED_FIRMS, "Example Firm X", "unknown", "unknown")
    with pytest.raises(Refused, match="No row for"):
        newswindow.firm_window(newswindow.BUNDLED_FIRMS, "Some Firm", "x", "y")


def test_a_firm_that_states_no_restriction_says_so_with_its_source():
    with pytest.raises(Refused, match="states no news restriction.*example.com/c/news-trading.*read 2026-12-06"):
        newswindow.firm_window(newswindow.BUNDLED_FIRMS, "Example Firm C", "all", "both")


def _stmt(open_, close):
    return {"format": "ibkr_flex", "statement": {"trades": [{"openTime": open_, "closeTime": close}]}}


CAL = [{"at": newswindow.dt.datetime(2026, 11, 6, 13, 30, tzinfo=newswindow.dt.timezone.utc), "agency": "BLS",
        "event": "Employment Situation", "source_url": "https://x", "date_read": "2026-11-27"},
       {"at": newswindow.dt.datetime(2026, 11, 10, 13, 30, tzinfo=newswindow.dt.timezone.utc), "agency": "BLS",
        "event": "Consumer Price Index", "source_url": "https://x", "date_read": "2026-11-27"}]


def chk(st, **kw):
    return newswindow.check(st, CAL, 2, 2, zone="UTC", offset_minutes=None, window_source="s", **kw)


def test_the_events_column_limits_the_check_to_the_releases_the_firm_names():
    st = _stmt("2026-11-06 13:29:00", "2026-11-06 14:30:00")          # opens a minute before the jobs report
    assert chk(st)["trades_near_a_release"] == 1
    assert chk(st, events=["cpi"])["trades_near_a_release"] == 0      # a CPI-only rule (Example Firm B) isn't about it
    assert chk(st, events=["nfp"])["trades_near_a_release"] == 1


def test_an_open_only_rule_ignores_the_close_and_a_flat_rule_counts_a_position_held_through():
    close_in = _stmt("2026-11-06 10:00:00", "2026-11-06 13:31:00")
    assert chk(close_in)["trades_near_a_release"] == 1
    assert chk(close_in, restricts="open")["trades_near_a_release"] == 0
    held = _stmt("2026-11-06 10:00:00", "2026-11-06 16:00:00")
    assert chk(held)["trades_near_a_release"] == 0                    # neither fill is in the window
    r = chk(held, restricts="flat")
    assert r["trades_near_a_release"] == 1 and r["hits"][0]["when"] == "open through"


def test_the_cli_reads_the_shipped_rows(tmp_path):
    code, out, err = run(["news-window", str(FLEX / "flex_futures.xml"), "--firm-rules", "shipped", "--firm", "Example Firm A",
                          "--account", "Standard", "--phase", "funded", "--statement-zone", "America/New_York"])
    assert code == 0, err
    res = json.loads(out)
    assert "example.com/a/" in res["window"]["source"] and res["checked"] is True
    assert res["firm_rules_as_of"] == "2026-12-06"  # dated, and the user is told to check
    assert res["text"].endswith("Firm rules as of 6 Dec 2026; check your firm's current rules.")
    code, _, err = run(["news-window", str(FLEX / "flex_futures.xml"), "--firm-rules", "shipped", "--firm", "Example Firm X",
                        "--account", "unknown", "--phase", "unknown", "--statement-zone", "UTC"])
    assert code == 2 and "doesn't guess" in err


def test_the_served_rows_have_exactly_the_servers_seven_columns_and_only_stated_windows():
    rows = newswindow.served_firm_rules()
    assert rows and all(tuple(r) == ("firm", "account", "phase", "minutes_before", "minutes_after", "source_url", "date_read")
                        for r in rows)
    assert len(rows) == sum(1 for r in ROWS if r["restricted"] == "yes")
    assert all(r["minutes_before"] != "" and r["source_url"] and r["date_read"] for r in rows)
    assert not [r for r in rows if r["firm"] in ("Example Firm C", "Example Firm X", "Example Firm X")]
