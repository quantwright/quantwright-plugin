# SPDX-License-Identifier: MIT
"""A long, a winning short, a losing short and a short closed in parts through every command that turns a side and prices into money.
The files and the values worked out by hand are in side_signs.py."""
from __future__ import annotations

import io
import json
import sys

import numpy as np
import pytest
import side_signs as S

from quantwright import card, cli, courtfreeze, fillscourt, rulevsyou, tradelist
from quantwright.data import convert, verify
from quantwright.statement import debrief as D
from quantwright.statement import read
from quantwright.statement.check import analyse

near = lambda x: pytest.approx(x, rel=1e-9, abs=1e-9)  # noqa: E731


@pytest.fixture
def qwk(tmp_path):
    (tmp_path / ".quant").mkdir()

    def run(*argv):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main([str(a) for a in argv], cli.Deps(out=out, err=err, home=tmp_path))
        assert code == 0, out.getvalue() + err.getvalue()
        return json.loads(out.getvalue()) if out.getvalue().lstrip().startswith(("{", "[")) else out.getvalue()
    return run


def put(path, text):
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def files(tmp_path):
    return put(tmp_path / "trades.csv", S.trades_csv()), put(tmp_path / "bars.csv", S.bars_csv())


# ---- the readers ----

@pytest.mark.parametrize("name", S.READERS)
def test_each_reader(name):
    s = read(S.READERS[name]().encode())["statement"]
    t = s["trades"]
    assert [x["side"] for x in t] == ["buy", "sell", "sell", "sell"]
    assert [x["openPrice"] for x in t] == [20000, 20100, 20000, 20200]
    assert [x["closePrice"] for x in t] == S.AVERAGE_EXIT
    assert [x["profit"] for x in t] == S.NET and [x["lots"] for x in t] == [1, 1, 2, 2]
    assert [c["net"] for x in t for c in x["closes"]] == S.CLOSES
    c = analyse(s, {"balance": 50000, "daily": 5, "max": 10})
    assert (c["attempt"]["result"], c["worstDay"]["net"], c["drawdown"]["amount"]) == (S.STATEMENT["result"], S.STATEMENT["worst"], S.STATEMENT["drawdown"])
    assert D.worst_day_of(s) == S.STATEMENT["worst"] and D.drawdown_of(D.week_nets(s)) == -S.STATEMENT["drawdown"]


def test_the_planned_risk_of_a_metatrader_statement():
    c = analyse(read(S.metatrader().encode())["statement"], {"balance": 50000})
    p = c["size"]["planned"]
    assert (p["measured"], p["past"], p["unknown"]) == (4, 0, 0)
    assert p["money"] == {"median": 2000, "largest": max(S.PLANNED)}


def test_the_ibkr_trade_list(tmp_path, qwk):
    out = tmp_path / "list.csv"
    qwk("statement", put(tmp_path / "f.xml", S.flex()), "--json", "--trades-out", out)
    tr = card.read_trades(out)
    assert tr["side"].tolist() == [1, -1, -1, -1, -1] and tr["pnl"].tolist() == S.CLOSES


def test_tradingview_and_the_comparison_of_two_platforms(tmp_path, qwk):
    tv = put(tmp_path / "NASDAQ_AAA.csv", S.tradingview())
    mine = put(tmp_path / "mine.csv", S.trades_csv(symbol="AAA"))
    d = qwk("import", "tv-csv", tv, "--symbol", "NASDAQ:AAA", "--account", "personal", "--compare", mine)
    p = d["platform_backtest"]
    assert d["net"] == S.TOTAL / S.MULT and (p["matched"], p["only_on_tradingview"], p["only_in_yours"], p["pnl_difference_total"]) == (5, 0, 0, 0)


# ---- the commands that read a trade list ----

def test_card(files, qwk, tmp_path):
    t, b = files
    d = qwk("card", "--json", "--trades", t, "--bars", b, "--capital", S.CAPITAL, "--lab", tmp_path)
    assert d["series"]["equity"]["v"] == near([v / S.CAPITAL * 100 for v in S.EQUITY])
    assert d["metrics"]["max_dd"] == pytest.approx(S.DRAWDOWN, abs=1e-9) and d["metrics"]["strategy_return"] == near(S.TOTAL / S.CAPITAL)


