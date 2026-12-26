# SPDX-License-Identifier: MIT
"""`qwk card` and the commands that read a trade list, on trades closed in parts: a row for each exit, one trade for each entry. Money is
added up over the parts and arrives on its own day; counts, floors and per-trade figures are of trades. Made-up prices, not market data."""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import hashlib
import io
import json
import random
import re
from pathlib import Path

import numpy as np
import pytest

from quantwright import card, cli, propreplay, tradelist

DAY0 = dt.date(2020, 1, 6)
COLUMNS = "entry_ts exit_ts side qty entry_price exit_price pnl risk setup".split()
TWO = ((1, 40), (3, 60))  # (days held, size) of each part
PROP = {"rules": None, "levels": [1.0, 2.0]}


def price(day: int) -> float:
    return round(float(100 + 8 * np.sin(day / 9) + 3 * np.sin(day / 2.3) + day / 40), 2)


def bars_file(p: Path, days: int) -> Path:
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow("session_date open high low close volume".split())
        for i in range(-3, days):
            x = price(i)
            w.writerow([DAY0 + dt.timedelta(days=i), x, x + 2, x - 2, x, 1])
    return p


def rows_of(n: int, parts=TWO, every: int = 7) -> list[list[dict]]:
    """n trades, each a list of its rows."""
    r, out = random.Random(1), []
    for i in range(n):
        d, side = every * i, 1 if i % 3 else -1
        fee = round(r.uniform(0, 4), 2)
        out.append([dict(entry_ts=DAY0 + dt.timedelta(days=d), exit_ts=DAY0 + dt.timedelta(days=d + held), side="long" if side > 0 else "short", qty=q,
                         entry_price=price(d), exit_price=price(d + held), pnl=side * (price(d + held) - price(d)) * q - fee, risk=2 * q,
                         setup="ab"[i % 2]) for held, q in parts])
    return out


