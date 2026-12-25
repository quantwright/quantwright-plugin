# SPDX-License-Identifier: MIT
"""The dropped gates are named with a reason each, and check_gates carries the gate schedule list: budget, hooks re-read,
ledger_7_days, Windows, lens_verified."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

import pytest

from release import check_gates
from release.check_gates import DROPPED, GATES, SCHEDULE

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "krel"))
from gate_kit import good  # noqa: E402


def test_the_dropped_gates_are_named_with_a_reason_and_are_nowhere_else():
    assert set(DROPPED) == {"published_eval", "lift_report", "miss_rate_report", "skills_measured"}
    assert DROPPED["published_eval"] == "no comparison claim in the kit README/listing"
    assert all(why.startswith("Ruled 21 December, applied 23 December: ") for g, why in DROPPED.items() if g != "published_eval")
    assert DROPPED["lift_report"].endswith("It returns as a gate if we ever claim a gain in public.")
    live = set(GATES) | set(check_gates.SPEAKS_FOR) | {g for gates in SCHEDULE.values() for g in gates}
    assert not set(DROPPED) & live


def test_the_schedule_list_is_planning_s_and_covers_every_gate_once():
    assert list(SCHEDULE) == ["budget", "hooks re-read", "ledger_7_days", "Windows", "lens_verified"]
    covered = [g for gates in SCHEDULE.values() for g in gates]
    assert sorted(covered) == sorted(GATES)


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="the tree the wheel is tested from has no git history to name a kit")
def test_a_refusal_names_the_schedule_of_each_failing_gate(tmp_path):
    kit = check_gates.Kit(ROOT)
    for g, f in GATES.items():  # evidence for the commit this tree is at, dated today
        text = good(ROOT, g, kit)
        (tmp_path / f).write_text(text if g == "ledger_7_days" else text.replace("2026-12-21", dt.date.today().isoformat()))
    (tmp_path / "ledger-7-days.json").unlink()
    out = subprocess.run([sys.executable, str(ROOT / "release" / "check_gates.py"), str(tmp_path)],
                         capture_output=True, text=True, cwd=ROOT).stdout
    assert "kit release refused; failing gates: " in out and "  ledger_7_days: ledger-7-days.json is missing" in out
    [line] = [l for l in out.splitlines() if l.startswith("gate schedule: ")]
    assert line.removeprefix("gate schedule: ").split("; ") == ["ledger_7_days"]
