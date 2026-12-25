# SPDX-License-Identifier: MIT
"""The regime rows, the matched-entry rows, and the iid and regime Monte Carlo bands beside the card's reshuffle band. Each equals a slow reference written
out below from the definitions; each regime label is known at entry (with a look-ahead labeller that must fail); all
are seeded and reproducible; and none of them is logged as a try, so the count rises by exactly what re-ran.
Synthetic bars from a seeded generator, not market data."""
from __future__ import annotations

import csv
import json
import math
import statistics
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quantwright import card, records, robustness

NS = 10**9
DAY = 86400 * NS
COST = 0.0006
MEASURES = list(robustness.MEASURES)


# ---- fixtures: seeded synthetic bars with calm and wild stretches, and a toy strategy on them ----
def synth_closes(n: int, seed: int = 11) -> np.ndarray:
    g = np.random.default_rng(seed)
    sd = np.where((np.arange(n) // 120) % 2 == 0, 0.006, 0.02)  # calm and wild stretches of 120 bars
    drift = np.where((np.arange(n) // 200) % 2 == 0, 0.0008, -0.0006)
    return 50.0 * np.exp(np.cumsum(drift + sd * g.standard_normal(n)))


def daily_bars(n: int = 700) -> list[dict]:
    c = synth_closes(n)
    o = np.r_[c[0], c[:-1]] * (1 + 0.001 * np.sin(np.arange(n)))
    d0 = np.datetime64("2019-01-01")
    return [{"date": str(d0 + np.timedelta64(i, "D")), "open": float(o[i]), "high": float(max(o[i], c[i]) * 1.002),
             "low": float(min(o[i], c[i]) * 0.998), "close": float(c[i]), "volume": 1000.0} for i in range(n)]


def intraday_bars(days: int = 260, per_day: int = 6) -> list[dict]:
    c = synth_closes(days * per_day, seed=5)
    o = np.r_[c[0], c[:-1]]
    d0 = np.datetime64("2020-01-01T09:30:00", "ns")
    out = []
    for i in range(days * per_day):
        t = d0 + np.timedelta64(i // per_day, "D") + np.timedelta64(i % per_day, "h")
        out.append({"ts": int(t.astype(np.int64)), "open": float(o[i]), "high": float(max(o[i], c[i])),
                    "low": float(min(o[i], c[i])), "close": float(c[i]), "volume": 1000.0})
    return out


def toy_trades(bars: list[dict], key: str, every: int = 4, hold: int = 3) -> list[dict]:
    """One trade every `every` bars, held `hold` bars, sides alternating, in and out at the open, cost COST."""
    out, i, side = [], 2, 1
    while i + hold < len(bars):
        ep, xp = bars[i]["open"], bars[i + hold]["open"]
        out.append({"entry": bars[i][key], "exit": bars[i + hold][key], "side": side, "entry_price": ep,
                    "exit_price": xp, "net": side * (xp / ep - 1) - COST, "ei": i, "xi": i + hold})
        i += every
        side = -side
    return out


def cheat_trades(bars: list[dict], key: str, hold: int = 3) -> list[dict]:
    """A strategy that knows the next `hold` bars: it takes the side of the move it already knows."""
    out = []
    for i in range(2, len(bars) - hold, 4):
        ep, xp = bars[i]["open"], bars[i + hold]["open"]
        side = 1 if xp > ep else -1
        out.append({"entry": bars[i][key], "exit": bars[i + hold][key], "side": side, "entry_price": ep,
                    "exit_price": xp, "net": side * (xp / ep - 1) - COST, "ei": i, "xi": i + hold})
    return out


def write_daily(path: Path, bars: list[dict]) -> Path:
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["session_date", "open", "high", "low", "close", "volume"])
        for b in bars:
            w.writerow([b["date"], repr(b["open"]), repr(b["high"]), repr(b["low"]), repr(b["close"]), b["volume"]])
    return path


def write_intraday(path: Path, bars: list[dict]) -> Path:
    pq.write_table(pa.table({"ts": pa.array([b["ts"] for b in bars], pa.int64()),
                             **{k: pa.array([b[k] for b in bars]) for k in ("open", "high", "low", "close", "volume")}}),
                   path)
    return path


def write_trades(path: Path, trades: list[dict]) -> Path:
    def when(v):
        return str(np.datetime64(v, "ns"))[:19] if isinstance(v, int) else v
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "pnl"])
        for t in trades:
            w.writerow([when(t["entry"]), when(t["exit"]), "long" if t["side"] > 0 else "short", 1,
                        repr(t["entry_price"]), repr(t["exit_price"]), repr(t["net"] * t["entry_price"])])
    return path


@pytest.fixture
def daily(tmp_path):
    bars = daily_bars()
    trades = toy_trades(bars, "date")
    rid = records.record("toy v1", "toy", trades=write_trades(tmp_path / "trades.csv", trades),
                         bars=write_daily(tmp_path / "bars.csv", bars), lab=tmp_path)
    return tmp_path, rid, bars, trades


def loaded(lab: Path, rid: str):
    ev, tp, bp = robustness._recorded(rid, lab)
    _, b = robustness.read_bars(bp)
    tr = robustness.trade_returns(tp)
    return tr, b, robustness._index(b["t"], tr["entry_ts"]), robustness._index(b["t"], tr["exit_ts"])


# ---- the slow references, from the definitions ----
def ref_day_labels(times_ns: list[int], closes: list[float]) -> tuple[list, list]:
    days = sorted({t // DAY for t in times_ns})
    last = {}
    for t, c in zip(times_ns, closes):
        last[t // DAY] = c  # bars in time order: the day's last bar wins
    dc = [last[d] for d in days]
    ret = [math.nan] + [dc[d] / dc[d - 1] - 1 for d in range(1, len(dc))]
    vol_l, trend_l, past = {}, {}, []
    for d in range(len(dc)):
        v = statistics.stdev(ret[d - 20:d]) if d >= 21 else math.nan
        if not math.isnan(v):
            if len(past) >= 60:
                lo, hi = statistics.quantiles(past, n=3, method="inclusive")
                vol_l[days[d]] = "low" if v <= lo else ("high" if v > hi else "mid")
            past.append(v)
        if d >= 51:
            trend_l[days[d]] = "up" if dc[d - 1] > dc[d - 51] else "down"
    return [vol_l.get(t // DAY) for t in times_ns], [trend_l.get(t // DAY) for t in times_ns]


def ref_measure(r: list[float], m: str) -> float:
    if m == "net_return":
        return math.fsum(r)
    if m == "expectancy":
        return math.fsum(r) / len(r)
    if m == "sharpe":
        sd = statistics.stdev(r)
        return statistics.fmean(r) / sd if sd > 0 else math.nan
    if m == "win_rate":
        return sum(x > 0 for x in r) / len(r)
    if m == "profit_factor":
        w, lo = math.fsum(x for x in r if x > 0), -math.fsum(x for x in r if x < 0)
        return w / lo if lo > 0 else (math.inf if w > 0 else 0.0)
    eq, peak, worst = 0.0, 0.0, 0.0
    for x in r:
        eq += x
        peak = max(peak, eq)
        worst = min(worst, eq - peak)
    return worst


def close_to(a, b) -> bool:
    if a is None or b is None or math.isinf(a) or math.isinf(b):
        return a == b
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


# ---- 1. regime labels: equal the reference, and known at entry ----
@pytest.mark.parametrize("kind", ["daily", "intraday"])
def test_regime_labels_equal_the_slow_reference(kind):
    if kind == "daily":
        bars = daily_bars()
        t = [int(np.datetime64(b["date"], "ns").astype(np.int64)) for b in bars]
    else:
        bars = intraday_bars()
        t = [b["ts"] for b in bars]
    c = [b["close"] for b in bars]
    vol, trend = robustness.day_regimes({"t": np.array(t, dtype=np.int64), "close": np.array(c)})
    rv, rt = ref_day_labels(t, c)
    assert vol == rv and trend == rt
    assert {"low", "mid", "high"} <= set(vol) and {"up", "down"} <= set(trend) and None in vol
    if kind == "intraday":  # every bar of a day has that day's label
        for i in range(1, len(t)):
            if t[i] // DAY == t[i - 1] // DAY:
                assert (vol[i], trend[i]) == (vol[i - 1], trend[i - 1])


def lookahead_problems(labeller, bars: dict, cuts=(90, 150, 333, 501, 640)) -> list[int]:
    """The cut days where a bar's label changed when every close from its own day on was replaced: a label read
    from its own day or later is not known at entry."""
    day = bars["t"] // DAY
    days = np.unique(day)
    vol0, trend0 = labeller(bars)
    bad = []
    for k in cuts:
        later = day >= days[k]
        junk = np.where(later, bars["close"] * np.exp(np.random.default_rng(k).normal(0, 0.2, len(day))),
                        bars["close"])
        vol1, trend1 = labeller({"t": bars["t"], "close": junk})
        at = np.flatnonzero(day == days[k])
        if any((vol0[i], trend0[i]) != (vol1[i], trend1[i]) for i in at):
            bad.append(k)
    return bad


def test_regime_label_is_known_at_entry_and_a_lookahead_labeller_fails():
    """Look-ahead must-fail: the label of a bar on day k reads only days before k. The same check on a
    labeller that reads the entry day's own close fails it."""
    b = daily_bars()
    bars = {"t": np.array([int(np.datetime64(x["date"], "ns").astype(np.int64)) for x in b], dtype=np.int64),
            "close": np.array([x["close"] for x in b])}
    assert lookahead_problems(robustness.day_regimes, bars) == []

    def peeking(bs):  # each (daily) bar given the next day's label: it reads its own day's close
        vol, trend = robustness.day_regimes(bs)
        return vol[1:] + [None], trend[1:] + [None]
    assert lookahead_problems(peeking, bars) != []


# ---- 2. regime rows ----
@pytest.mark.parametrize("measure", MEASURES)
def test_regime_rows_equal_the_slow_reference(daily, measure):
    lab, rid, bars, trades = daily
    doc = robustness.run_rows(rid, measure, 0.0, None, lab)
    t = [int(np.datetime64(b["date"], "ns").astype(np.int64)) for b in bars]
    rv, rt = ref_day_labels(t, [b["close"] for b in bars])
    of = {"vol": rv, "trend": rt}
    got = doc["regimes"]
    assert got["logged"] is False and got["text"] == robustness.REGIME_TEXT
    assert [(r["split"], r["regime"]) for r in got["rows"]] == list(robustness.REGIME_ROWS)
    for r in got["rows"]:
        mine = [x["net"] for x in trades if of[r["split"]][x["ei"]] == r["regime"]]
        assert r["trades"] == len(mine) >= 10
        want = ref_measure(mine, measure)
        assert close_to(r["value"], want) if r["value"] is not None else math.isinf(want)  # inf is written as null
        assert r["aboveBar"] == (ref_measure(mine, measure) > 0.0)
    assert got["no_regime"] == {s: sum(of[s][x["ei"]] is None for x in trades) for s in of}
    assert sum(r["trades"] for r in got["rows"] if r["split"] == "vol") + got["no_regime"]["vol"] == len(trades)


def test_a_regime_under_the_floor_says_too_few_trades(tmp_path):
    bars = daily_bars()
    trades = [x for x in toy_trades(bars, "date") if x["ei"] < 110]  # under 10 trades after the 81-day warm-up
    rid = records.record("few", "s", trades=write_trades(tmp_path / "t.csv", trades),
                         bars=write_daily(tmp_path / "b.csv", bars), lab=tmp_path)
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, tmp_path)
    few = [r for r in doc["regimes"]["rows"] if r["trades"] < 10]
    assert few and all(r["value"] is None and r["aboveBar"] is None and
                       r["text"] == robustness.REGIME_FEW.format(n=r["trades"]) for r in few)
    assert doc["matched_entry"]["value"] is None and doc["matched_entry"]["trades"] < 10


# ---- 3. matched-entry rows ----
def ref_matched(bars: list[dict], trades: list[dict], cell: list, measure: str, seed: int, draws: int) -> dict:
    o, c = [b["open"] for b in bars], [b["close"] for b in bars]
    keep, cands = [], []
    for x in trades:
        g = cell[x["ei"]]
        if g is None:
            continue
        h = x["xi"] - x["ei"]
        js = [j for j in range(len(bars)) if cell[j] == g and j + h < len(bars) and o[j] > 0
              and (o[j + h] if h else c[j]) > 0]
        keep.append(x)
        cands.append(js)
    rng = np.random.default_rng(seed)
    base = []
    for _ in range(draws):
        r = []
        for x, js in zip(keep, cands):
            j = js[int(rng.random() * len(js))]
            h = x["xi"] - x["ei"]
            r.append(x["side"] * ((o[j + h] if h else c[j]) / o[j] - 1) - COST)
        base.append(ref_measure(r, measure))
    base = sorted(v for v in base if not math.isnan(v))
    v = ref_measure([x["net"] for x in keep], measure)

    def rank(p):  # nearest rank
        return base[max(0, math.ceil(p / 100 * len(base)) - 1)]
    pct = 100 * (sum(b < v for b in base) + 0.5 * sum(b == v for b in base)) / len(base)
    return {"trades": len(keep), "value": v, "p5": rank(5), "p50": rank(50), "p95": rank(95), "pct": pct,
            "draws": len(base)}


@pytest.mark.parametrize("measure", ["expectancy", "sharpe", "win_rate", "profit_factor", "max_drawdown"])
def test_matched_entry_equals_the_slow_reference(daily, measure):
    lab, rid, bars, trades = daily
    tr, b, ei, xi = loaded(lab, rid)
    vol, trend = robustness.day_regimes(b)
    cell = [None if a is None or z is None else (a, z) for a, z in zip(vol, trend)]
    got = robustness.matched_entry(tr, b, ei, xi, cell, measure, seed=7, draws=200)
    ref = ref_matched(bars, trades, cell, measure, 7, 200)
    assert got["trades"] == ref["trades"] >= 10 and got["no_regime"] == len(trades) - ref["trades"]
    assert got["draws"] == ref["draws"] and got["seed"] == 7 and got["logged"] is False
    for k, r in (("value", "value"), ("baseline_p5", "p5"), ("baseline_p50", "p50"), ("baseline_p95", "p95"),
                 ("percentile", "pct")):
        assert close_to(got[k], ref[r]), (k, got[k], ref[r])
    if math.isfinite(ref["value"]) and math.isfinite(ref["p50"]):
        assert close_to(got["difference"], ref["value"] - ref["p50"])


def test_matched_entry_is_seeded_and_ranks_a_cheat_at_the_top(tmp_path, daily):
    lab, rid, bars, _ = daily
    a = robustness.run_rows(rid, "expectancy", 0.0, None, lab)["matched_entry"]
    assert robustness.run_rows(rid, "expectancy", 0.0, None, lab)["matched_entry"] == a
    assert a["seed"] == robustness.SEED and a["draws"] == robustness.MATCHED_DRAWS
    other = robustness.run_rows(rid, "expectancy", 0.0, None, lab, seed=99)["matched_entry"]
    assert other["baseline_p50"] != a["baseline_p50"] and other["value"] == a["value"]
    cheat = records.record("cheat", "c", trades=write_trades(tmp_path / "cheat.csv", cheat_trades(bars, "date")),
                           bars=lab / "bars.csv", lab=lab)
    c = robustness.run_rows(cheat, "expectancy", 0.0, None, lab)["matched_entry"]
    assert c["percentile"] == 100.0 and c["difference"] > 0  # it knew the future; random entries can't


# ---- 4. the iid and regime Monte Carlo ----
def ref_band(vals: list[float], seed: int, method: str, strata=None) -> dict:
    n = len(vals)
    sims = min(card.MC_RESHUFFLES, max(100, int(5e6 // n)))
    rng = np.random.default_rng(seed)
    draws = [[0.0] * n for _ in range(sims)]
    if method == "iid":
        for p in range(sims):
            for t, i in enumerate(rng.integers(0, n, size=n)):
                draws[p][t] = vals[i]
    else:
        for g in dict.fromkeys(strata):
            at = [t for t in range(n) if strata[t] == g]
            picks = rng.integers(0, len(at), size=(sims, len(at)))
            for p in range(sims):
                for t, i in zip(at, picks[p]):
                    draws[p][t] = vals[at[i]]
    paths = []
    for d in draws:
        run, path = 0.0, [0.0]
        for x in d:
            run += x
            path.append(run)
        paths.append(path)
    xs = list(range(0, n + 1, max(1, n // 200)))
    cols = np.array(paths)[:, xs]
    return {"x": xs, "sims": sims, "draws": draws,
            **{f"p{q}": list(np.percentile(cols, q, axis=0)) for q in (5, 50, 95)}}


def test_iid_and_regime_bands_equal_the_slow_reference(daily):
    lab, rid, _, _ = daily
    tr, b, ei, _ = loaded(lab, rid)
    vol, trend = robustness.day_regimes(b)
    cell = [None if a is None or z is None else (a, z) for a, z in zip(vol, trend)]
    mc = robustness.monte_carlo(tr, ei, cell, seed=3)
    vals = [100 * float(x) for x in tr["net"]]
    strata = ["/".join(cell[i]) if cell[i] else "none" for i in ei]
    assert mc["logged"] is False
    for method, st in (("iid", None), ("regime", strata)):
        got, ref = mc[method], ref_band(vals, 3, method, st)
        assert got["method"] == method and got["seed"] == 3 and got["paths"] == ref["sims"] and got["x"] == ref["x"]
        assert got["y_unit"] == robustness.MC_UNIT and "not a forecast" in got["label"]
        for q in ("p5", "p50", "p95"):
            assert got[q] == pytest.approx(ref[q], rel=1e-9, abs=1e-9)
        if method == "regime":  # every step drew from its own regime's trades
            pool = {g: {vals[t] for t in range(len(vals)) if strata[t] == g} for g in set(strata)}
            assert all(d[t] in pool[strata[t]] for d in ref["draws"][:50] for t in range(len(vals)))
    assert mc["iid"]["p95"][-1] > mc["iid"]["p5"][-1]  # unlike the reshuffle, iid totals spread
    assert robustness.monte_carlo(tr, ei, cell, seed=3) == mc  # seeded
    assert robustness.monte_carlo(tr, ei, cell, seed=4)["iid"]["p50"] != mc["iid"]["p50"]


def test_the_cards_reshuffle_band_is_unchanged_by_the_new_methods():
    v = np.random.default_rng(1).normal(0.1, 1, 60)
    band = card.mc_band(v, "Equity (R)", card.MC_SEED)
    assert list(band) == ["x_unit", "y_unit", "seed", "reshuffles", "x", "p5", "p50", "p95", "label"]
    assert band["label"] == "reshuffles of your past trades, not a forecast"
    assert band["p5"][-1] == pytest.approx(band["p95"][-1], abs=1e-9)  # a reshuffle always ends at the same total
    assert card.mc_band(v[:9], "Equity (R)", 1) is None


# ---- 5. what re-ran is logged, and is no try ----
def robust_events(lab: Path) -> list[dict]:
    return [e for e in records.read(lab) if e.get("kind") == "robust"]


def test_what_reran_is_logged_and_adds_no_try(daily):
    """The regime rows, the matched entries and the Monte Carlo re-run nothing, so they
    aren't logged; the variants that ran (delayed entry, start shift, each re-run given) are, once each. None is a try."""
    lab, rid, _, _ = daily
    assert records.logged_tries("toy", lab) == 1
    doc = robustness.run_rows(rid, "expectancy", 0.0, None, lab)
    ran = {r["variant"] for r in doc["rows"]}
    assert ran == {"delayed_entry", "start_shift"}
    assert doc["regimes"]["rows"] and doc["matched_entry"]["value"] is not None and doc["monte_carlo"]["iid"]
    assert records.logged_tries("toy", lab) == 1
    assert sorted(e["params"]["variant"] for e in robust_events(lab)) == sorted(ran)
    robustness.write_bars(rid, lab / "s", lab)  # bar_shift (daily: no session variants)
    assert records.logged_tries("toy", lab) == 1
    robustness.run_rows(rid, "sharpe", 0.0, None, lab, seed=5)  # again, another measure and seed: nothing new ran
    assert records.logged_tries("toy", lab) == 1


def test_the_new_parts_carry_only_measures_counts_and_seeds(daily):
    lab, rid, _, _ = daily
    doc = robustness.run_rows(rid, "profit_factor", 0.0, None, lab)
    json.dumps(doc, allow_nan=False)  # inf and NaN written as null
    for r in doc["regimes"]["rows"]:
        assert set(r) <= {"split", "regime", "label", "trades", "value", "aboveBar", "text"}
    assert set(doc["matched_entry"]) <= {"label", "trades", "no_regime", "seed", "logged", "value", "baseline_p5",
                                         "baseline_p50", "baseline_p95", "difference", "percentile", "draws", "text"}
    text = json.dumps({k: doc[k] for k in ("regimes", "matched_entry", "monte_carlo")}).lower()
    for bad in ("edge", "holds up", "e-value", "the strategy is", "profitable", "guaranteed", "certified",
                "certificate", "uncontaminated", "verified safe"):
        assert bad not in text
