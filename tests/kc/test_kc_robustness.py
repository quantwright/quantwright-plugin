# SPDX-License-Identifier: MIT
"""Each robustness row equals the reference on fixtures and adds its variants to the
count (logged on your machine). The reference is twofold: the server's own rows (lib/core/robustnessRows.ts, run once
on the pinned input in fixtures/robustness-server-vectors.json) and a per-trade recompute written out below from the
definitions. Synthetic bars, not market data."""
from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quantwright import cli, records, robustness
from quantwright.lab import graph

FIX = json.loads((Path(__file__).parent / "fixtures" / "robustness-server-vectors.json").read_text(encoding="utf-8"))
INP, EXP = FIX["input"], FIX["expected"]
COST = INP["cost"]
MEASURES = list(robustness.MEASURES)
NS = 10**9


def _ts(date: str) -> int:
    return int(np.datetime64(date, "ns").astype(np.int64))


def write_daily_bars(path: Path, bars: list[dict]) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["session_date", "open", "high", "low", "close", "volume"])
        for b in bars:
            w.writerow([b["date"], repr(b["open"]), repr(b["high"]), repr(b["low"]), repr(b["close"]), b["volume"]])
    return path


def write_intraday_bars(path: Path, bars: list[dict]) -> Path:
    pq.write_table(pa.table({"ts": pa.array([_ts(b["date"]) for b in bars], pa.int64()),
                             **{k: pa.array([float(b[k]) for b in bars]) for k in ("open", "high", "low", "close",
                                                                                     "volume")}}), path)
    return path


def write_trades(path: Path, trades: list[dict]) -> Path:
    """Server-shaped trades as a DATA-CONTRACT.md trade list: qty 1, pnl = the net return on the entry notional."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "pnl"])
        for t in trades:
            w.writerow([t["entryDate"], t["exitDate"], t["direction"], 1, repr(t["entryPrice"]), repr(t["exitPrice"]),
                        repr(t["returnPct"] * t["entryPrice"])])
    return path


def toy_run(ts: list, opens: list[float]) -> list[dict]:
    """The server test's toy engine: one long every 9 bars from bar 3, held 4 bars, entry and exit at the open."""
    out = []
    i = 3
    while i + 4 < len(opens):
        g = opens[i + 4] / opens[i] - 1
        out.append({"entryDate": ts[i], "exitDate": ts[i + 4], "direction": "long", "entryPrice": opens[i],
                    "exitPrice": opens[i + 4], "returnPct": g - COST})
        i += 9
    return out


def toy_from_parquet(p: Path) -> list[dict]:
    t = pq.read_table(p)
    when = (t.column("ts").to_pylist() if "ts" in t.column_names
            else [str(d)[:10] for d in t.column("session_date").to_pylist()])
    return toy_run(when, t.column("open").to_pylist())


def _num(v):
    return math.inf if v == "Infinity" else v


def inf_back(doc: dict) -> dict:
    """The kit writes inf as null (as the server's JSON does); profit factor with no losing trade is inf."""
    back = (lambda v: math.inf if v is None else v)
    return {**doc, "base": back(doc.get("base")), "rows": [{**r, "value": back(r["value"])} for r in doc["rows"]]}


def assert_table_equals_server(got: dict, exp: dict) -> None:
    assert got["computed"] is exp["computed"] is True
    assert got["base"] == pytest.approx(_num(exp["base"]), rel=1e-12, abs=1e-15)
    assert [r["variant"] for r in got["rows"]] == [r["variant"] for r in exp["rows"]]
    for g, e in zip(got["rows"], exp["rows"]):
        assert (g["label"], g["trades"], g["aboveBar"]) == (e["label"], e["trades"], e["aboveBar"])
        assert g["value"] == pytest.approx(_num(e["value"]), rel=1e-12, abs=1e-15)


@pytest.fixture
def daily(tmp_path):
    bars = write_daily_bars(tmp_path / "bars.csv", INP["bars"])
    trades = write_trades(tmp_path / "trades.csv", INP["trades"])
    rid = records.record("orb v1", "orb", trades=trades, bars=bars, lab=tmp_path)
    return tmp_path, rid


@pytest.fixture
def intraday(tmp_path):
    bars = write_intraday_bars(tmp_path / "bars.parquet", INP["intraday"])
    t = pq.read_table(bars)
    trades = write_trades(tmp_path / "trades.csv", toy_run(t.column("ts").to_pylist(), t.column("open").to_pylist()))
    rid = records.record("toy v1", "toy", trades=trades, bars=bars, lab=tmp_path)
    return tmp_path, rid


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