def write(p: Path, rows) -> Path:
    with open(p, "w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows({k: repr(v) if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    return p


def lists(tmp_path: Path, trades) -> tuple[Path, Path]:
    """(the list with a row for each exit, the same trades with one exit each: size, profit and risk added up)."""
    one = [{**t[-1], "qty": sum(r["qty"] for r in t), "pnl": float(np.sum([r["pnl"] for r in t])), "risk": sum(r["risk"] for r in t),
            "exit_price": sum(r["qty"] * r["exit_price"] for r in t) / sum(r["qty"] for r in t)} for t in trades]
    return write(tmp_path / "parts.csv", [r for t in trades for r in t]), write(tmp_path / "one.csv", one)


def run(*a) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main([str(x) for x in a], cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def made(p: Path, tmp_path: Path, bars: Path | None = None, **kw) -> dict:
    return card.build(p, capital=100_000, bars_path=bars, tries_declared=3, lab=tmp_path, rule_sheet={}, now=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc),
                      prop={**PROP, "rules": propreplay.Rules(drawdown=300.0, target=300.0)}, **kw)


def digest(x) -> str:
    text = json.dumps(x, sort_keys=True, default=str)
    for now, was in ((propreplay.READ_ON, "The rules are read on closed trades: a dip inside a trade isn't seen."), (". " + propreplay.CHECKED, ""),
                     *((x, "") for x in card.NO_COSTS_IN_FALL.values())):
        text = text.replace(now, was)  # sentences added or changed since
    text = re.sub(r'"text": \["x[^]]*\], ', "", text)  # so are the rows' sentences beside the card's `prop_pass`
    return hashlib.sha256(text.encode()).hexdigest()[:16]


PER_TRADE = ("trades", "sharpe_per_trade", "psr", "dsr")
CURVE = ("equity", "drawdown", "outcome_calendar", "regime_year", "regime_vol")


# ---------- the card ----------

@pytest.mark.parametrize("n", [20, 40])
def test_the_cards_counts_and_per_trade_figures_are_those_of_the_trades(tmp_path, n):
    parts, one = (made(p, tmp_path) for p in lists(tmp_path, rows_of(n)))
    assert parts["metrics"]["trades"] == n and ("cannot_judge" in parts) is (n < 30)
    assert f"Trades: {n}" in parts["report"][1] and ("too few trades" in parts["report"][1]) is (n < 30)
    assert {k: parts["metrics"][k] for k in PER_TRADE} == {k: one["metrics"][k] for k in PER_TRADE}
    for k in ("noise", "court_block", "rule_sheet"):
        assert parts[k] == one[k], k
    for k in ("mc_band", "dsr_vs_n", "trades_needed"):
        assert parts["series"][k] == one["series"][k], k
    assert parts["series"]["mc_band"]["x"][-1] == n and parts["noise"]["n"] == n


def test_the_prop_rules_are_read_on_each_exit_of_whole_trades(tmp_path):
    """Trades of +600 then -900, +500, -400 then +700, and -300. The first falls 900 from its own peak wherever it is drawn. Read once per
    trade, no order of the four falls more than 600."""
    trades = [[600, -900], [500], [-400, 700], [-300]]
    limit = lambda x: propreplay.Rules(drawdown=x, target=10_000)  # noqa: E731
    for x, breached in ((850, 10_000), (900, 10_000), (1_601, 0)):
        assert propreplay.replay(trades, limit(x), [1.0])[0]["breached"] == breached
    assert propreplay.replay([sum(t) for t in trades], limit(850), [1.0])[0]["breached"] == 0
    equity = np.cumsum([600, -900, 500, 0, -400, 700, -300, 0], dtype=float)[None]  # in the list's own order, filled up with zeros
    assert (np.maximum.accumulate(equity[0]) - equity[0]).max() == 900
    assert propreplay._outcomes(equity, limit(900)) == (0, 1, 0) and propreplay._outcomes(equity, limit(901)) == (0, 0, 1)

    # one exit each: the numbers of a plain list; a zero more in every trade changes nothing, and is no trade
    r, rules = random.Random(3), propreplay.Rules(drawdown=300, target=250, lock=50)
    plain = [round(r.gauss(4, 90), 2) for _ in range(40)]
    want = propreplay.grid(plain, rules, [0.5, 1, 2])
    assert want["trades"] == 40 and 0 < want["rows"][1]["passed"] < 10_000
    assert want == propreplay.grid([[p] for p in plain], rules, [0.5, 1, 2]) == propreplay.grid([[p, 0.0, 0.0] for p in plain], rules, [0.5, 1, 2])

    # the card and `qwk risk-grid` give it the parts in the order they left, not in the list's
    p = write(tmp_path / "t.csv", [row for t in rows_of(20) for row in reversed(t)])
    tr = tradelist.read_trades(p)
    parts = [[t[0]["pnl"], t[1]["pnl"]] for t in rows_of(20)]
    assert [list(x) for x in tradelist.whole(tr, tr["pnl"])["parts"]] == parts
    rules = propreplay.Rules(drawdown=300, target=300)
    got = json.loads(run(*commands(p, tmp_path)["risk-grid"])[1])
    assert got["rows"] == propreplay.replay(parts, rules, [1.0, 2.0]) and got["trades"] == 20
    assert made(p, tmp_path)["series"]["prop_pass"]["values"] == [x["passed"] for x in got["rows"]]
    assert got["rows"] != propreplay.replay([sum(x) for x in parts], rules, [1.0, 2.0])


def test_the_money_still_arrives_on_each_parts_own_day(tmp_path):
    """The curve, drawdown, yearly Sharpe, return and exposure are those from before parts were joined, to the bit."""
    p, one = lists(tmp_path, rows_of(20))
    for bars, want in ((None, GOLD["closed only"]), (bars_file(tmp_path / "b.csv", 150), GOLD["marked"])):
        c, single = made(p, tmp_path, bars), made(one, tmp_path, bars)
        assert [c["metrics"][k] for k in ("sharpe", "max_dd", "strategy_return", "exposure")] == want[:4]
        assert digest({k: c["series"].get(k) for k in CURVE}) == want[4]
        assert c["series"]["equity"] != single["series"]["equity"]  # one exit each would book it all on the last day
    rows = tradelist.read_trades(p)
    joined = tradelist.whole(rows, rows["pnl"])
    assert np.isclose(joined["net"].sum(), rows["pnl"].sum(), rtol=1e-14) and np.isclose(c["metrics"]["strategy_return"] * 100_000, rows["pnl"].sum())


def test_a_trade_with_a_part_still_open_is_open(tmp_path):
    """Its closed part is in the curve; the trade is in no count or per-trade figure until its last part leaves."""
    trades = rows_of(20)
    trades[-1][1].update(exit_ts="", exit_price="", pnl=0.0)
    p, _ = lists(tmp_path, rows_of(20))
    write(p, [r for t in trades for r in t])
    c = made(p, tmp_path)
    assert (c["metrics"]["trades"], c["metrics"]["open_trades"]) == (19, 1) and c["open_at_end"].startswith("1 trade was still open")
    before = made(lists(tmp_path, rows_of(19))[0], tmp_path)
    assert {k: c["metrics"][k] for k in PER_TRADE} == {k: before["metrics"][k] for k in PER_TRADE}
    gain = c["series"]["equity"]["v"][-1] - before["series"]["equity"]["v"][-1]
    assert gain == pytest.approx(trades[-1][0]["pnl"] / 1000, abs=1e-9)


def test_a_trade_is_in_the_same_bar_row_once(tmp_path):
    trades = rows_of(20)
    p = lists(tmp_path, trades)[0]
    rows = [{**r, "stop": 1, "target": 1000} for t in trades for r in t]
    wide = tmp_path / "b.csv"
    bars_file(wide, 150)
    tr = {**tradelist.read_trades(p), "stop": np.array([r["stop"] for r in rows], float), "target": np.array([r["target"] for r in rows], float)}
    bars = card.read_bars(wide)
    bars["low"], bars["high"] = np.zeros_like(bars["low"]), bars["high"] + 2000
    assert card.same_bar_row(tr, bars, tradelist.by_trade(tr))["count"] == 20


# ---------- the commands ----------

def commands(p: Path, tmp_path: Path) -> dict:
    lab = ("--lab", tmp_path)
    return {"erase": ("snooping", "erase", "--trades", p), "band": ("band", "--trades", p, "--json"),
            "kelly": ("kelly", "--trades", p, "--kelly", "0.5", "--tries-declared", "3", *lab),
            "slices": ("slices", "--trades", p, "--dims", "weekday,setup", "--permutations", "200", *lab),
            "risk-grid": ("risk-grid", "--trades", p, "--prop-drawdown", "300", "--prop-target", "300", "--risk-levels", "1,2", *lab),
            "forward-check": ("forward-check", "run", "--trades", p, "--registered-at", "2020-01-08T00:00:00Z", *lab)}


@pytest.mark.parametrize("name", ["erase", "band", "kelly", "slices", "risk-grid", "forward-check"])
@pytest.mark.parametrize("n", [20, 70])
def test_a_command_gives_the_figures_of_the_trades(tmp_path, name, n):
    parts, one = lists(tmp_path, rows_of(n))
    got, want = (run(*commands(p, tmp_path / p.stem)[name]) for p in (parts, one))
    assert got[0] == 0 and (got == want or name == "risk-grid"), (got, want)  # risk-grid reads its rules on each exit
    count = {"erase": f" {n} trades", "band": "No band yet" if n < 30 else '"unit": "trades"', "kelly": f'"trades": {n}',
             "slices": '"too few"' if n < 30 else '"tested"', "risk-grid": f'"trades": {n}', "forward-check": f"{n - 1} trades opened"}[name]
    assert count in got[1], got[1]


def test_the_floors_count_trades(tmp_path):
    few = lists(tmp_path, rows_of(5))[0]
    assert "fewer than 10 trades" in run(*commands(few, tmp_path)["erase"])[1]
    single = lists(tmp_path, rows_of(1))[0]
    code, _, err = run(*commands(single, tmp_path)["kelly"])
    assert code != 0 and "at least 2 trades" in err
    code, _, err = run(*commands(single, tmp_path)["risk-grid"])
    assert code != 0 and "Too few trades" in err


@pytest.mark.parametrize("name", ["erase", "band", "kelly", "slices", "risk-grid", "forward-check"])
def test_a_command_leaves_out_a_trade_with_a_part_still_open(tmp_path, name):
    trades = rows_of(41)
    trades[-1][1].update(exit_ts="", exit_price="")
    p = write(tmp_path / "open.csv", [r for t in trades for r in t])
    want = run(*commands(lists(tmp_path, rows_of(40))[0], tmp_path / "a")[name])
    assert run(*commands(p, tmp_path / "b")[name])[:2] == want[:2] and want[0] == 0


def test_parts_with_labels_of_their_own_are_one_slice(tmp_path):
    trades = rows_of(20)
    for t in trades:
        t[0]["setup"], t[1]["setup"] = "target", "stop"
    p = write(tmp_path / "t.csv", [r for t in trades for r in t])
    [doc] = json.loads(run("slices", "--trades", p, "--dims", "setup", "--lab", tmp_path)[1])
    assert doc["rows"] == [{"slice": "target + stop", "trades": 20, "status": "too few"}]


# ---------- one exit for each trade ----------

def test_a_list_with_one_exit_per_trade_is_the_same_to_the_bit(tmp_path):
    p = write(tmp_path / "t.csv", [r for t in rows_of(70, ((3, 100),)) for r in t])
    bars = bars_file(tmp_path / "b.csv", 500)
    cards = [made(p, tmp_path), made(p, tmp_path, bars, start="2020-01-06", end="2021-05-01")]
    got = {"cards": [digest({k: v for k, v in c.items() if k not in WORDS}) for c in cards],
           **{k: digest(run(*a)[:2]) for k, a in commands(p, tmp_path).items()}}
    assert got == GOLD["one exit"]


# A card's sentences, which are tested where they are made; what is left are its figures and series.
WORDS = ("kit_version", "inputs", "report", "notes", "dates", "costs_note", "buy_hold_note", "look_ahead", "qwk_took_no_costs", "before_costs", "luck")
# The figures of ec54bdb, where each row was a trade. Taken again since: the cards on e060b35, without their sentences; the slices when a Monday
# written as a date stopped being called a Sunday, the only change in them.
GOLD = {
    "closed only": [-0.518182263228, -0.007967247535, -0.0033234, 0.441176470588, "2f980730c6dd262f"],
    "marked": [-0.753306563221, -0.007967247535, -0.0033234, 0.43795620438, "f9915feee890eda8"],
    "one exit": {"cards": ["880b9046e848eb39", "1f0a5b1f36d210c3"], "erase": "e574e71332fabebf", "band": "2648b99b3c5d1d0b",
                 "kelly": "917f329e3e47de84", "slices": "df4ecc1a3e2d871f", "risk-grid": "fda57044da2e8840", "forward-check": "32d803da758b3f50"},
}


# ---------- a trade that isn't whole ----------

DAYS = [f"2024-01-{d:02d}T15:00:00Z,2024-01-{d:02d}T16:00:00Z,long,1,100,101" for d in range(2, 20)]


def card_of(tmp_path, *more) -> dict:
    p = tmp_path / "o.csv"
    p.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "\n".join([*DAYS, *more]) + "\n")
    return card.build(p, capital=100_000, lab=tmp_path, now=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))