def test_card_charges_borrow_to_shorts_and_financing_to_longs(files, qwk, tmp_path):
    t, b = files
    c = put(tmp_path / "costs.toml", "borrow = { rate_bp_per_year = 365 }\nfinancing = { rate_bp_per_year = 730, side = \"long\" }\n")
    d = qwk("card", "--json", "--trades", t, "--bars", b, "--capital", S.CAPITAL, "--costs", c, "--lab", tmp_path)
    assert d["metrics"]["strategy_return"] == near((S.TOTAL - S.CARRY_LONG - S.CARRY_SHORT) / S.CAPITAL)


def test_kelly(files, qwk, tmp_path):
    d = qwk("kelly", "--trades", files[0], "--kelly", "1", "--tries-declared", 1, "--lab", tmp_path)
    assert d["claim_c"] == near(sum(S.R) / 4) and d["rows"][0]["fraction_of_equity_per_1R"] == near(S.KELLY)


@pytest.mark.parametrize("target,passed", [(S.TOTAL, 10000), (8001, 0)])
def test_prop_replay(files, qwk, tmp_path, target, passed):
    """Every order of the trades ends at +4,800, so all pass there. The highest any can stand is 2,000 + 4,000 + 2,000 = 8,000."""
    d = qwk("risk-grid", "--trades", files[0], "--prop-drawdown", 5000, "--prop-target", target, "--prop-trailing", "static", "--lab", tmp_path)
    assert d["rows"][0]["passed"] == passed and d["rows"][0]["breached"] == 0


def test_mae(files, qwk, tmp_path):
    d = qwk("mae", "--trades", files[0], "--bars", files[1], "--lab", tmp_path)
    assert d["mae"] == S.MAE and d["mfe"] == S.MFE
    assert d["summary_r"]["mae"]["mean"] == near(S.MAE_R) and d["summary_r"]["mfe"]["mean"] == near(S.MFE_R)


def test_forward_check(files, qwk, tmp_path):
    """No contract is called AAA, so the net is in points times contracts. NQ has 20 dollars a point."""
    t = put(tmp_path / "aaa.csv", S.trades_csv(symbol="AAA"))
    d = qwk("forward-check", "run", "--trades", t, "--registered-at", "2026-10-01T00:00:00Z", "--lab", tmp_path)
    assert d["net_pnl"] == S.TOTAL / S.MULT and d["trades_after_registration"] == 4 and d["net_unit"] == "points"
    d = qwk("forward-check", "run", "--trades", files[0], "--registered-at", "2026-10-01T00:00:00Z", "--lab", tmp_path)
    assert d["net_pnl"] == S.TOTAL and d["net_unit"] == "money"


def test_erase(tmp_path, qwk):
    d = qwk("snooping", "erase", "--trades", put(tmp_path / "t.csv", S.trades_csv(3)), "--measure", "expectancy", "--json")
    assert d["trades"] == 12 and d["row"]["break_even_cost_bp"] == near(sum(S.RETURNS) / 4 * 1e4)


def test_robustness_rows(tmp_path, qwk):
    from quantwright import robustness
    qwk("record", "--label", "x", "--trades", put(tmp_path / "t.csv", S.trades_csv(3)), "--bars", put(tmp_path / "b.csv", S.bars_csv(3)), "--lab", tmp_path)
    d = qwk("robustness", "rows", "latest", "--measure", "expectancy", "--json", "--lab", tmp_path)
    late = {r["variant"]: r for r in d["rows"]}["delayed_entry"]
    assert d["base"] == near(sum(S.RETURNS) / 4) and late["value"] == near(sum(S.LATE) / 4) and late["trades"] == 12
    assert d["monte_carlo"]["iid"]["p50"][-1] == pytest.approx(sum(S.RETURNS) * 3 * 100, abs=0.25)  # 4.03 %, resampled
    o, c = (np.array([b[k] for b in S.OHLC], dtype=float) for k in (0, 3))
    assert robustness._baseline_return(o, c, 4, [(3, 1.0)], -1.0, 0.0) == near(S.RANDOM_SHORT)


