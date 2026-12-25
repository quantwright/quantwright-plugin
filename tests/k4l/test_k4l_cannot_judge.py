# SPDX-License-Identifier: MIT
"""The kit's card and court refusals carry the app's `cannot_judge` codes, through a vector
copied from the app's lib/core/cannotJudge.ts (fixtures/app-cannot-judge.json: the app's own outputs and its sha)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k4"))
import k4_fixtures as fx  # noqa: E402

from quantwright import card, court, courtfreeze  # noqa: E402
from quantwright.util import Refused  # noqa: E402

APP = json.loads((Path(__file__).parent / "fixtures" / "app-cannot-judge.json").read_text(encoding="utf-8"))
FEW = next(v["expected"] for v in APP["cannotJudgeOf"] if v["facts"] == {"gradeWithheld": "few_trades"})


def test_the_kit_holds_the_apps_codes_and_lines():
    assert list(court.CANNOT_JUDGE_CODES) == APP["CANNOT_JUDGE_CODES"]
    assert court.CANNOT_JUDGE_TEXT == APP["CANNOT_JUDGE_TEXT"]


@pytest.mark.parametrize("case", APP["cannotJudgeOf"], ids=lambda c: json.dumps(c["facts"]))
def test_the_kits_cannot_judge_of_gives_the_apps_output(case):
    f = case["facts"]
    assert court.cannot_judge_of(f.get("gradeWithheld"), f.get("leak", False), f.get("codes", ())) == case["expected"]


def test_a_card_under_30_trades_carries_the_apps_too_few_trades_code(tmp_path):
    c = card.build(fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(n=12)), capital=1e5, lab=tmp_path)
    assert c["metrics"]["trades"] == 12
    assert c["cannot_judge"] == FEW and FEW[0]["code"] == "too_few_trades"


def test_a_card_at_30_trades_carries_no_code(tmp_path):
    c = card.build(fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(n=30)), capital=1e5, lab=tmp_path)
    assert "cannot_judge" not in c


def _daily_bars(path: Path, start: str = "2024-01-02", n: int = 200) -> Path:
    days = np.busday_offset(np.datetime64(start), np.arange(n), roll="forward")
    rng = np.random.default_rng(5)
    close = 100 + np.cumsum(rng.normal(0, 1, n))
    rows = ["session_date,open,high,low,close,volume"]
    for d, c in zip(days, close):
        rows.append(f"{d},{c:.4f},{c + 1:.4f},{c - 1:.4f},{c:.4f},1000")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("n, code", [(12, "too_few_trades"), (29, "too_few_trades")])
def test_the_courts_under_30_refusal_names_the_same_code(tmp_path, n, code):
    t = fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(n=n))
    with pytest.raises(Refused) as e:
        courtfreeze.stats_from_files(t, _daily_bars(tmp_path / "b.csv"), "fz-test", 1, 1)
    assert e.value.text == f"{court.REFUSE_TRADES} Nothing was frozen. cannot_judge: {code}"
    assert code == FEW[0]["code"]


def test_a_court_refusal_without_an_app_code_carries_none(tmp_path):
    rows = fx.sim_trades(n=40)
    days = np.busday_offset(np.datetime64("2024-01-02"), np.arange(40) % 8, roll="forward")
    for r, d in zip(rows, days):  # 40 trades inside two weeks: refused for weeks, which has no app code
        r["entry_ts"], r["exit_ts"] = f"{d}T14:30:00", f"{d}T20:00:00"
    t = fx.trades_csv(tmp_path / "t.csv", rows)
    with pytest.raises(Refused) as e:
        courtfreeze.stats_from_files(t, _daily_bars(tmp_path / "b.csv"), "fz-test", 1, 1)
    assert e.value.text == f"{court.REFUSE_WEEKS} Nothing was frozen."