def test_without_bars_the_card_says_what_of_an_open_trade_is_in_the_return(tmp_path):
    """One part closed for +5,000, one still open: the 5,000 is in the return, and the card says so."""
    done, still = "2024-01-22T15:00:00Z,2024-01-22T16:00:00Z,long,1000,100,105", "2024-01-22T15:00:00Z,,long,1,100,"
    c, before = card_of(tmp_path, done, still), card_of(tmp_path)
    assert (c["metrics"]["trades"], c["metrics"]["open_trades"]) == (18, 1)
    assert (before["metrics"]["strategy_return"], c["metrics"]["strategy_return"]) == (0.00018, 0.05018)
    assert c["open_at_end"] == ("1 trade was still open at the end of the test, not in the trade count. Its closed parts are in the return; what was "
                                "still open isn't: no bars to value it with.")
    other = still.replace("-22T", "-23T")
    assert card_of(tmp_path, done, still, other)["open_at_end"] == (
        "2 trades were still open at the end of the test, not in the trade count. The closed parts of 1 of them are in the return; what was still open "
        "isn't: no bars to value it with.")
    assert card_of(tmp_path, other)["open_at_end"].endswith("not in the trade count and not in the return: no bars to value it with.")


@pytest.mark.parametrize("bad, why", [("2024-01-22T17:00:00Z,long,1,100,", "an exit time but no exit price"), ("2024-01-22T17:00:00Z,long,1,100,9o", "a cell that isn't a number"),
                                      ("2024-01-22T14:00:00Z,long,1,100,101", "an exit before its entry"), ("22 Jan,long,1,100,101", "a time qwk doesn't read")])
