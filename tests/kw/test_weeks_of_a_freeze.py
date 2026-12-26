# SPDX-License-Identifier: MIT
"""The weeks after a freeze measure what the freeze measured: the same unit, and each trade against its matched random entries.
Made-up markets only; nothing is sent."""
from __future__ import annotations

import datetime as dt
import random

import numpy as np
import pytest
from frozen_rule import frozen

from quantwright import card, court, courtfreeze, courtintake, fillscourt
from quantwright.util import Refused

CUT = dt.date(2025, 1, 6)  # a Monday: the backtest is everything before it


def market(tmp_path, seed: int, edge_ends: bool):
    """Daily bars whose moves tend to go on (that is the edge), and the trades of "follow yesterday's move for a day" on them."""
    rnd, p, move, rows, d = random.Random(seed), 100.0, 0.0, [], dt.date(2021, 1, 1)
    while d <= dt.date(2026, 6, 26):
        if d.weekday() < 5:
            go_on = 0.0 if edge_ends and d >= CUT else 0.55
            move = go_on * move + (rnd.random() - 0.5) * 0.02
            rows.append((d, p, max(p, p * (1 + move)), min(p, p * (1 + move)), p * (1 + move)))
            p *= 1 + move
        d += dt.timedelta(days=1)
    lines = {True: [], False: []}
    for i in range(2, len(rows) - 1):
        m = rows[i - 1][4] / rows[i - 2][4] - 1
        if abs(m) > 0.003:
            side, a, b = ("long" if m > 0 else "short"), rows[i][1], rows[i + 1][1]
            pnl = (1 if m > 0 else -1) * (b - a) - 0.0002 * a
            lines[rows[i + 1][0] < CUT].append(f"{rows[i][0]},{rows[i + 1][0]},{side},1,{a!r},{b!r},{pnl!r}")
    for name, of in (("old.csv", True), ("new.csv", False)):
        (tmp_path / name).write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl\n" + "\n".join(lines[of]) + "\n")

    def bars(rs):
        return {"session_date": np.array([r[0] for r in rs], dtype="datetime64[D]"),
                **{k: np.array([r[i] for r in rs]) for i, k in enumerate(("open", "high", "low", "close"), 1)}}
    return bars([r for r in rows if r[0] < CUT]), bars(rows)


def freeze_of(tmp_path, old):
    made = courtfreeze.stats_from_files(tmp_path / "old.csv", old_file(tmp_path, old), "fz-1", 3, 1)
    rec = frozen(tmp_path, "fz-1", unit_mode=made["unit_mode"], unit_ret=made["unit_ret"], n_bt=made["stats"]["n_bt"],
                 server_freeze_id="s-1")
    return made["stats"], {**rec, "frozen_at": "2025-01-03"}


def old_file(tmp_path, bars):
    p = tmp_path / "old-bars.csv"
    p.write_text("session_date,open,high,low,close,volume\n" + "".join(
        f"{d},{o!r},{h!r},{lo!r},{c!r},1\n" for d, o, h, lo, c in zip(bars["session_date"], *(bars[k].tolist() for k in ("open", "high", "low", "close")))))
    return p


def test_the_backtests_own_weeks_give_back_the_statistics_of_the_freeze(tmp_path):
    old, _ = market(tmp_path, 1, False)
    st, rec = freeze_of(tmp_path, old)
    trades = courtfreeze.trades_of(card.read_trades(tmp_path / "old.csv"), old)
    ws = courtfreeze.weekly_sums({**rec, "n_bt": 0}, trades, old).values()
    n, net, base = (sum(w[k] for w in ws) for k in ("k", "net_sum", "baseline_sum"))
    assert rec["unit_mode"] == "SU" and n == st["n_bt"]
    assert net / n == pytest.approx(st["m_bt"], abs=1e-9)  # the freeze's mean, in its own unit
    first = courtfreeze.Matched(old, "fz-1", "SU", rec["unit_ret"])
    x = [t["ret"] / rec["unit_ret"] for i, t in enumerate(trades) if first.of(i, t, 0.0)]  # the trades with matched random entries
    assert sum(x) - base == pytest.approx(len(x) * st["beta_bt"], abs=1e-9)