def test_a_trade_lists_multiplier_is_read_with_its_sides(tmp_path):
    text = S.trades_csv(risk=False).splitlines()
    pnl = [S.money(s, q, p, x) for _, s, q, _, p, _, x, _, _ in S.ROWS]
    f = put(tmp_path / "t.csv", "\n".join([text[0] + ",pnl", *(f"{a},{b}" for a, b in zip(text[1:], pnl))]) + "\n")
    r = verify.Report()
    verify._check_multiplier(r, "NQZ6", convert.read_trades_for_check(f), None)
    assert r.refusals == [] and r.derived["multiplier"] == S.MULT


def test_costs_from_fills(tmp_path, qwk):
    """A sell filled a tick under the price asked cost a tick, a buy filled a tick over cost one: both +1."""
    rows = "".join(f"2026-10-{5 + i % 20:02d}T15:00:00Z,NQZ6,{s},1,{p},20000,2\n" for i in range(40) for s, p in (("buy", 20000.25), ("sell", 19999.75)))
    out = tmp_path / "c.toml"
    qwk("costs", "from-fills", put(tmp_path / "f.csv", "time,symbol,side,qty,fill_price,intended_price,commission\n" + rows), "--out", out)
    text = out.read_text()
    assert "NQ buy: 1 ticks" in text and "NQ sell: 1 ticks" in text and "slippage = { value = 1," in text


# ---- the freeze and the court ----

def test_freeze_statistics(tmp_path):
    n = 40
    t, b = put(tmp_path / "t.csv", S.trades_csv(n, whole=True)), put(tmp_path / "b.csv", S.bars_csv(n))
    tr = card.read_trades(t)
    made = courtfreeze._freeze_trades(tr, card.net_pnl(tr, None, None, S.MULT), S.MULT)
    assert [x["ret"] for x in made[:4]] == near(S.RETURNS) and [x["cost"] for x in made[:4]] == pytest.approx([0] * 4, abs=1e-12)
    f = courtfreeze.stats_from_files(t, b, "fz-000000000000", 1, 1)
    assert f["unit_mode"] == "R" and f["stats"]["n_bt"] == 4 * n and f["stats"]["m_bt"] == near(sum(S.R) / 4)
    bars = {k: [float(x[i]) for x in S.OHLC] for i, k in enumerate(("open", "high", "low", "close"))}
    short = {"side": -1.0, "risk": None, "cost": 0.0}
    assert courtfreeze.random_entry_x(bars, 4, 3, short, "SU", 1.0) == near(S.RANDOM_SHORT)
    assert courtfreeze.random_entry_x(bars, 12, 3, {**short, "risk": 0.005}, "R", None) == near(S.RANDOM_SHORT_STOPPED_R)


def court_inputs():
    """A rule that never signals (flat bars), so each trade is an extra one and counts in full."""
    days = np.array([np.datetime64(d) for d in S.weekdays(16)])
    flat = np.full(16, 20000.0)
    rec = {"freeze_id": "fz-x", "data_mode": 3, "rule": {"family": "ma_cross", "params": {"fast": 2, "slow": 3, "r_pct": 1.0, "qty": 1}}}
    return rec, {"session_date": days, "open": flat, "high": flat, "low": flat, "close": flat, "volume": np.ones(16)}


@pytest.mark.parametrize("name", S.READERS)
def test_the_weekly_sums_for_the_court(name):
    rec, bars = court_inputs()
    weeks = {w["iso_week"]: w for w in fillscourt.ruleVsYou({**rec, "bars": bars}, read(S.READERS[name]().encode()))["weeks"]}
    for k, want in S.COURT.items():
        assert weeks[k]["net_sum"] == near(want) and weeks[k]["baseline_sum"] == near(want) and (weeks[k]["k"], weeks[k]["extra"]) == (1, 1), k


def test_rule_vs_you_never_pairs_a_short_with_a_long_rule():
    rec, bars = court_inputs()
    bars["close"] = np.array([x[3] for x in S.OHLC], dtype=float)
    users, _, pairs, _, extra, _ = rulevsyou.match(rec, bars, read(S.ninjatrader().encode())["statement"]["trades"])
    assert all(u["side"] == "buy" for _, u in pairs) and [u["side"] for u in extra if u["side"] == "sell"] == ["sell"] * 3


