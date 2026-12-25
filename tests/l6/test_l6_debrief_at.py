# SPDX-License-Identifier: MIT
"""The weekly debrief, for the parts the kit's code owns. The skill's
narration stays in its eval cases (skills/debrief/evals/cases.json); the skips below say which halves are not code."""
from __future__ import annotations

import io
import json
import math
import random
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "d29"))
from d29_common import NetTrap  # noqa: E402

from quantwright import cli  # noqa: E402
from quantwright.statement import debrief as D  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
V = ROOT / "vectors" / "statement"
EXPECTED = json.loads((V / "expected.json").read_text(encoding="utf-8"))  # written by /check's own TypeScript
RULES = {"maxTradesPerDay": 2, "noEntryBefore": "09:45", "noEntryAfter": "15:00", "maxLots": 2}
VERDICT = re.compile(r"\b(broken|stop|pass|fail)\b", re.I)


def _statement(this: str, last: str, monkeypatch) -> tuple[dict, NetTrap]:
    net = NetTrap(monkeypatch)
    out = io.StringIO()
    code = cli.main(["statement", str(V / "fixtures" / this), "--json", "--previous", str(V / "fixtures" / last),
                     "--rules", json.dumps(RULES)], cli.Deps(out=out, err=out))
    assert code == 0, out.getvalue()
    return json.loads(out.getvalue()), net


# ---------- the numbers are /check's, the change is the difference, nothing is sent ----------

PAIRS = [("check-parsers/ninjatrader/nt_korean.csv", "check-parsers/ninjatrader/nt_iso_no_commission.csv"),
         ("check-parsers/ibkr/flex_stocks.xml", "check-parsers/tradovate/tilt_performance.csv")]


def change_errors(doc: dict, this: str, last: str) -> list[str]:
    now, before = EXPECTED["files"][this]["week"], EXPECTED["files"][last]["week"]
    e = []
    if doc["week"]["breaches"] != now["breaches"] or doc["week"]["trades"] != now["trades"] \
            or not math.isclose(doc["week"]["net"], now["net"], abs_tol=1e-9):
        e.append("this week's numbers are not /check's")
    want = {"trades": now["trades"] - before["trades"], "net": now["net"] - before["net"],
            **{f"breaches.{r}": now["breaches"][r] - before["breaches"][r] for r in now["breaches"]}}
    got = {"trades": doc["change"]["trades"], "net": doc["change"]["net"],
           **{f"breaches.{r}": v for r, v in doc["change"]["breaches"].items()}}
    e += [f"change {k}: {got.get(k)} != {w}" for k, w in want.items() if got.get(k) is None or abs(got[k] - w) > 1e-9]
    return e


@pytest.mark.parametrize("this,last", PAIRS)
def test_at_1b_85_two_statements_give_check_numbers_and_the_change_is_the_difference(this, last, monkeypatch):
    doc, net = _statement(this, last, monkeypatch)
    assert change_errors(doc, this, last) == []
    assert any(v for v in doc["change"]["breaches"].values()) or doc["change"]["trades"]  # not a zero pair
    assert net.requests == []  # the debrief count is off by default: no yes, no request at all


def test_at_1b_85_must_fail_a_change_column_that_is_not_the_difference(monkeypatch):
    real = D.change_of
    monkeypatch.setattr(D, "change_of", lambda now, before: dict(real(now, before), trades=now["trades"]))
    doc, _ = _statement(*PAIRS[0], monkeypatch)
    assert change_errors(doc, *PAIRS[0]) == ["change trades: 3 != -1"]


@pytest.mark.skip(reason="FINDING: AT-1b-85's 'with the yes, exactly one constant-body call' has no sender in the kit: "
                         "`qwk settings debrief-count` is local only and nothing calls our server (doctor.py). The "
                         "no-yes half is checked above.")
def test_at_1b_85_with_the_yes_exactly_one_constant_body_call():
    raise AssertionError("no sender")