# ---- the measures and the rows equal the server's ----
def test_measures_equal_the_server_definitions_on_hand_vectors():
    r = [0.02, -0.01, 0.03, -0.04, 0.01]
    assert robustness.measure_value(r, "net_return") == pytest.approx(0.01, abs=1e-15)
    assert robustness.measure_value(r, "expectancy") == pytest.approx(0.002, abs=1e-15)
    sd = math.sqrt(sum((x - 0.002) ** 2 for x in r) / 4)
    assert robustness.measure_value(r, "sharpe") == pytest.approx(0.002 / sd, rel=1e-12)
    assert robustness.measure_value(r, "profit_factor") == pytest.approx(0.06 / 0.05, rel=1e-12)
    assert robustness.measure_value(r, "max_drawdown") == pytest.approx(-0.04, abs=1e-15)  # peak 0.04, low 0.00
    assert robustness.measure_value(r, "win_rate") == 0.6
    assert robustness.measure_value([0.01] * 3, "profit_factor") == math.inf
    assert robustness.measure_value([0.0] * 3, "profit_factor") == 0
    assert math.isnan(robustness.measure_value([0.01] * 3, "sharpe"))


@pytest.mark.parametrize("measure", MEASURES)
def test_daily_rows_equal_the_servers_rows(daily, measure):
    lab, rid = daily
    robustness.write_bars(rid, lab / "shifted", lab)
    rerun = write_trades(lab / "bar_shift_trades.csv", toy_from_parquet(lab / "shifted" / "bar_shift" / "bars.parquet"))
    doc = robustness.run_rows(rid, measure, 0.0, {"bar_shift": str(rerun)}, lab)
    assert_table_equals_server(inf_back(doc), EXP["daily"][measure])


@pytest.mark.parametrize("measure", MEASURES)
def test_intraday_rows_with_all_three_reruns_equal_the_servers_rows(intraday, measure):
    lab, rid = intraday
    robustness.write_bars(rid, lab / "shifted", lab)
    reruns = {}
    for v in robustness.RERUN_VARIANTS:
        reruns[v] = str(write_trades(lab / f"{v}.csv", toy_from_parquet(lab / "shifted" / v / "bars.parquet")))
    doc = inf_back(robustness.run_rows(rid, measure, 0.001, reruns, lab))
    assert_table_equals_server(doc, EXP["intraday"][measure])
    assert [r["variant"] for r in doc["rows"]] == list(robustness.VARIANTS)
    assert doc["skipped"] == []


def test_delayed_entry_equals_a_per_trade_reference(daily):
    """Written out one trade at a time from the definition: the next bar's open times the run's own slippage ratio,
    the same exit price and the same cost; a trade with no bar between the new entry and its exit is left out."""
    lab, rid = daily
    B = INP["bars"]
    ref = []
    for t in INP["trades"]:
        if t["entryIndex"] + 1 >= t["exitIndex"]:
            continue
        entry = B[t["entryIndex"] + 1]["open"] * (t["entryPrice"] / B[t["entryIndex"]]["open"])
        gross = t["exitPrice"] / entry - 1 if t["direction"] == "long" else 1 - t["exitPrice"] / entry
        ref.append(gross - t["commissionPaid"])
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, lab)
    row = next(r for r in doc["rows"] if r["variant"] == "delayed_entry")
    assert row["trades"] == len(INP["trades"]) - 3 == len(ref)
    assert row["value"] == pytest.approx(sum(ref) / len(ref), rel=1e-12)
    assert row["value"] != pytest.approx(doc["base"], rel=1e-6)  # must-fail: a delay of no bar is the unchanged run
    first = INP["bars"][0]["date"]
    kept = [t["returnPct"] for t in INP["trades"]
            if np.datetime64(t["entryDate"]) >= np.datetime64(first) + np.timedelta64(30, "D")]
    shift = next(r for r in doc["rows"] if r["variant"] == "start_shift")
    assert shift["trades"] == len(kept) < len(INP["trades"])
    assert shift["value"] == pytest.approx(sum(kept) / len(kept), rel=1e-12)


def test_shifted_bars_equal_the_servers_shift(intraday):
    lab, rid = intraday
    robustness.write_bars(rid, lab / "s", lab)
    src = pq.read_table(lab / "bars.parquet")
    for v in ("session_earlier", "session_later"):
        t = pq.read_table(lab / "s" / v / "bars.parquet")
        got = [str(np.datetime64(x, "ns"))[:19] for x in t.column("ts").to_pylist()[:3]]
        assert got == EXP["shifted"][v]
        assert t.drop(["ts"]).equals(src.drop(["ts"]))  # every other column kept
    b = pq.read_table(lab / "s" / "bar_shift" / "bars.parquet")
    assert b.equals(src.slice(1))
    assert EXP["shifted"]["daily_session"] is None  # the server makes no session bars from daily bars either


# ---- each variant is logged once and is no try: a check of a version tries no new idea ----
def robust_events(lab: Path) -> list[dict]:
    return [e for e in records.read(lab) if e.get("kind") == "robust"]