def test_a_trade_with_a_part_that_cant_be_read_is_left_out_whole(tmp_path, capsys, bad, why):
    good = "2024-01-22T15:00:00Z,2024-01-22T16:00:00Z,long,1000,100,105"
    before, c = card_of(tmp_path), card_of(tmp_path, good, f"2024-01-22T15:00:00Z,{bad}")
    assert (c["metrics"]["trades"], c["metrics"]["open_trades"]) == (18, 0) and "open_at_end" not in c
    assert {k: c["metrics"][k] for k in PER_TRADE} == {k: before["metrics"][k] for k in PER_TRADE}
    assert c["metrics"]["strategy_return"] == 0.05018  # like the closed part of an open trade
    [note, says] = [n for n in c["notes"] if "left out" in n]
    assert note.startswith("1 trade(s) left out: ") and why in note and says == card.PART_READ.format(n=1)
    tr = tradelist.read_trades(tmp_path / "o.csv")
    assert tr.left_out == 1 and len(tradelist.whole(tr, tr["qty"])["net"]) == 18
    assert "1 trade(s) left out" in capsys.readouterr().err


def test_the_notes_count_trades(tmp_path):
    """Two open parts are one open trade; two parts that can't be read are one trade left out. Where the side, entry time
    or entry price can't be read, nothing says whose part it is: the note counts rows, and a trade keeps counting on the part that can be read."""
    opened = "2024-01-22T15:00:00Z,,long,1,100,"
    p = tmp_path / "o.csv"
    assert card_of(tmp_path, opened, opened)["metrics"]["open_trades"] == 1
    assert tradelist.read_trades(p).notes[-1].startswith("1 trade(s) in the list were still open")
    half = "2024-01-22T15:00:00Z,2024-01-22T17:00:00Z,long,1,100,"
    assert card_of(tmp_path, half, half)["notes"][-1].startswith("1 trade(s) left out")
    assert card_of(tmp_path, half.replace(",100,", ",,"), half.replace(",100,", ",,"))["notes"][-1].startswith("2 row(s) left out")
    good = half + "101"
    for bad in (good.replace("long", "up"), good.replace("2024-01-22T15:00:00Z", "soon"), good.replace(",100,", ",x,")):
        c = card_of(tmp_path, good, bad)
        assert c["metrics"]["trades"] == 19 and c["notes"][-1].startswith("1 row(s) left out: ")


