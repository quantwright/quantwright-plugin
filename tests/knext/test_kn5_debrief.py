# SPDX-License-Identifier: MIT
"""The debrief's "since you were away" and "due for review" come from `qwk debrief
--json`, not from the agent reading the log with grep. TradingView lines are never counted; a retired study is never
due; each call records the debrief."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_kn1_run import lab_with_runner, qwk  # noqa: E402
from quantwright import debrief  # noqa: E402
from quantwright.lab import graph  # noqa: E402

ROOT = HERE.parents[1]
UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


def at(day: int, month: int = 12) -> dt.datetime:
    return dt.datetime(2026, month, day, 8, 0, tzinfo=UTC)


def version(lab, label, day, month=12):
    graph.append(lab, "version", {"by": "qwk record", "kind": "version", "study": "rsi2", "label": label}, now=at(day, month))


def seen(lab, when: dt.datetime):
    (lab / debrief.STATE).parent.mkdir(parents=True, exist_ok=True)
    (lab / debrief.STATE).write_text(json.dumps({"last": when.strftime("%Y-%m-%dT%H:%M:%SZ")}))


def busy_lab(tmp_path):
    lab = lab_with_runner(tmp_path)
    version(lab, "fast 10", 2, 11)                     # before a debrief on 30 Nov
    version(lab, "fast 11", 3)
    version(lab, "fast 11", 4)                         # the same label again: one version, two runs
    version(lab, "fast 12", 5)
    graph.append(lab, "run", {"by": "qwk record", "kind": "mae", "study": "rsi2"}, now=at(5))  # counts nothing
    graph.append(lab, "holdout_spend", {"study": "rsi2"}, now=at(6))
    graph.append(lab, "run", {"source": "tradingview", "tool": "data_get_ohlcv"}, now=at(6))  # never counted
    return lab


def test_away_more_than_a_week_counts_the_gap_without_tradingview(tmp_path):
    lab = busy_lab(tmp_path)
    seen(lab, dt.datetime(2026, 11, 30, 9, 0, tzinfo=UTC))
    out = debrief.build(lab, NOW)
    assert out["schema"] == "qw-debrief-1" and out["last_debrief"] == "2026-11-30T09:00:00Z"
    a = out["since_away"]
    assert (a["runs"], a["versions"], a["holdout_looks"]) == (3, 2, 1)
    assert a["text"] == ("Since your last debrief (2026-11-30, 10 days ago), the log shows: 3 run(s) logged, 2 "
                         "version(s) tried, 1 look(s) at held-out data. TradingView events are not counted.")


def test_never_debriefed_counts_the_whole_log(tmp_path):
    a = debrief.build(busy_lab(tmp_path), NOW)["since_away"]
    assert (a["runs"], a["versions"], a["holdout_looks"]) == (4, 3, 1)
    assert a["text"].startswith("No debrief recorded on this machine yet. Since the log began (2026-11-02), it shows: ")


def test_a_debrief_within_a_week_has_no_away_section(tmp_path):
    lab = busy_lab(tmp_path)
    seen(lab, dt.datetime(2026, 12, 4, 9, 0, tzinfo=UTC))
    assert debrief.build(lab, NOW)["since_away"] is None


def test_due_for_review_comes_from_cadence_oldest_first_at_most_five(tmp_path):
    lab = lab_with_runner(tmp_path)
    cad = lambda s, every, frm: graph.append(lab, "cadence", {"by": "qwk lab cadence", "study": s, "every_days": every,
                                                              "from": frm}, now=at(1))
    cad("weekly", 7, "2026-11-01")        # 1, 8, ... Nov; 6 Dec is the first date after the 5 Dec debrief
    cad("later", 30, "2026-12-20")        # not yet
    cad("gone", 7, "2026-11-01")
    graph.append(lab, "retire", {"by": "qwk lab retire", "study": "gone", "reason": "dead"}, now=at(2))
    cad("moved", 1, "2026-11-01")
    cad("moved", 30, "2026-12-30")        # the newest cadence wins: not due
    for i in range(6):
        cad(f"daily{i}", 1, f"2026-12-0{i + 1}")
    seen(lab, dt.datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    due = debrief.build(lab, NOW)["due"]
    assert [(r["study"], r["due"]) for r in due] == [("daily0", "2026-12-06"), ("daily1", "2026-12-06"),
                                                     ("daily2", "2026-12-06"), ("daily3", "2026-12-06"),
                                                     ("daily4", "2026-12-06")]
    assert len(due) == 5 and "gone" not in [r["study"] for r in due]
    seen(lab, dt.datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    for i in range(6):
        graph.append(lab, "retire", {"by": "qwk lab retire", "study": f"daily{i}", "reason": "x"}, now=at(7))
    assert debrief.build(lab, NOW)["due"] == [{"study": "weekly", "due": "2026-12-06", "every_days": 7}]


def test_json_reads_only_and_record_marks_the_debrief_and_nothing_is_written_outside_a_lab(tmp_path):
    lab = busy_lab(tmp_path)
    code, out, _ = qwk(lab, "debrief", "--json")
    first = json.loads(out)
    assert code == 0 and first["since_away"]["versions"] == 3 and first["last_debrief"] is None
    assert not (lab / debrief.STATE).exists() and json.loads(qwk(lab, "debrief", "--json")[1]) == first
    code, out, _ = qwk(lab, "debrief", "--record")
    assert code == 0 and out.startswith("Debrief recorded (") and "The next debrief counts from here." in out
    assert json.loads(qwk(lab, "debrief", "--json")[1])["since_away"] is None
    bare = tmp_path / "bare"
    bare.mkdir()
    code, out, _ = qwk(bare, "debrief", "--json")
    assert code == 0 and json.loads(out)["note"] == debrief.NO_LAB and list(bare.iterdir()) == []