def test_each_variant_is_logged_once_and_is_no_try(intraday):
    lab, rid = intraday
    assert records.logged_tries("toy", lab) == 1
    robustness.write_bars(rid, lab / "s", lab)
    assert [e["params"]["variant"] for e in robust_events(lab)] == list(robustness.RERUN_VARIANTS)
    assert records.logged_tries("toy", lab) == 1
    reruns = {v: str(write_trades(lab / f"{v}.csv", toy_from_parquet(lab / "s" / v / "bars.parquet")))
              for v in robustness.RERUN_VARIANTS}
    doc = robustness.run_rows(rid, "expectancy", 0.0, reruns, lab)
    assert records.logged_tries("toy", lab) == 1
    assert doc["tries"].startswith("1 logged on your machine")
    robustness.run_rows(rid, "sharpe", 0.0, reruns, lab)  # the same variants again: no new row
    assert records.logged_tries("toy", lab) == 1
    assert len(robust_events(lab)) == len(robustness.VARIANTS)
    assert {e["run_key"] for e in robust_events(lab)} == {robustness.variant_key(records.find(rid, lab), v)
                                                          for v in robustness.VARIANTS}
    assert graph.count_line(lab).endswith("1 logged on your machine")
    assert records.find("latest", lab)["run_id"] == rid  # a variant is never the latest version
    assert graph.verify(lab)[0] == 0


def test_a_daily_run_has_no_session_rows_and_they_are_not_counted(daily):
    """The server had this bug once: a session shift on daily bars was counted. Here it is neither made nor logged,
    and the output says why (must-fail: shown red once with the session variants logged on daily bars)."""
    lab, rid = daily
    got = robustness.write_bars(rid, lab / "s", lab)
    assert [w["variant"] for w in got["written"]] == ["bar_shift"]
    assert {s["variant"]: s["reason"] for s in got["skipped"]} == {"session_earlier": robustness.NO_SESSION,
                                                                    "session_later": robustness.NO_SESSION}
    assert not (lab / "s" / "session_earlier").exists()
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, lab)
    assert {s["variant"]: s["reason"] for s in doc["skipped"]} == {
        "session_earlier": robustness.NO_SESSION, "session_later": robustness.NO_SESSION,
        "bar_shift": robustness.NOT_GIVEN.format(v="bar_shift")}
    assert [e["params"]["variant"] for e in robust_events(lab)] == ["bar_shift", "delayed_entry", "start_shift"]
    assert records.logged_tries("orb", lab) == 1
    with pytest.raises(robustness.Refused) as e:
        robustness.run_rows(rid, "expectancy", 0.0, {"session_later": str(lab / "trades.csv")}, lab)
    assert "no session to shift" in e.value.text and "Nothing was computed or logged" in e.value.text
    assert records.logged_tries("orb", lab) == 1


def test_texts_when_not_computed(tmp_path):
    bars = write_daily_bars(tmp_path / "bars.csv", INP["bars"])
    few = records.record("few", "s", trades=write_trades(tmp_path / "few.csv", INP["trades"][:9]), bars=bars,
                         lab=tmp_path)
    assert robustness.run_rows(few, "sharpe", 0.0, None, tmp_path) == {
        "schema": robustness.SCHEMA, "run_id": few, "measure": "sharpe", "bar": 0.0, "computed": False,
        "text": robustness.TOO_FEW_TEXT, "tries": "1 logged on your machine (study s; self-reported)"}
    gap = write_daily_bars(tmp_path / "gap.csv", [b for i, b in enumerate(INP["bars"]) if i != 30])  # trade 4's day
    full = write_trades(tmp_path / "full.csv", INP["trades"])
    bad = records.record("b", "t", trades=full, bars=gap, lab=tmp_path)
    assert robustness.run_rows(bad, "sharpe", 0.0, None, tmp_path)["text"] == robustness.UNALIGNED_TEXT


def test_rows_carry_only_measures_and_counts(intraday):
    lab, rid = intraday
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, lab)
    for r in doc["rows"]:
        assert sorted(r) == ["aboveBar", "label", "trades", "value", "variant"]
    text = json.dumps(doc)
    for bad in ("robust:", "edge", "holds up", "E-value", "the strategy is", "profitable", "guaranteed"):
        assert bad.lower() not in text.lower()


def test_cli_rows_and_bars(intraday):
    lab, rid = intraday
    code, out, _ = run_cli(["robustness", "bars", rid, "--out", str(lab / "s"), "--lab", str(lab)])
    assert code == 0 and len(json.loads(out)["written"]) == 3
    t = write_trades(lab / "bs.csv", toy_from_parquet(lab / "s" / "bar_shift" / "bars.parquet"))
    code, out, _ = run_cli(["robustness", "rows", rid, "--json", "--measure", "win_rate", "--rerun",
                            f"bar_shift={t}", "--lab", str(lab)])
    doc = json.loads(out)
    assert code == 0 and doc["computed"] and doc["measure"] == "win_rate"
    assert [r["variant"] for r in doc["rows"]] == ["delayed_entry", "start_shift", "bar_shift"]
    code, _, err = run_cli(["robustness", "rows", rid, "--json", "--rerun", "delayed_entry=x.csv", "--lab", str(lab)])
    assert code == 2 and "--rerun takes" in err


def test_a_changed_file_is_refused_and_nothing_logged(daily):
    lab, rid = daily
    kept = Path(records.find(rid, lab)["result"]["trades"]["path"])  # KA 3: the lab's own copy
    kept.write_text(kept.read_text() + "\n")
    with pytest.raises(robustness.Refused) as e:
        robustness.run_rows(rid, "expectancy", 0.0, None, lab)
    assert "changed since it was recorded" in e.value.text
    assert robust_events(lab) == []
