# SPDX-License-Identifier: MIT
"""The court's block length follows the hold.

b = max(1 week, the frozen rule's maximum hold, or else the 95th-percentile in-sample hold), rounded up to whole weeks
and fixed at freeze. Weekly rows are summed into b-week blocks (a trade counts in the block it closed in), every
statistic uses those blocks, and with b = 1 every result is byte-identical to the shipped court fixtures. More than 5%
of forward trades held longer than b keeps the record from "holding up", with a caveat. Synthetic data only.
The type-I gate itself (5-, 10- and 20-day holds) is tests/gen/test_court_heavy_tails.py."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from helpers import same_result
from quantwright import card, court, courtintake, fillscourt, freeze, records, vectors
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "kx"))
from frozen_rule import UNIT  # noqa: E402
from test_kx_rule_vs_you import freeze_it, make_bars, planted  # noqa: E402


# ---------- b ----------

def test_b_is_the_max_hold_or_else_the_p95_hold_in_whole_weeks_at_least_one():
    assert court.block_length() == 1 and court.block_length(holds=[]) == 1
    assert court.block_length(holds=[0.04, 1, 3]) == 1                       # intraday and short holds: the floor
    assert court.block_length(max_hold=7) == 1 and court.block_length(max_hold=7.01) == 2
    assert court.block_length(max_hold=14) == 2 and court.block_length(max_hold=28) == 4
    for sessions, b in ((5, 1), (6, 2), (10, 2), (20, 4)):                     # holds counted in sessions, 5 a week
        assert court.block_length(max_hold=sessions, days_per_week=5) == b
    assert court.hold_pctl([2] * 95 + [40] * 5) == 2                          # nearest rank: the 95th of 100
    assert court.hold_pctl([2] * 94 + [40] * 6) == 40
    assert court.block_length(holds=[2] * 94 + [40] * 6) == 6
    assert court.block_length(max_hold=3, holds=[30] * 10) == 1               # the rule's maximum hold wins


def test_weeks_sum_into_b_week_blocks_on_one_fixed_grid():
    weekly = [{"week": "2000-W01", "y": 1.0, "k": 1}, {"week": "2000-W02", "y": 2.0, "k": 2},
              {"week": "2000-W04", "y": 4.0, "k": 4}, {"week": "2000-W05", "y": 5.0, "k": 5}]
    assert court.aggregate(weekly, 1) == weekly
    assert court.aggregate(weekly, 2) == [{"week": "2000-W02", "y": 3.0, "k": 3}, {"week": "2000-W04", "y": 4.0, "k": 4},
                                          {"week": "2000-W06", "y": 5.0, "k": 5}]
    assert court.aggregate(weekly, 4) == [{"week": "2000-W04", "y": 7.0, "k": 7}, {"week": "2000-W08", "y": 5.0, "k": 5}]
    z = [dict(w, b=0.5 * w["k"]) for w in weekly]
    assert [x["b"] for x in court.aggregate(z, 4)] == [3.5, 2.5]
    # across year ends (53-week years included) every block is b consecutive ISO weeks and closes on its last one
    monday = dt.date(2019, 12, 30)
    labels = [court.iso_week((monday + dt.timedelta(weeks=i)).isoformat()) for i in range(400)]
    for b in (2, 3, 4):
        groups: dict[int, list[str]] = {}
        for w in labels:
            groups.setdefault(court.block_index(w, b), []).append(w)
        inner = sorted(groups)[1:-1]
        assert inner == list(range(inner[0], inner[-1] + 1))
        assert all(len(groups[i]) == b and court.closing_week(groups[i][0], b) == groups[i][-1] for i in inner)


# ---------- b = 1: byte-identical to today ----------

def _ledger(inp: dict, b: int) -> dict:
    try:
        f = court.freeze(inp["x_blocks"], inp["z_blocks"], inp["trading_days"], inp["n_eff"],
                         inp.get("unpriced", False), block_weeks=b)
    except Refused as e:
        return {"refused": e.text}
    stored = dict(f, block_weeks=b)                        # a freeze that carries b = 1 explicitly
    rows = court.ledger(stored, inp["freeze_id"], inp["weeks"])
    return {"frozen": f, "rows": rows,
            "lines": [court.line(stored, r, inp["since"], w.get("days")) for r, w in zip(rows, inp["weeks"])]}


def test_one_week_blocks_are_byte_identical_on_every_shipped_court_fixture():
    files = sorted(p for p in (ROOT / "vectors/court").glob("*.json") if not p.name.startswith("freeze-b")) \
        + [ROOT / "vectors/court-intake/intake.json"]                 # freeze-b*: b > 1 by design
    assert len(files) == 31
    for p in files:
        v = json.loads(p.read_text(encoding="utf-8"))
        inp = v["input"]
        if v["statistic"] == "court_ledger":
            got = _ledger(inp, 1)
        elif v["statistic"] == "court_intake":
            got = courtintake.vector(dict(inp, scenarios=[dict(s, row=dict(s["row"], block_weeks=1))
                                                          for s in inp["scenarios"]]))
        else:
            got = vectors.compute(v["statistic"], inp)
        got = {k: got[k] for k in v["expected"]}
        assert same_result(json.dumps(got, sort_keys=True), json.dumps(v["expected"], sort_keys=True)), p.name


# ---------- b > 1: the freeze, the ledger and the intake use b-week blocks ----------

def _backtest(seed=24001, weeks=120, mean=0.3):
    return vectors._bt(vectors._court_weeks(np.random.default_rng(seed), weeks, 2.0, mean, 1.2))


def test_freeze_sums_backtest_weeks_into_blocks_stores_b_and_is_slower():
    xb, zb = _backtest()
    f1, f4 = court.freeze(xb, zb, 600, 5), court.freeze(xb, zb, 600, 5, block_weeks=4)
    assert "block_weeks" not in f1 and f4["block_weeks"] == 4
    n, m, s2, q = court.spread(court.aggregate(xb, 4))
    assert (f4["n_bt"], f4["B_bt"], f4["s2_bt"], f4["q_bt"]) == (n, len(court.aggregate(xb, 4)), s2, q)
    assert f4["n_bt"] == f1["n_bt"] and abs(f4["m_bt"] - f1["m_bt"]) < 1e-12 and f4["B_bt"] < f1["B_bt"] / 3
    assert f4["s2z_bt"] == court.spread(court.aggregate(zb, 4))[2]
    assert f1["day_one"] is None and f4["day_one"] is None and f4["N0"] > f1["N0"]   # the slower verdict
    # the five-week floor counts blocks: 16 weeks are 4 or 5 blocks of 4 weeks, never 16
    xs, zs = _backtest(24002, weeks=12)
    f = court.freeze(xs, zs, 60, 1, block_weeks=4)
    assert f["day_one"] == "too_few" and f"{f['B_bt']} blocks of 4 weeks, and a verdict needs at least 30 trades in 5 blocks." in court.day_one_text(f)
    assert court.freeze(xs, zs, 60, 1)["day_one"] != "too_few"


def test_the_ledger_moves_only_when_a_block_closes_and_equals_the_block_sums():
    xb, zb = _backtest()
    f = court.freeze(xb, zb, 600, 5, block_weeks=4)
    fwd = vectors._court_weeks(np.random.default_rng(24003), 60, 2.0, 0.6, 1.2, start="2029-01-01")
    rows = court.ledger(f, "fz-b4", fwd)
    acc, n = court.new_acc(), 0
    xs = court.aggregate([{"week": w["week"], "y": w["x_y"], "k": w["x_k"]} for w in fwd], 4)
    zs = court.aggregate([{"week": w["week"], "y": w["z_y"], "k": w["z_k"]} for w in fwd], 4)
    want = {}
    for x, z in zip(xs, zs):
        acc = court.settle_week(f, acc, x["week"], x["y"], x["k"], z["y"], z["k"])
        want[x["week"]] = (court.state(f, acc), acc["x"]["sk"])
    for w, r in zip(fwd, rows):
        assert set(r) == set(court.ROW_FIELDS)
        if w["week"] == court.closing_week(w["week"], 4):
            (st, qual, more), n = want[w["week"]]
            assert (r["state"], r["qualifier"], r["n_more"], r["n"]) == (st, qual, more, n)
        else:
            assert r["n"] == n                                 # inside an open block nothing moves
    assert {r["state"] for r in rows} >= {"too_early", "holding_up"}
    assert rows[-1]["n"] < sum(w["x_k"] for w in fwd) or fwd[-1]["week"] == court.closing_week(fwd[-1]["week"], 4)


def _row(b=None):
    v = json.loads((ROOT / "vectors/court-intake/intake.json").read_text())
    row = dict(v["input"]["scenarios"][0]["row"])
    if b:
        row["block_weeks"] = b
    return row, v["input"]["scenarios"][0]["first_at"]


def _stream(seed, mean, n=150):
    fwd = vectors._court_weeks(np.random.default_rng(seed), n, 2.0, mean, 1.0, start="2029-01-01")
    return [{"iso_week": w["week"], "net_sum": w["x_y"], "k": w["x_k"], "baseline_sum": w["z_y"], "late": False}
            for w in fwd]


def _now(weeks):
    return (dt.date(2029, 1, 1) + dt.timedelta(days=7 * weeks)).isoformat() + "T00:00:01Z"


def test_the_intake_counts_settled_b_week_blocks_only():
    row, first = _row(4)
    ws = _stream(42402, 0.6, n=30)
    blocks = court.aggregate([{"week": w["iso_week"], "y": w["net_sum"], "k": w["k"]} for w in ws], 4)
    settled = [b for b in blocks if courtintake.settled_at(b["week"]) <= courtintake._utc(_now(30))]
    assert len(settled) < len(blocks)                          # the last block is still open at week 30
    r = courtintake.intake_state(row, ws, first, _now(30))
    assert r["n"] == sum(b["k"] for b in settled) < sum(w["k"] for w in ws)
    assert r["line"].endswith(court.BLOCK_TEXT.format(b=4) + f" ({courtintake.WORDS})")
    one = courtintake.intake_state(_row()[0], ws, first, _now(30))
    assert one["n"] == sum(w["k"] for w in ws) and "-week blocks" not in one["line"]


# ---------- long holds: more than 5% held longer than b, no "holding up" ----------

def test_more_than_5pct_long_holds_cap_holding_up_with_a_caveat():
    row, first = _row()
    ws = _stream(42402, 0.6)
    r = courtintake.intake_state(row, ws, first, _now(150))
    assert r["state"] == "holding_up"
    n = r["n"]
    at_5pct = [dict(ws[0], long_holds=n // 20)] + ws[1:]
    r = courtintake.intake_state(row, at_5pct, first, _now(150))
    assert r["state"] == "holding_up" and "held longer" not in r["line"]
    over = [dict(ws[0], long_holds=n // 20 + 1)] + ws[1:]
    r = courtintake.intake_state(row, over, first, _now(150))
    assert r["state"] == "too_early" and r["qualifier"] is False and r["n_more"] >= 1 and not r["capped_by_gaps"]
    assert court.long_hold_text(n // 20 + 1, n, 1) in r["line"]
    assert f"{n // 20 + 1} of {n} trades since the freeze were held longer than 1 week;" in r["line"]


def test_long_holds_never_block_a_negative_state():
    row, first = _row()
    ws = [dict(w, long_holds=w["k"]) for w in _stream(42409, 0.0)]           # every trade held long
    r = courtintake.intake_state(row, ws, first, _now(150))
    assert r["state"] == "looks_like_luck" and "held longer than 1 week" in r["line"]


def test_the_ledger_applies_the_same_cap():
    xb, zb = _backtest()
    f = court.freeze(xb, zb, 600, 5)
    fwd = vectors._court_weeks(np.random.default_rng(24003), 150, 2.0, 0.6, 1.2, start="2029-01-01")
    assert court.ledger(f, "fz", fwd)[-1]["state"] == "holding_up"
    long = [dict(w, x_long=w["x_k"] // 5) for w in fwd]                     # about 20% held long
    rows = court.ledger(f, "fz", long)
    assert {r["state"] for r in rows} == {"too_early"}
    n_long = sum(w["x_long"] for w in long)
    assert "held longer than 1 week" in court.line(f, rows[-1], "2029-01-01", long_holds=n_long)


# ---------- the rule freeze, the fills court and the card carry b ----------

def test_the_rule_freeze_stores_b_and_how_it_was_chosen(tmp_path):
    (tmp_path / ".quant").mkdir()
    rec = freeze.freeze_rule("ma_cross", {}, 3, tmp_path, holds_days=[3] * 90 + [20] * 10)
    assert (rec["block_weeks"], rec["block_basis"]) == (3, "p95_hold")
    rec = freeze.freeze_rule("ma_cross", {}, 3, tmp_path, holds_days=[30] * 9, max_hold_days=10)
    assert (rec["block_weeks"], rec["block_basis"]) == (2, "max_hold")
    rec = freeze.freeze_rule("ma_cross", {}, 3, tmp_path)
    assert (rec["block_weeks"], rec["block_basis"]) == (1, "no holds given")
    assert freeze.find(rec["freeze_id"], tmp_path)["block_weeks"] == 1


def test_the_fills_court_counts_your_long_holds_by_close_week(tmp_path):
    bars = make_bars()
    _, trades, _, _ = planted(bars)
    rec = {**freeze_it(tmp_path), **UNIT}
    older = {k: v for k, v in rec.items() if k not in ("block_weeks", "block_basis")}   # a freeze from before block lengths
    base = fillscourt.ruleVsYou({**older, "bars": bars}, {"trades": trades})
    assert base["block_weeks"] == 1
    t = [dict(x) for x in trades]
    i = next(j for j, x in enumerate(t) if (dt.date.fromisoformat(x["closeTime"][:10])
                                            - dt.date.fromisoformat(x["openTime"][:10])).days <= 7)
    t[i]["openTime"] = str(np.datetime64(t[i]["closeTime"][:10]) - np.timedelta64(30, "D")) + t[i]["openTime"][10:]
    week = court.iso_week(t[i]["closeTime"][:10])
    got = fillscourt.ruleVsYou({**older, "bars": bars}, {"trades": t})
    assert got["long_holds"].get(week, 0) == base["long_holds"].get(week, 0) + 1
    five = fillscourt.ruleVsYou({**older, "block_weeks": 5, "bars": bars}, {"trades": t})
    assert five["long_holds"].get(week, 0) == 0 and five["block_weeks"] == 5                   # 30 days < 5 weeks
    res = fillscourt.weekly_bodies("fz", {**older, "bars": bars}, {"trades": t}, b"x")
    assert all(tuple(b) == courtintake.FIELDS for b in res["bodies"])                   # the intake fields only
    n = sum(b["k"] for b in res["bodies"])
    n_long = sum(res["long_holds"].values())
    assert n_long * 20 > n and court.long_hold_text(n_long, n, 1) in fillscourt.summary(res)


def _card_trades(path: Path, hold_days: int) -> Path:
    rng = np.random.default_rng(24005)
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"]
    for d in np.busday_offset("2023-01-02", np.arange(220), roll="forward"):
        x = d + np.timedelta64(hold_days, "D")
        lines.append(f"{d}T15:00:00,{x}T16:00:00,long,1,100,{100 + rng.normal(0.05, 1):.4f},SIMSTOCK")
    path.write_text("\n".join(lines) + "\n")
    return path


def test_the_card_states_b_and_its_chart_uses_b_week_blocks(tmp_path):
    p = _card_trades(tmp_path / "t.csv", 20)
    records.record("v0", "s", trades=p, capital=10000, mode=3, lab=tmp_path)
    c = card.from_record("latest", lab=tmp_path)
    assert c["court_block"] == {"weeks": 3, "text": court.BLOCK_TEXT.format(b=3)}
    rows = p.read_text().splitlines()[1:]
    px = [float(r.split(",")[5]) - 100 for r in rows]
    sd = float(np.std(px, ddof=1))
    bl = court.aggregate(court.blocks(zip((r.split(",")[1][:10] for r in rows), (x / sd for x in px))), 3)
    _, _, s2, q = court.spread(bl)
    tn = c["series"]["trades_needed"]
    assert tn["y"] == [court.trades_needed(d, s2, q, court.rho(d, s2), 80, "end") for d in tn["x"]]
    short = _card_trades(tmp_path / "s.csv", 0)
    c1 = card.build(short, capital=10000, mode=3, lab=tmp_path)
    assert c1["court_block"]["weeks"] == 1


# ---------- qwk rule-freeze: --max-hold-days, --trades and the no-holds line ----------
# rule-freeze makes the server's freeze, so these run against a stubbed server (tests/crtk) with the
# run's inputs; b is still fixed by the kit before anything is sent.

def _freeze_cli(tmp_path, *extra, sessions=20):
    import io
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "crtk"))
    from crtk_fixtures import Server, freeze_args
    from quantwright import cli
    (tmp_path / ".quant").mkdir(exist_ok=True)
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["rule-freeze", "--lab", str(tmp_path), *freeze_args(tmp_path, sessions=sessions), *extra],
                    cli.Deps(out=out, err=err, court_server=Server()))
    return code, out.getvalue()


def test_rule_freeze_takes_b_from_the_trades_holds(tmp_path):
    code, out = _freeze_cli(tmp_path, "--json")
    rec = json.loads(out)
    assert code == 0 and (rec["block_weeks"], rec["block_basis"], rec["block_note"]) == (4, "p95_hold", None)
    assert freeze.find(rec["freeze_id"], tmp_path)["block_weeks"] == 4


def test_rule_freeze_max_hold_days_wins_over_the_trades(tmp_path):
    code, out = _freeze_cli(tmp_path, "--max-hold-days", "10", "--json")
    rec = json.loads(out)
    assert code == 0 and (rec["block_weeks"], rec["block_basis"]) == (2, "max_hold")


def test_rule_freeze_with_no_holds_says_so_and_uses_one_week(tmp_path):
    """The CLI now always has the trades (the server freeze needs them), so "no holds given" is the library's case."""
    assert freeze.NO_HOLDS_LINE == ("No holds given, so the forward check uses 1-week blocks. If trades are held longer "
                                    "than a week, freeze again with --trades or --max-hold-days.")
    rec = freeze.freeze_rule("ma_cross", {}, 3, tmp_path)
    assert (rec["block_weeks"], rec["block_basis"]) == (1, "no holds given")


