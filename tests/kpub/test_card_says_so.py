# SPDX-License-Identifier: MIT
"""What a card says beside its figures: whose costs came off and how often, why there is no buy-and-hold, what the look-ahead check found on
these very trades, and the results a run leaves in results.json with nothing set. Made-up prices only."""
from __future__ import annotations

import csv
import io
import json
import os
import sys

import numpy as np
import pytest

from quantwright import cli, sim

RULE = """
import csv, json, sys
src, out, peek, slip = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4])
rows = list(csv.DictReader(open(src)))
o, c, d = [float(r["open"]) for r in rows], [float(r["close"]) for r in rows], [r["session_date"] for r in rows]
trades, i = [], 1
while i < len(c) - 1:
    if i + peek < len(c) and c[i + peek] > c[i + peek - 1] * 1.002:
        done = i + 3 < len(c)  # a trade still open when the bars end has no exit
        trades.append((d[i + 1], d[i + 3] if done else "", "long", 10, round(o[i + 1] * (1 + slip), 6), round(o[i + 3] * (1 - slip), 6) if done else ""))
        i += 3
    else:
        i += 1
with open(out, "w", newline="") as f:
    csv.writer(f).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *trades])
json.dump({"start": d[0], "end": d[-1], "net": 0.1, "hold": 0.05, "trades": len(trades), "tries": 3}, open("results.json", "w"))
"""
COSTS = 'commission = { value = 1, unit = "bp_notional" }\nslippage = { value = 5, unit = "bp_notional" }\n'