def test_the_words_for_a_side():
    assert tradelist.sides(["short", "sell", "sld", "-1", "sell short", "sto"]).tolist() == [-1] * 6
    assert tradelist.sides(["long", "buy", "bot", "1", "bto"]).tolist() == [1] * 5


# ---- a short that breaks a prop rule and one that reaches the target ----

@pytest.mark.parametrize("case", S.ALONE)
def test_a_short_that_fails_and_one_that_passes_a_prop_account(case, qwk, tmp_path):
    """`qwk prop-rules-sim` takes days of money, not trades: they come from the statement reader here. `qwk risk-grid` reads the trades."""
    p, x, net, ends = S.ALONE[case]
    s = read(S.alone(p, x).encode())["statement"]
    days = [[c["net"] for c in t["closes"]] for t in s["trades"]]
    assert days == [[net]]
    r = qwk("prop-rules-sim", put(tmp_path / "days.json", json.dumps({"profile": S.ACCOUNT, "days": days})), "--json")["result"]
    assert (r["passReason"], r["passed"], r["terminalPnL"]) == (ends, net > 0, net)
    assert [v["delta"] for v in r["violations"]] == ([] if net > 0 else [504])
    reached = analyse(s, {"balance": 50000, "daily": 5, "max": 10, "target": 5})["reached"]
    assert (reached["daily"], reached["target"]) == ((None, "2026-10-05") if net > 0 else ("2026-10-05", None))
    d = qwk("risk-grid", "--trades", put(tmp_path / "t.csv", S.alone_list(p, x)), "--prop-drawdown", 2500, "--prop-target", 2500,
            "--prop-trailing", "static", "--lab", tmp_path)["rows"][0]
    assert (d["passed"], d["breached"]) == ((10000, 0) if net > 0 else (0, 10000))


# ---- validate, leak-probe, session-align ----

@pytest.mark.parametrize("method", [("walk-forward", "--windows", 1), ("purged-cv", "--folds", 2, "--purge-days", 1, "--embargo-days", 1)], ids=lambda m: m[0])
def test_validate_chooses_the_shorts_that_made_money(method, qwk, tmp_path):
    for name in ("win", "lose"):
        qwk("record", "--label", name, "--trades", put(tmp_path / f"{name}.csv", S.shorts(name == "win")), "--capital", 10 * S.CAPITAL, "--lab", tmp_path)
    d = qwk("validate", "--method", *method, "--lab", tmp_path)
    assert set(d["chosen"]) == {"win"}
    assert all(x > 0 for k in ("in_sample", "out_of_sample", "train_sharpe", "test_sharpe") for x in d.get(k, []))


RUNNER = """import csv, sys
rows = [r for r in csv.reader(open(sys.argv[2]))][1:]
n = len(list(csv.reader(open(sys.argv[1])))) - 1
out = csv.writer(open(sys.argv[3], "w", newline=""))
out.writerow("entry_ts exit_ts side qty entry_price exit_price".split())
for i, j, side, *rest in rows:
    if int(i) < n:
        done = int(j) < n
        if int(i) == n - 1 and sys.argv[4] == "peeks":  # it needs the next bar to know its side
            side = {"long": "short", "short": "long"}[side]
        out.writerow([rest[0], rest[1] if done else "", side, rest[2], rest[3], rest[4] if done else ""])
"""