def test_rule_freeze_refuses_b_above_26_weeks_with_the_servers_line_and_freezes_nothing(tmp_path):
    """The kit caps b as the server does. 26 weeks (182 days) freezes; 27 weeks is refused, word for
    word the server's line, and no freeze is logged. Red once: with the cap taken out, b = 27 was frozen."""
    assert court.BLOCK_TOO_LONG == ("These trades are held too long to be judged by the week: one block would need more than "
                                    "26 weeks. Nothing was frozen.")
    code, out = _freeze_cli(tmp_path, "--max-hold-days", "182", "--json")
    assert code == 0 and json.loads(out)["block_weeks"] == 26
    before = len(freeze.records(tmp_path))
    import io
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "crtk"))
    from crtk_fixtures import Server, freeze_args
    from quantwright import cli
    for extra, sessions in ((["--max-hold-days", "183"], 20), ([], 140)):
        out, err = io.StringIO(), io.StringIO()
        srv = Server()
        code = cli.main(["rule-freeze", "--lab", str(tmp_path), *freeze_args(tmp_path, sessions=sessions), *extra,
                         "--json"], cli.Deps(out=out, err=err, court_server=srv))
        assert code != 0 and out.getvalue() == "" and err.getvalue().strip() == court.BLOCK_TOO_LONG
        assert srv.calls == []
    with pytest.raises(Refused) as e:
        freeze.freeze_rule("ma_cross", {}, 3, tmp_path, holds_days=[200] * 30)
    assert e.value.text == court.BLOCK_TOO_LONG
    assert len(freeze.records(tmp_path)) == before
