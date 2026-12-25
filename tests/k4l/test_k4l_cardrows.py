# SPDX-License-Identifier: MIT
"""The card's "could be noise" tags, and the same-bar row on
`qwk card`, counted as the Lens's Python reference counts it."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k4"))
sys.path.insert(0, str(ROOT / "lens" / "reference"))
import k4_fixtures as fx  # noqa: E402
from lens_ref import stats as lens  # noqa: E402

from quantwright import card, cardrows, vectors  # noqa: E402

NOISE = sorted((ROOT / "vectors" / "noise").glob("*.json"))



def test_a_55_percent_win_rate_at_40_trades_with_1_to_1_payoffs_is_tagged():
    r = [0.01] * 22 + [-0.01] * 18  # 55% wins, 1:1: the break-even win rate is 50%
    rng = np.random.default_rng(1)
    r = [r[i] for i in rng.permutation(40)]
    row = cardrows.noise_block(r)["metrics"]["win_rate"]
    assert row["value"] == pytest.approx(0.55) and row["reference"] == pytest.approx(0.5)
    assert row["lo"] < 0.5 < row["hi"] and row["noisy"]
    assert row["text"] == f"could be noise at n = 40 (90% range {row['lo']:.4g} to {row['hi']:.4g})"


def test_an_expectancy_whose_interval_excludes_0_is_not_tagged():
    r = list(np.random.default_rng(2).normal(0.01, 0.005, 60))
    row = cardrows.noise_block(r)["metrics"]["expectancy"]
    assert row["lo"] > 0 and row["noisy"] is False and row["text"] is None


def test_a_profit_factor_whose_interval_holds_1_is_tagged():
    r = list(np.random.default_rng(3).normal(0.0005, 0.01, 50))
    row = cardrows.noise_block(r)["metrics"]["profit_factor"]
    assert row["lo"] <= 1 <= row["hi"] and row["noisy"] and row["text"].startswith("could be noise at n = 50")


def test_the_old_half_width_rule_would_not_have_tagged_the_55_percent_win_rate():
    """A defect of an earlier version: half-width > 0.5 x |value| never tags a win rate above about n = 11."""
    r = [0.01] * 22 + [-0.01] * 18
    row = cardrows.noise_block(r)["metrics"]["win_rate"]
    assert not (row["hi"] - row["lo"]) / 2 > 0.5 * abs(row["value"])
    assert row["noisy"]


def test_a_card_at_12_trades_reads_too_few_trades_to_tell_on_every_secondary_metric(tmp_path):
    c = card.build(fx.trades_csv(tmp_path / "t.csv", fx.sim_trades(n=12)), capital=1e5, lab=tmp_path)
    assert c["noise"]["n"] == 12
    assert c["noise"]["metrics"] == {k: {"text": "too few trades to tell"} for k in ("win_rate", "profit_factor",
                                                                                     "expectancy")}


def test_a_card_at_60_trades_carries_the_tags_of_its_returns_on_notional(tmp_path):
    rows = fx.sim_trades(n=60)
    c = card.build(fx.trades_csv(tmp_path / "t.csv", rows), capital=1e5, lab=tmp_path)
    side = [1.0 if r["side"] == "long" else -1.0 for r in rows]
    rets = [(r["exit_price"] - r["entry_price"]) * s * r["qty"] / (r["entry_price"] * r["qty"]) for r, s in zip(rows, side)]
    assert c["noise"] == json.loads(json.dumps(cardrows.noise_block(rets)))
    assert c["noise"]["expand"] == (  # the app's words (lib/core/noiseTags.ts)
        "Ranges come from resampling your trades as if they were independent. Clustered trades make the true range "
        "wider, so a figure without this tag is not proven either.")


@pytest.mark.parametrize("p", NOISE, ids=lambda p: p.name)
def test_the_kits_intervals_equal_the_apps_on_the_shared_vectors(p):
    v = json.loads(p.read_text())
    got = vectors.compute(v["statistic"], v["input"])
    assert vectors._close(got, v["expected"], 1e-9), (got, v["expected"])


# ---------- same-bar ambiguity ----------

def _bars_and_trades(tmp_path, planted: list[bool], levels: bool = True):
    """Daily bars; trade k enters on bar 2k and exits on bar 2k+1, stop 95 and target 110. A planted bar spans both."""
    n = 2 * len(planted) + 1
    days = np.busday_offset(np.datetime64("2024-01-02"), np.arange(n), roll="forward")
    high, low = [100.0] * n, [100.0] * n
    for k, p in enumerate(planted):
        high[2 * k + 1], low[2 * k + 1] = (111.0, 94.0) if p else (111.0, 99.0)  # unplanted: target only
    rows = ["session_date,open,high,low,close,volume"] + [f"{d},100,{h},{lo},100,1000" for d, h, lo in zip(days, high, low)]
    (tmp_path / "b.csv").write_text("\n".join(rows) + "\n")
    trades = [{"entry_ts": f"{days[2 * k]}T00:00:00", "exit_ts": f"{days[2 * k + 1]}T00:00:00", "side": "long", "qty": 1,
               "entry_price": 100.0, "exit_price": 109.0 if k % 2 else 96.0,
               **({"stop": 95.0, "target": 110.0} if levels else {})} for k in range(len(planted))]
    lens_bars = [{"time": i, "close": 100.0, "high": high[i], "low": low[i], "equity": 10000.0, "position_size": 0.0,
                  **({"levels": [[95.0, 110.0]]} if levels and i % 2 == 0 else {})} for i in range(n)]
    lens_trades = [{"entry_time": 2 * k, "exit_time": 2 * k + 1, "entry_price": 100.0, "size": 1,
                    "profit": t["exit_price"] - 100.0, "exit_bar": 2 * k + 1} for k, t in enumerate(trades)]
    run = {"initial_capital": 10000.0, "pointvalue": 1.0, "bars": lens_bars, "trades": lens_trades, "settings": {}}
    return fx.trades_csv(tmp_path / "t.csv", trades), tmp_path / "b.csv", run


@pytest.mark.parametrize("planted", [[True, False, True], [True] * 7 + [False] * 5, [False, True, False, False]])
def test_the_qwk_count_equals_lens_refs(tmp_path, planted):
    t, b, run = _bars_and_trades(tmp_path, planted)
    c = card.build(t, bars_path=b, capital=1e4, lab=tmp_path)
    want = lens.lens_stats(run)["amb"]
    assert want == sum(planted)
    assert c["same_bar"]["count"] == want and c["same_bar"]["share"] == pytest.approx(want / len(planted), abs=1e-12)
    assert c["same_bar"]["text"].startswith(f"assumed fills: {want / len(planted) * 100:.1f}% ({want} trades")


def test_none_shows_no_row(tmp_path):
    t, b, run = _bars_and_trades(tmp_path, [False, False, False])
    assert lens.lens_stats(run)["amb"] == 0
    assert "same_bar" not in card.build(t, bars_path=b, capital=1e4, lab=tmp_path)


def test_no_levels_no_row(tmp_path):
    t, b, _ = _bars_and_trades(tmp_path, [True, True], levels=False)
    assert "same_bar" not in card.build(t, bars_path=b, capital=1e4, lab=tmp_path)


def test_the_same_bar_vector_equals_lens_ref():
    v = json.loads((ROOT / "vectors" / "lens" / "same-bar.json").read_text())["input"]
    n = len(v["high"])
    lens_bars = [{"time": i, "close": (v["high"][i] + v["low"][i]) / 2, "high": v["high"][i], "low": v["low"][i],
                  "equity": 1.0, "position_size": 0.0}
                 for i in range(n)]
    for e, s, t in zip(v["exit_bars"], v["stops"], v["targets"]):
        lens_bars[e - 1]["levels"] = [[s, t]]
    trades = [{"entry_time": e - 1, "exit_time": e, "entry_price": 1.0, "size": 1, "profit": 0.0, "exit_bar": e}
              for e in v["exit_bars"]]
    run = {"initial_capital": 1.0, "pointvalue": 1.0, "bars": lens_bars, "trades": trades, "settings": {}}
    assert lens.lens_stats(run)["amb"] == vectors.compute("same_bar", v)["amb"] > 0