@pytest.mark.parametrize("how, code, said", [("honest", 0, (0, 0)), ("peeks", 1, (4, 4))])
def test_leak_probe_names_the_side_that_changed(how, code, said, tmp_path):
    """It compares when and on which side a runner enters, never money. The runner that peeks takes the other side while it can't see the
    next bar: at the cut on each of the four entries one side is only there with the later bars, the other only without them."""
    day = S.weekdays(16)
    plan = put(tmp_path / "plan.csv", "i,j,side,entry,exit,qty,in,out\n" + "".join(
        f"{i},{j},{s},{day[i]},{day[j]},{q},{p},{x}\n" for _, s, q, i, p, j, x, _, _ in S.ROWS))
    out = io.StringIO()
    got = cli.main(["leak-probe", "--bars", str(put(tmp_path / "bars.csv", S.bars_csv())), "--", sys.executable,
                    str(put(tmp_path / "runner.py", RUNNER)), "{bars}", str(plan), "{trades}", how], cli.Deps(out=out, err=out, home=tmp_path))
    text = out.getvalue()
    assert got == code and (text.count("short entry"), text.count("long entry")) == said, text
    if how == "peeks":
        for k, i in enumerate((0, 4, 8, 12)):
            is_, was_not = ("long", "short") if k == 0 else ("short", "long")
            assert f"{is_} entry {day[i]} only with the later bars; {was_not} entry {day[i]} only without them" in text


# `qwk session-align` reads a file of bars and its clock: it takes no trades, so there is no side to get wrong.


# ---- stops that move ----

def shorts_of(rule, prices):
    """The code qwk writes for a typed rule, run by the engine it is written for: its trades on `prices`."""
    engine = pytest.importorskip("backtesting")
    import pandas as pd
    from quantwright import typedcode, typedrule
    assert typedrule.validate(rule) == []
    space: dict = {}
    exec(typedcode.generate_code(rule), space)  # noqa: S102 - our own generated code
    before = (1000, 1001, 998, 999)  # the engine first asks the rule on its second bar, so each bar of `prices` is one later there
    bars = pd.DataFrame([(*b, 1) for b in (before, *prices)], columns=["Open", "High", "Low", "Close", "Volume"],
                        index=pd.DatetimeIndex(S.weekdays(len(prices) + 1)))
    return engine.Backtest(bars, space["TypedRule"], cash=10_000).run()["_trades"].to_dict("records")


def number(v):
    return {"t": "float", "v": v}


def short_at_1000(when, **more):
    """Sell when `when` equals 1,000, half the account, the stop 50 above that close."""
    return {"schema": "qw.rule/1", "meta": {"name": "short"}, "costs": {"mode": "stated", "commission": number("0"), "slippage": number("0")},
            "params": {"level": number("1000"), "wide": number("50"), **more.pop("params", {})}, "indicators": more.pop("indicators", {}),
            "rules": {"side": "short", **more, "short_entry": {
                "brackets": "on_order", "size": {"lit": number("0.5")}, "stop": {"add": [{"src": "close"}, {"param": "wide"}]},
                "when": {"eq": [when, {"param": "level"}]}}}}


@pytest.mark.parametrize("manage, prices, want", [({"trail": {"distance": {"param": "far"}}}, S.TRAIL, S.TRAIL_OUT),
                                                  ({"breakeven": {"trigger": {"param": "far"}}}, S.BREAK_EVEN, S.BREAK_EVEN_OUT)], ids=["trailing", "break-even"])
def test_a_shorts_stop_only_moves_down(manage, prices, want):
    rule = short_at_1000({"ind": "last"}, manage=manage, params={"far": number("20" if "trail" in manage else "15")},
                         indicators={"last": {"fn": "sma", "args": {"src": {"src": "close"}, "len": {"lit": {"t": "int", "v": "1"}}}}})
    [t] = shorts_of(rule, prices)
    assert t["Size"] < 0 and t["EntryBar"] - 1 == 1 and (t["EntryPrice"], t["ExitPrice"], t["ExitBar"] - 1) == want


def test_a_short_rule_without_an_indicator_is_stopped_50_above():
    """Sold at the open of bar 1, 998, after a close of 1,000: the stop is 1,050. Bar 2 stays under it, bar 3 opens at 1,040 and trades to
    1,055: bought back at 1,050."""
    rule = short_at_1000({"src": "close"})
    [t] = shorts_of(rule, [(1000, 1005, 995, 1000), (998, 1010, 990, 1005), (1006, 1049, 1001, 1041), (1040, 1055, 1035, 1052), (1050, 1052, 1046, 1048)])
    assert t["Size"] < 0 and (t["EntryBar"] - 1, t["EntryPrice"], t["ExitBar"] - 1, t["ExitPrice"]) == (1, 998, 3, 1050)
