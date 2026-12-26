# SPDX-License-Identifier: MIT
"""A frozen rule replayed over a synthetic statement's dates. Synthetic data only;
nothing is sent (the network is shut)."""
from __future__ import annotations

import datetime as dt
import io
import json
import socket
import urllib.request

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quantwright import cli, freeze, rulevsyou
from quantwright.statement import read as real_read

PARAMS = {"fast": 2, "slow": 6, "r_pct": 1.0, "qty": 1}
BANNED = ("should", "stop", "costs you", "size down", "trade smaller", "next trade")
N = 260


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a request was made")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)


def make_bars():
    days = np.busday_offset(np.datetime64("2020-01-02"), np.arange(N), roll="forward")
    close = np.round(100 + 10 * np.sin(2 * np.pi * np.arange(N) / 20), 2)
    return {"session_date": days, "close": close, "open": close, "high": close, "low": close, "volume": np.ones(N)}


def reference_signals(bars, fast, slow):
    """The rule written the long way, one bar at a time (no cumulative sums)."""
    c, d = list(bars["close"]), [str(x) for x in bars["session_date"]]
    on = [False if i < slow - 1 else sum(c[i - fast + 1:i + 1]) / fast > sum(c[i - slow + 1:i + 1]) / slow for i in range(len(c))]
    out, e = [], None
    for i, o in enumerate(on):
        if o and e is None:
            e = i
        elif not o and e is not None:
            out.append({"i": e, "x": i, "signal": d[e], "exit_date": d[i], "entry": c[e], "exit": c[i]})
            e = None
    return out


def trade(day_open, day_close, p_open, p_close, lots=1, side="buy"):
    return {"openTime": f"{day_open} 10:00:00", "closeTime": f"{day_close} 15:00:00", "side": side, "lots": lots,
            "openPrice": p_open, "closePrice": p_close, "instrument": "SIM", "profit": 0.0, "commission": 0.0,
            "swap": 0.0, "taxes": 0.0}


def planted(bars):
    """4 signals not taken, 2 extra trades, 3 early exits, 1 size of 2; expected R differences from the plants."""
    S = [s for s in reference_signals(bars, 2, 6) if s["i"] > 10][:9]
    assert len(S) == 9
    d = [str(x) for x in bars["session_date"]]
    taken = [0, 2, 4, 7, 8]
    early = {0: 1, 4: 1, 7: 1}  # taken index -> bars earlier
    slips = {0: (0.10, 0.20), 2: (0.05, 0.00), 4: (0.30, 0.10), 7: (0.00, 0.40), 8: (0.20, 0.20)}  # entry, exit (price)
    trades, want = [], []
    for k in taken:
        s = S[k]
        x = s["x"] - early.get(k, 0)
        ent, ext = s["entry"] + slips[k][0], s["exit"] - slips[k][1] - (0.5 if k in early else 0)
        trades.append(trade(s["signal"], d[x], ent, ext, lots=2 if k == 2 else 1))
        unit = s["entry"] * 1.0 / 100
        want.append(((ext - ent) / unit) - ((s["exit"] - s["entry"]) / unit))
    sigdays = {s["signal"] for s in S}
    # two trades the rule didn't make: opened 4 bars after a signal, far from every signal date
    for k in (1, 6):
        j = S[k]["i"] + 4
        assert d[j] not in sigdays and d[j - 1] not in sigdays and d[j + 1] not in sigdays
        trades.append(trade(d[j], d[j + 2], float(bars["close"][j]), float(bars["close"][j + 2])))
    return S, trades, want, [S[k] for k in (1, 3, 5, 6)]


def freeze_it(tmp_path, mode=3):
    (tmp_path / ".quant").mkdir(exist_ok=True)
    return freeze.freeze_rule("ma_cross", PARAMS, mode, tmp_path)


def test_the_diff_counts_what_was_planted_and_the_r_differences_equal_the_reference(tmp_path):
    bars = make_bars()
    S, trades, want, skipped = planted(bars)
    rec = freeze_it(tmp_path)
    doc = rulevsyou.run(rec["freeze_id"], trades, bars, tmp_path)
    assert doc["signals_not_taken"] == 4 and doc["trades_the_rule_didnt_make"] == 2
    assert doc["matched"] == 5 and doc["exits"] == {"earlier": 3, "later": 0, "on_time": 2}
    assert doc["signals_not_taken_on"] == [s["signal"] for s in skipped]
    assert abs(doc["r_difference"]["total"] - sum(want)) <= 1e-9
    assert abs(doc["r_difference"]["mean"] - sum(want) / 5) <= 1e-9
    assert abs(sum(r["r_difference"] for r in doc["rows"]) - sum(want)) <= 1e-9
    # slippage per side, from the planted prices
    entry = np.mean([0.10 / S[0]["entry"], 0.05 / S[2]["entry"], 0.30 / S[4]["entry"], 0.0, 0.20 / S[8]["entry"]]) * 100
    assert abs(doc["slippage_r"]["entry_mean"] - entry) <= 1e-9
    assert doc["size_differs"] == 1
    assert [r["size"] for r in doc["rows"] if r["size"]] == ["2 contracts; your rule says 1"]
    assert doc["text"].startswith("Your record shows: 4 signals not taken, 2 trades the rule didn't make; 3 exits earlier")