# ---------- how far each trade went ----------

@pytest.mark.parametrize("risk", [False, True])
def test_mae_has_a_row_for_each_trade(tmp_path, risk):
    """Nine calm trades, and one on a wild day closed in nine parts: the wild day counts once."""
    bars = tmp_path / "b.csv"
    bars.write_text("session_date,open,high,low,close,volume\n" + "".join(f"2024-01-{d:02d},100,101,{80 if d == 21 else 99},100,1\n" for d in range(1, 29)))
    head = "entry_ts,exit_ts,side,qty,entry_price,exit_price" + (",risk" if risk else "") + "\n"
    calm = [f"2024-01-{d:02d},2024-01-{d:02d},long,9,100,100.5" + (",9" if risk else "") for d in range(2, 11)]
    got = {}
    for name, wild in (("one", ["2024-01-20,2024-01-22,long,9,100,100.5" + (",9" if risk else "")]),
                       ("parts", [f"2024-01-20,2024-01-{20 + k // 3},long,1,100,100.5" + (",1" if risk else "") for k in range(9)])):
        p = tmp_path / f"{name}.csv"
        p.write_text(head + "\n".join(calm + wild) + "\n")
        code, out, _ = run("mae", "--trades", p, "--bars", bars, "--lab", tmp_path / name)
        got[name] = json.loads(out)
    assert got["parts"]["mae"] == [1.0] * 9 + [20.0] and got["parts"]["summary"]["mae"]["mean"] == 2.9
    said = "A trade closed in parts is read from its entry to its last exit" + (", and in R at its full size. " if risk else ". ")
    assert got["parts"].pop("note") == said + got["one"].pop("note") and got["parts"] == got["one"]