@pytest.fixture
def lab(tmp_path, monkeypatch):
    m = sim.market(20261125, 300, 0.0)
    with open(tmp_path / "bars.csv", "w", newline="") as f:
        csv.writer(f).writerows([("session_date", "open", "high", "low", "close", "volume"), *(
            (str(m["session_date"][k]), *(m[c][k] for c in ("open", "high", "low", "close", "volume"))) for k in range(300))])
    (tmp_path / "bt.py").write_text(RULE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def qwk(*argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main([str(a) for a in argv], cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def ran(peek=0, slip=0.0):
    code, out, err = qwk("run", "--study", "s", "--trades", "t.csv", "--bars", "bars.csv", "--capital", 10000, "--", sys.executable, "bt.py",
                         "bars.csv", "t.csv", peek, slip)
    assert code == 0, out + err
    return out


def card(*more):
    code, out, err = qwk("card", "--json", "latest", "--study", "s", "--capital", 10000, "--bars", "bars.csv", *more)
    assert code == 0, err
    return json.loads(out)


def probe(peek, *more):
    return qwk("leak-probe", "--bars", "bars.csv", *more, "--", sys.executable, "bt.py", "{bars}", "{trades}", peek, 0)


def costs_file(text=COSTS):
    os.makedirs(".quant", exist_ok=True)
    with open(".quant/costs.toml", "w") as f:
        f.write(text)


# ---------- costs ----------

def test_costs_that_came_off_once_are_said_and_the_flag_changes_nothing(lab):
    ran()
    before = card()["metrics"]["strategy_return"]
    costs_file()
    c, same = card(), card("--costs", ".quant/costs.toml")
    assert c["metrics"] == same["metrics"] and c["metrics"]["strategy_return"] < before
    assert "once" in c["costs_note"] and "costs_included = true" in c["costs_note"] and c["costs_note"] in c["report"]


def test_prices_that_already_carry_costs_are_noticed(lab):
    ran(slip=0.0005)
    costs_file()
    c = card()
    assert c["costs_note"].startswith("These costs look charged twice") and "about 5 bp worse" in c["costs_note"]
    costs_file(COSTS + "costs_included = true\n")
    c = card()
    assert "costs_note" not in c and "not checked" in c["assumptions"]["text"]


def test_a_commission_beside_slipped_prices_isnt_called_twice(lab):
    ran(slip=0.0005)
    costs_file('commission = { value = 1, unit = "bp_notional" }\n')
    assert "once" in card()["costs_note"]


def test_no_costs_file_or_zero_costs_need_no_note(lab):
    ran()
    assert "costs_note" not in card()
    costs_file('commission = { value = 0, unit = "bp_notional" }\n')
    assert "costs_note" not in card()


# ---------- look-ahead ----------

def test_a_found_look_ahead_takes_the_deflated_sharpe_away(lab):
    ran(peek=1)
    c = card()
    assert c["metrics"]["dsr"] is not None and "not checked on these trades" in c["look_ahead"]
    code, out, _ = probe(1)
    assert code == 1, out
    c = card()
    assert c["metrics"]["dsr"] is None and c["metrics"]["psr"] is None and "dsr_vs_n" not in c["series"]
    assert [x["code"] for x in c["cannot_judge"]] == ["leak_suspected"]
    assert any(line.startswith("Look-ahead found") for line in c["report"][:4])
    probe(1, "--cuts", 1)  # one cut can't take back what ten found
    assert card()["metrics"]["dsr"] is None


def test_the_repaired_rule_has_its_own_answer(lab):
    ran(peek=1)
    probe(1)
    ran(peek=0)
    assert card()["metrics"]["dsr"] is not None
    assert probe(0)[0] == 0
    c = card()
    assert "found no difference on these trades at 10 cuts" in c["look_ahead"] and c["metrics"]["dsr"] is not None


def test_a_trade_that_only_closed_differently_is_one_trade(lab):
    # the exit falls one bar earlier when it is the last bar but one: the same entry, two exits
    (lab / "bt.py").write_text(RULE.replace("d[i + 3] if", "d[i + 3 - (len(d) < 300 and i > len(d) - 7)] if"), encoding="utf-8")
    code, out, _ = probe(0)
    assert code == 1 and "closed differently" in out
    assert all(line.split(": ")[1].startswith("1 trade(s)") for line in out.splitlines() if line.startswith("Cut at")), out


@pytest.mark.parametrize("peek,places,code", [(1, 6, 1), (1, 2, 1), (0, 6, 0), (0, 2, 0)])
def test_an_entry_at_the_open_cant_know_the_rest_of_its_bar(lab, peek, places, code):
    (lab / "bt.py").write_text(RULE.replace("(1 + slip), 6)", f"(1 + slip), {places})"), encoding="utf-8")
    got, out, _ = probe(peek)
    assert got == code and ("only with that bar's own high, low and close" in out) is bool(code), out


def test_the_bar_as_it_stood_at_its_open():
    import pyarrow as pa
    from quantwright.leakprobe import _only_the_open
    t = pa.table({"session_date": ["a", "b", "c"], "open": [1.5, 2.5, 9.0], "high": [2, 4, 9], "low": [1, 2, 9], "close": [2, 5, 9], "adj_close": [1, 2, 9]})
    whole, last, later = _only_the_open(t, 1).to_pylist()
    assert [whole, later] == [t.to_pylist()[0], t.to_pylist()[2]]
    assert last["low"] < 2.5 < last["high"] and last["high"] - last["low"] < 0.0001  # a runner that skips a bar without a range still sees it
    assert (last["open"], last["close"], last["adj_close"]) == (2.5, 2.5, 1.0)
    named = _only_the_open(t.rename_columns(["Date", "Open", "High", "Low", "Close", "Adj Close"]), 1)
    assert named.column_names[1] == "Open" and named.to_pylist()[1]["Close"] == 2.5 and named.to_pylist()[1]["Adj Close"] == 1.0


# Buys today's open after an up day (or, peeking, on one), with a stop and a target half a percent away, read on the day's own high and low
BRACKET = """
import csv, sys
src, out, peek, drops, skips = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
b = [(r["session_date"], *(float(r[k]) for k in ("open", "high", "low", "close"))) for r in csv.DictReader(open(src))]
trades, into = [], None
for i in range(2, len(b)):
    d, o, h, l, c = b[i]
    if skips and h == l:
        continue
    up = c > o if peek else b[i - 1][4] > b[i - 2][4]
    if not into and up:
        into = (d, o)
    if into and l <= into[1] * 0.995:
        trades.append((into[0], d, "long", 1, into[1], into[1] * 0.995))
        into = None
    elif into and h >= into[1] * 1.005:
        trades.append((into[0], d, "long", 1, into[1], into[1] * 1.005))
        into = None
if into and not drops:
    trades.append((into[0], "", "long", 1, into[1], ""))
csv.writer(open(out, "w", newline="")).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *trades])
"""


@pytest.mark.parametrize("peek,drops,skips,code", [(0, 0, 0, 0), (0, 0, 1, 0), (0, 1, 0, 2), (0, 1, 1, 2), (1, 0, 0, 1), (1, 0, 1, 1), (1, 1, 0, 1), (1, 1, 1, 1)])
def test_an_honest_stop_on_the_entry_bar_is_no_look_ahead(lab, peek, drops, skips, code):
    (lab / "bt.py").write_text(BRACKET, encoding="utf-8")
    got, out, _ = qwk("leak-probe", "--bars", "bars.csv", "--", sys.executable, "bt.py", "{bars}", "{trades}", peek, drops, skips)
    assert got == code and ("only with that bar's own" in out) is bool(peek), out
    assert ("leaves out a trade that is still open" in out) is (code == 2), out


INSIDE = """
import csv, sys
src, out, peek = sys.argv[1], sys.argv[2], int(sys.argv[3])
b = [(r["session_date"], float(r["open"]), float(r["close"])) for r in csv.DictReader(open(src))]
csv.writer(open(out, "w", newline="")).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *(
    (d, d, "long", 1, o, c) for i, (d, o, c) in enumerate(b) if i and (c > o if peek else b[i - 1][2] > b[i - 1][1]))])
"""


@pytest.mark.parametrize("peek", [0, 1])
def test_a_trade_inside_one_bar_cant_know_where_it_closes(lab, peek):
    (lab / "bt.py").write_text(INSIDE, encoding="utf-8")
    code, out, _ = probe(peek)
    assert code == peek and ("only with that bar's own high, low and close" in out) is bool(peek), out


MANY = """
import csv, sys
src, out = sys.argv[1], sys.argv[2]
b = [(r["session_date"], *(float(r[k]) for k in ("open", "low", "close"))) for r in csv.DictReader(open(src))]
trades = []
for i in range(1, len(b)):  # a position every fourth day, each with a stop 1% down or an exit after five bars; those entered on a deep day have only the stop
    if i % 4 == 0:
        stop, last = b[i][1] * 0.99, i + 5 if i % 40 else len(b)
        j = next((j for j in range(i, min(last, len(b) - 1) + 1) if j < len(b) and b[j][2] <= stop or j == last), None)
        if j is not None and j < len(b):  # one that is still open is left out
            trades.append((b[i][0], b[j][0], "long", 1, b[i][1], stop if b[j][2] <= stop else b[j][3]))
csv.writer(open(out, "w", newline="")).writerows([("entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price"), *trades])
"""


def test_an_honest_rule_with_several_positions_is_no_look_ahead(lab):
    # prices only rise, so a trade stopped on its deep entry bar would, without that dip, be open to the end while later ones close
    days = np.arange("2024-01-01", "2024-07-19", dtype="datetime64[D]")
    with open("bars.csv", "w", newline="") as f:
        csv.writer(f).writerows([("session_date", "open", "high", "low", "close", "volume"), *(
            (d, 100 + i, 101 + i, (100 + i) * (0.97 if i and i % 40 == 0 else 0.999), 100.8 + i, 1000) for i, d in enumerate(days))])
    (lab / "bt.py").write_text(MANY, encoding="utf-8")
    code, out, _ = qwk("leak-probe", "--bars", "bars.csv", "--cuts", 100, "--", sys.executable, "bt.py", "{bars}", "{trades}")
    assert code == 2 and "Look-ahead" not in out and "only with" not in out, out


def test_a_look_ahead_once_found_stays_found_for_the_same_trades(lab):
    # it peeks on a few days only (bars 141 to 159), so whether a probe meets one of them depends on where it cuts
    (lab / "bt.py").write_text(RULE.replace("if i + peek < len(c)", "p, peek = peek, peek * (140 < i < 160)\n    if i + peek < len(c)")
                               .replace("json.dump", "peek = p\njson.dump").replace("        i += 1", "        i += 1\n    peek = p"), encoding="utf-8")
    ran(peek=1)
    assert "No difference" not in probe(1, "--cuts", 3)[1]
    code, out, _ = probe(1, "--cuts", 4)
    assert code == 1 and "No difference this time, but an earlier probe of these same trades found one" in out
    c = card()
    assert c["look_ahead"].startswith("Look-ahead found") and c["metrics"]["dsr"] is None


# ---------- the runner's own figures, and buy-and-hold ----------

def test_results_json_is_read_with_nothing_set(lab):
    out = ran()
    assert "net +10.0% vs holding +5.0%" in out and "3 settings tried in this run" in out and "not read" not in out
    c = card()
    assert c["tries"]["n"] == 3 and c["dates"]["stated"] and c["metrics"]["buy_hold_return"] is not None and c["buy_hold_note"].startswith("Buy-and-hold: from the first tested bar's close")


def test_a_card_without_buy_and_hold_says_why(lab):
    ran()
    base = ["card", "--json", "--trades", "t.csv", "--capital", 10000]
    for more, why in ((["--bars", "bars.csv"], "--start and --end"), ([], "--bars")):
        code, out, err = qwk(*base, *more)
        assert code == 0, err
        c = json.loads(out)
        assert why in c["buy_hold_note"] and c["buy_hold_note"] in c["report"] and c["metrics"]["buy_hold_return"] is None


def test_dates_that_were_given_are_not_called_missing(lab):
    ran()
    first = next(csv.DictReader(open("t.csv")))["entry_ts"]
    base = ["card", "--json", "--trades", "t.csv", "--capital", 10000, "--bars", "bars.csv"]
    for dates, why in ((["--start", str(np.datetime64(first) + 1), "--end", "2035-01-01"], "1 trade entered outside the stated dates"),
                       (["--start", first], "The test dates weren't read (give both")):
        code, out, err = qwk(*base, *dates)
        assert code == 0, err
        note = json.loads(out)["buy_hold_note"]
        assert why in note and "aren't stated" not in note


def test_costs_in_prices_needs_nearly_every_fill():
    from quantwright.card import _costs_in_prices
    n = 40
    bars = {"session_date": np.arange("2024-01-01", n + 1, dtype="datetime64[D]"), "open": np.full(n + 1, 100.0), "close": np.full(n + 1, 101.0)}
    ts = bars["session_date"].astype("datetime64[ns]").astype(np.int64)
    tr = {"entry_ts": ts[:n], "exit_ts": ts[1:], "side": np.ones(n), "entry_price": np.full(n, 100.1), "exit_price": np.full(n, 99.9)}
    assert _costs_in_prices(tr, bars) == {"n": 80, "of": 80, "bp": pytest.approx(10), "ref": "open"}
    mixed = {**tr, "entry_price": np.where(np.arange(n) % 2, 100.0, 100.1)}
    assert _costs_in_prices(mixed, bars) is None
    assert _costs_in_prices({k: v[:4] for k, v in tr.items()}, bars) is None


@pytest.mark.parametrize("capital, said", [(10000, True), (1500, False)])
def test_a_rule_that_uses_a_small_part_of_the_account_is_not_compared_with_buy_and_hold(lab, capital, said):
    ran()
    days = [r["session_date"] for r in csv.DictReader(open("bars.csv"))]
    code, out, err = qwk("card", "--json", "--trades", "t.csv", "--study", "s", "--bars", "bars.csv", "--capital", capital,
                         "--start", days[0], "--end", days[-1])
    assert code == 0, err
    c = json.loads(out)
    rows = [r for r in csv.DictReader(open("t.csv")) if r["exit_ts"]]
    most = max(int(r["qty"]) * float(r["entry_price"]) for r in rows) / capital  # one position at a time
    assert (most < 0.5) == said and (f"at most {most:.0%} of the account" in (c["buy_hold_note"] or "")) == said
    assert ("Not the same money" in "\n".join(c["report"])) == said


def test_positions_open_together_are_added_up_and_an_exit_makes_room_first():
    from quantwright import card
    tr = {"entry_price": np.array([10.0, 20.0, 30.0]), "qty": np.array([1.0, 1.0, 1.0]), "entry_ts": np.array([0, 1, 5]), "exit_ts": np.array([5, 5, 9])}
    assert card._most_at_once(tr, 1.0) == 30 and card._most_at_once({**tr, "exit_ts": np.array([6, 5, 9])}, 2.0) == 80
    same_day = {**tr, "exit_ts": tr["entry_ts"]}  # a date without a time: in and out on one day still used the money
    assert card._most_at_once(same_day, 1.0) == 30