def verdict(tmp_path, seed, edge_ends):
    old, bars = market(tmp_path, seed, edge_ends)
    st, rec = freeze_of(tmp_path, old)
    res = fillscourt.weekly_bodies("s-1", {}, {}, b"x", diff=lambda *_: fillscourt.listWeeks(rec, tmp_path / "new.csv", bars, "2026-06-29"))
    now = "2026-06-29T00:00:00Z"
    assert [b["iso_week"] for b in res["bodies"]] == courtintake.expected_weeks("2025-01-03T12:00:00Z", now)  # every week, a quiet one too
    row = {**st, "c": court.claim(st["m_bt"], st["s2_bt"], st["n_bt"], 3), "n_eff": 3, "n_cap": round(st["r_bt"] * 504), "block_weeks": 1}
    return courtintake.intake_state(row, [{**b, "late": False} for b in res["bodies"]], "2025-01-03T12:00:00Z", now)["state"]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_rule_that_goes_on_working_holds_up_and_one_whose_edge_ended_does_not(tmp_path, seed):
    """Red before: the weeks held you minus the rule, which is nothing when you follow it, so no rule could ever hold up."""
    assert verdict(tmp_path, seed, False) == "holding_up"
    assert verdict(tmp_path, seed, True) == "looks_like_luck"


def test_only_trades_opened_after_the_freeze_count(tmp_path):
    old, bars = market(tmp_path, 1, False)
    _, rec = freeze_of(tmp_path, old)
    whole = fillscourt.listWeeks(rec, tmp_path / "new.csv", bars, "2026-06-29")
    text = (tmp_path / "old.csv").read_text() + "".join((tmp_path / "new.csv").read_text().splitlines(keepends=True)[1:])
    (tmp_path / "both.csv").write_text(text)
    both = fillscourt.listWeeks(rec, tmp_path / "both.csv", bars, "2026-06-29")
    assert both["weeks"] == whole["weeks"] and both["left_out"] > whole["left_out"]
    assert "opened before the forward weeks began: left out." in fillscourt.summary(
        fillscourt.weekly_bodies("s-1", {}, {}, b"x", diff=lambda *_: both))


def test_a_week_that_is_not_over_is_not_sent(tmp_path):
    old, bars = market(tmp_path, 1, False)
    _, rec = freeze_of(tmp_path, old)
    assert fillscourt.listWeeks(rec, tmp_path / "new.csv", bars, "2025-01-15")["weeks"][-1]["iso_week"] == "2025-W02"
    short = {k: v[: int((bars["session_date"] <= np.datetime64("2025-01-22")).sum())] for k, v in bars.items()}  # to a Wednesday
    assert fillscourt.listWeeks(rec, tmp_path / "new.csv", short, "2026-06-29")["weeks"][-1]["iso_week"] == "2025-W03"
    with pytest.raises(Refused, match="No whole week"):
        fillscourt.listWeeks(rec, tmp_path / "new.csv", bars, "2025-01-08")


def test_a_freeze_without_its_unit_is_refused(tmp_path):
    old, bars = market(tmp_path, 1, False)
    _, rec = freeze_of(tmp_path, old)
    with pytest.raises(Refused, match="Freeze the rule again"):
        fillscourt.listWeeks({k: v for k, v in rec.items() if k != "unit_mode"}, tmp_path / "new.csv", bars, "2026-06-29")
    with pytest.raises(Refused, match="frozen in R"):
        fillscourt.listWeeks({**rec, "unit_mode": "R"}, tmp_path / "new.csv", bars, "2026-06-29")