def test_the_risk_of_a_part_is_that_of_its_own_size():
    out = io.StringIO()
    with contextlib.suppress(SystemExit), contextlib.redirect_stdout(out):
        cli.main(["kelly", "--help"], cli.Deps(out=out, err=out))
    assert "each row has the risk of its own size" in " ".join(out.getvalue().split())
    assert "Each row then has the `risk` of its own size, not of the whole trade" in (Path(card.__file__).parent / "DATA-CONTRACT.md").read_text(encoding="utf-8")


# ---------- the replay without filling up ----------

def filled_up(trades, rules, seed=propreplay.SEED) -> tuple[list[int], list[float]]:
    """The replay the long way: every trade as long as the longest, filled up with zeros. (counts, the worst drop of each path)."""
    x = np.zeros((len(trades), max(map(len, trades))))
    for row, t in zip(x, trades):
        row[:len(t)] = t
    rng, tot, drops = np.random.default_rng(seed), np.zeros(3, dtype=int), []
    for _ in range(0, propreplay.N_PATHS, propreplay.CHUNK):
        idx = rng.permuted(np.tile(np.arange(len(x)), (propreplay.CHUNK, 1)), axis=1)
        equity = np.cumsum(x[idx].reshape(propreplay.CHUNK, -1), axis=1)
        tot += propreplay._outcomes(equity, rules)
        drops += worst_drops(equity)
    return tot.tolist(), drops


def worst_drops(equity) -> list[float]:
    return (np.maximum.accumulate(np.maximum(equity, 0.0), axis=1) - equity).max(axis=1).tolist()


@pytest.mark.parametrize("seed", range(8))
def test_the_replay_gives_the_same_as_with_every_trade_filled_up(monkeypatch, seed):
    r = random.Random(seed)
    trades = [[r.gauss(2, 40) for _ in range(r.choice([1, 1, 2, 5]) if seed else 1)] for _ in range(40)]
    rules = [propreplay.Rules(drawdown=300.0, target=250.0, lock=50.0), propreplay.Rules(drawdown=250.0, target=300.0, trailing=False)][seed % 2]
    real, drops, exits = propreplay._outcomes, [], set()

    def outcomes(equity, rs):
        drops.extend(worst_drops(equity))
        exits.add(equity.shape[1])
        return real(equity, rs)
    counts, want = filled_up(trades, rules)
    monkeypatch.setattr(propreplay, "_outcomes", outcomes)
    [got] = propreplay.replay(trades, rules, [1.0])
    assert [got["passed"], got["breached"], got["neither"]] == counts and drops == want and len(drops) == propreplay.N_PATHS
    assert exits == {sum(map(len, trades))}  # every step is an exit


def test_a_symbol_in_small_letters_is_the_same_symbol(tmp_path):
    lst = tmp_path / "t.csv"
    head = "entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol\n"
    lst.write_text(head + "2020-01-06,2020-01-07,long,1,100,101,NQ\n2020-01-06,2020-01-09,long,1,100,103,nq\n2020-01-06,2020-01-09,long,1,100,103,ES\n")
    tr = tradelist.read_trades(lst)
    assert tradelist.by_trade(tr) == [[0, 1], [2]] and tr["symbol"] == ["NQ", "NQ", "ES"]