# ---------- a TradingView export is not read ----------

def test_at_1b_86_a_tradingview_export_in_the_folder_is_not_read(tmp_path):
    p = tmp_path / "List of Trades.csv"
    p.write_text("Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD\n"
                 "1,Exit long,Close,2026-10-01 10:00,101,1,1\n1,Entry long,Buy,2026-10-01 09:30,100,1,0\n")
    out = io.StringIO()
    assert cli.main(["statement", str(p), "--json"], cli.Deps(out=out, err=out)) == 2
    assert "Entry long" not in out.getvalue() and "error" in json.loads(out.getvalue())


@pytest.mark.skip(reason="FINDING: AT-1b-86's 'off unless the user said yes' and 'reads only the named folder' are the "
                         "host's scheduled task, set up by the skill (eval case debrief-schedule-no-tv-tool); no kit code.")
def test_at_1b_86_the_scheduled_form_is_off_unless_the_user_said_yes():
    raise AssertionError("host scheduler")


# ---------- the drawn band equals a Python reference; outside is said without a verdict ----------

def ref_band(pool: list, size: int, seed: int = 20261109, resamples: int = 1000) -> tuple[float, float]:
    """An independent reference: mulberry32 written from the JS source, numpy for the drawdown and the quantiles."""
    a = seed & 0xFFFFFFFF
    M = 0xFFFFFFFF
    draws = np.empty(resamples * size)
    for i in range(resamples * size):
        a = (a + 0x6D2B79F5) & M
        t = ((a ^ (a >> 15)) * (1 | a)) & M
        t = ((t + (((t ^ (t >> 7)) * (61 | t)) & M)) & M) ^ t
        draws[i] = ((t ^ (t >> 14)) & M) / 2 ** 32
    picks = np.asarray(pool)[np.floor(draws * len(pool)).astype(int)].reshape(resamples, size)
    cum = np.cumsum(picks, axis=1)
    peak = np.maximum.accumulate(np.maximum(cum, 0), axis=1)
    dd = np.minimum((cum - peak).min(axis=1), 0)
    return float(np.quantile(dd, 0.05)), float(np.quantile(dd, 0.95))


def trade_lists() -> list[list[float]]:
    out = []
    for i in range(20):
        r = random.Random(1000 + i)
        out.append([round(r.gauss(5, 60), 2) for _ in range(30 + 3 * i)])
    return out


@pytest.mark.parametrize("i", range(20))
def test_at_1b_87_the_drawn_band_equals_the_python_reference(i):
    pool = trade_lists()[i]
    size = 5 + i % 7
    b = D.drawn_band(pool, size)
    lo, hi = ref_band(pool, size)
    assert abs(b["lo"] - lo) <= 1e-9 and abs(b["hi"] - hi) <= 1e-9


def test_at_1b_87_must_fail_a_band_drawn_with_another_seed():
    pool = trade_lists()[0]
    b = D.drawn_band(pool, 6, seed=20261110)
    lo, hi = ref_band(pool, 6)
    assert abs(b["lo"] - lo) > 1e-9 or abs(b["hi"] - hi) > 1e-9


def test_at_1b_87_a_week_outside_says_outside_your_band_and_no_verdict_word():
    pool = trade_lists()[3]
    line = D.band_line([-900.0, -400.0, -300.0], -1600.0, pool)
    assert line["kind"] == "drawn" and line["inside"] is False and "outside your band" in line["text"]
    assert not VERDICT.search(line["text"]) and not VERDICT.search(D.BAND_LABEL)
    typed = D.band_line([-900.0], -900.0, pool, max_loss=500)
    assert "outside your band" in typed["text"] and not VERDICT.search(typed["text"])


def test_at_1b_87_the_verdict_check_catches_each_word():
    for w in ("Your band is broken.", "Stop trading.", "pass", "You fail the band."):
        assert VERDICT.search(w), w