def test_every_day_that_differs_is_listed_in_the_text_too(tmp_path):
    bars = make_bars()
    S, trades, _, skipped = planted(bars)
    extra = [t["openTime"][:10] for t in trades[-2:]]
    doc = rulevsyou.run(freeze_it(tmp_path)["freeze_id"], trades, bars, tmp_path)
    assert doc["trades_the_rule_didnt_make_on"] == [{"opened": d, "side": "long"} for d in sorted(extra)]
    assert f"Trades the rule didn't make, by the day they opened: {', '.join(sorted(extra))}." in doc["text"]
    assert f"Signals not taken: {', '.join(s['signal'] for s in skipped)}." in doc["text"]
    ours = rulevsyou.run(freeze_it(tmp_path, 2)["freeze_id"], trades, bars, tmp_path)  # a rule on our data: counts alone
    assert "trades_the_rule_didnt_make_on" not in ours and not any(d in ours["text"] for d in extra)


def test_no_advice_word_and_a_descriptive_size_passes(tmp_path):
    bars = make_bars()
    _, trades, _, _ = planted(bars)
    doc = rulevsyou.run(freeze_it(tmp_path)["freeze_id"], trades, bars, tmp_path)
    blob = (doc["text"] + json.dumps(doc)).lower()
    assert not any(w in blob for w in BANNED)
    assert "2 contracts; your rule says 1" in blob


def test_a_mode_2_rule_shows_aggregates_only(tmp_path):
    bars = make_bars()
    S, trades, _, skipped = planted(bars)
    doc = rulevsyou.run(freeze_it(tmp_path, 2)["freeze_id"], trades, bars, tmp_path)
    assert doc["signals_not_taken"] == 4 and doc["matched"] == 5 and abs(doc["r_difference"]["total"]) > 0
    assert "rows" not in doc and "signals_not_taken_on" not in doc
    blob = json.dumps(doc)
    for s in skipped:  # none of the rule's dates (the window's two ends are the user's own dates)
        assert s["signal"] not in blob and s["exit_date"] not in blob
    assert "only these totals are shown" in doc["text"]


def test_fills_after_the_data_ends_are_named_and_not_compared(tmp_path):
    bars = make_bars()
    S, trades, _, _ = planted(bars)
    cut = S[7]["i"] + 3  # the data stops inside the 4th matched trade's life
    short = {k: v[:cut] for k, v in bars.items()}
    doc = rulevsyou.run(freeze_it(tmp_path)["freeze_id"], trades, short, tmp_path)
    end = str(short["session_date"][-1])
    assert f"Your data ends {end}; fills after it were not compared." in doc["notes"]
    assert f"Your data ends {end}; fills after it were not compared." in doc["text"]
    assert (doc["matched"], doc["signals_not_taken"], doc["trades_the_rule_didnt_make"]) == (3, 4, 2)


def test_no_frozen_rule_says_so(tmp_path):
    (tmp_path / ".quant").mkdir()
    with pytest.raises(rulevsyou.Refused) as e:
        rulevsyou.run(None, [trade("2020-03-02", "2020-03-04", 1, 2)], make_bars(), tmp_path)
    assert e.value.text == "Nothing to compare: freeze a rule first."


def test_a_fill_the_day_after_the_signal_still_matches(tmp_path):
    bars = make_bars()
    S = [s for s in reference_signals(bars, 2, 6) if s["i"] > 10][:3]
    d = [str(x) for x in bars["session_date"]]
    t = [trade(d[s["i"] + 1], s["exit_date"], s["entry"], s["exit"]) for s in S]
    doc = rulevsyou.run(freeze_it(tmp_path)["freeze_id"], t, bars, tmp_path)
    assert (doc["matched"], doc["signals_not_taken"], doc["trades_the_rule_didnt_make"]) == (3, 0, 0)


def test_the_cli_prints_the_sentence_and_the_json(tmp_path, monkeypatch):
    bars = make_bars()
    _, trades, _, _ = planted(bars)
    rec = freeze_it(tmp_path)
    pq.write_table(pa.table({"session_date": pa.array(bars["session_date"].astype("datetime64[D]")),
                             **{k: pa.array(bars[k]) for k in ("open", "high", "low", "close", "volume")}}),
                   tmp_path / "bars.parquet")
    (tmp_path / "stmt.csv").write_text("not a real statement")
    monkeypatch.setattr("quantwright.statement.read", lambda b, off=None, order=None: {"statement": {"trades": trades}})
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    argv = ["rule-vs-you", str(tmp_path / "stmt.csv"), "--bars", str(tmp_path / "bars.parquet"), "--lab", str(tmp_path)]
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(argv, cli.Deps(out=out, err=err)) == 0
    assert out.getvalue().startswith("Your record shows: 4 signals not taken, 2 trades the rule didn't make")
    out = io.StringIO()
    assert cli.main(argv + ["--json", "--freeze", rec["freeze_id"]], cli.Deps(out=out, err=err)) == 0
    assert json.loads(out.getvalue())["schema"] == "qw-rule-vs-you-1"
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before  # nothing saved
