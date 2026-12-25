# SPDX-License-Identifier: MIT
"""Each family-shaped generator plants its stated effect and reproduces from its seed; the drills move the
stated quantity. Synthetic data only.

Two kinds of check per generator:
- exact: the planted mean of each day uses only what was published the day before (or at the event's close), and the
  published prices carry the stated structure, to the rounding of a 2-decimal price;
- statistical: the stated effect, estimated from the published data alone, lies within 4 standard errors of the
  stated value (two-sided normal tail 6e-5), and is at least 5 standard errors from zero, so the plant is unambiguous;
  with the effect off, or after a regime break, the estimate lies within 4 standard errors of zero.
Every case runs on 3 fixed seeds, so a pass is not one lucky draw."""
from __future__ import annotations

import io
import json

import numpy as np
import pyarrow.parquet as pq
import pytest

from quantwright import card, cli, costs, simfamilies as sf, simidx

SEEDS = (0, 1, 2)
K = 4.0          # the tolerance in standard errors (see the module docstring)
SEPARATION = 5.0


def rets(close):
    return close[..., 1:] / close[..., :-1] - 1.0


def ar1(x):
    x = x - x.mean()
    phi = (x[1:] @ x[:-1]) / (x[:-1] @ x[:-1])
    return phi, np.sqrt((1 - phi * phi) / (len(x) - 1))


# ---------- estimators on the published data only ----------

def pairs_fit(m, lo, hi):
    la, lb = np.log(m["close"])
    X = np.vstack([np.ones(hi - lo), lb[lo:hi]]).T
    a, b = np.linalg.lstsq(X, la[lo:hi], rcond=None)[0]
    return b, la - a - b * lb


def xs_slope(m, lo, hi):
    r, sig = rets(m["close"]), m["signal"]
    idx = {s: i for i, s in enumerate(m["symbols"])}
    dates = {str(d): t for t, d in enumerate(m["session_date"])}
    delist_day = {(idx[d["symbol"]], dates[d["last_date"]]) for d in m["planted"]["delisted"]}
    slopes = []
    for t in range(max(lo, 1), hi):
        x, y = sig[:, t - 1], r[:, t - 1]
        ok = ~np.isnan(x) & ~np.isnan(y)
        for i, d in delist_day:
            if d == t:
                ok[i] = False                     # the delisting return is its own stated event, not the signal's
        xc = x[ok] - x[ok].mean()
        slopes.append((xc @ (y[ok] - y[ok].mean())) / (xc @ xc))
    s = np.array(slopes)
    return s.mean(), s.std(ddof=1) / np.sqrt(len(s))


def carry_share(m, lo, hi):
    r, x = rets(m["close"]), m["carry"][:, :-1] / 252.0
    x, y = x[:, max(lo, 1) - 1:hi - 1].ravel(), r[:, max(lo, 1) - 1:hi - 1].ravel()
    g = (x @ y) / (x @ x)
    e = y - g * x
    return g, np.sqrt(e @ e / (len(y) - 1) / (x @ x))


def event_drift(m, lo, hi):
    r, ev, w = rets(m["close"][0]), m["events"], m["planted"]["window_days"]
    c = np.array([s * r[e:e + w].sum() for e, s in zip(ev["index"], ev["surprise"]) if lo <= e < hi])
    return c.mean(), c.std(ddof=1) / np.sqrt(len(c))


def planted_ok(est, se, stated):
    return abs(est - stated) <= K * se and abs(stated) >= SEPARATION * se


def null_ok(est, se):
    return abs(est) <= K * se


# ---------- pairs ----------

@pytest.mark.parametrize("seed", SEEDS)
def test_pairs_plant_the_hedge_ratio_and_half_life(seed):
    m = sf.pairs(seed)
    assert m["label"] == "synthetic, not market data" and m["symbols"] == ["SIM-PAIR-A", "SIM-PAIR-B"]
    A, B = m["close"]
    la = m["truth"]["alpha"] + 1.5 * np.log(B) + m["truth"]["spread"]
    # exact up to the 2-decimal rounding of A and B: |d log| <= 0.005 / price on each leg
    bound = 0.005 / (A.min() - 0.005) + 1.5 * 0.005 / (B.min() - 0.005)
    assert np.abs(np.log(A) - la).max() <= bound
    b, res = pairs_fit(m, 0, 1500)
    phi, se = ar1(res)
    # the hedge ratio is super-consistent; 0.05 is about 6 of its autocorrelation-adjusted standard errors here
    assert abs(b - 1.5) <= 0.05
    assert planted_ok(phi, se, m["planted"]["ar1"])
    assert m["planted"]["ar1"] == 0.5 ** 0.1


@pytest.mark.parametrize("seed", SEEDS)
def test_pairs_regime_break_drill_makes_the_spread_a_random_walk(seed):
    m = sf.pairs(seed, break_at=1000)
    assert m["planted"]["break_at"] == 1000
    assert (m["truth"]["ar1_by_day"][:1000] < 1).all() and (m["truth"]["ar1_by_day"][1000:] == 1).all()
    b, res = pairs_fit(m, 0, 1000)
    phi_before, se = ar1(res[:1000])
    phi_after, _ = ar1(res[1000:])
    assert planted_ok(phi_before, se, 0.5 ** 0.1)
    # a random walk's AR(1) estimate: n(phi - 1) is above -20 with probability > 99% at n = 500 (Dickey-Fuller with a
    # constant); -20 / 500 = 0.04, so the stated move is from 0.933 to at least 0.96
    assert phi_after >= 0.96


@pytest.mark.parametrize("seed", SEEDS)
def test_pairs_effect_off_never_reverts(seed):
    m = sf.pairs(seed, effect=False)
    assert m["planted"]["ar1"] == 1.0 and m["planted"]["hedge_ratio"] is None
    _, res = pairs_fit(m, 0, 1500)
    assert ar1(res)[0] >= 0.96


# ---------- cross-section with delistings ----------

@pytest.mark.parametrize("seed", SEEDS)
def test_cross_section_plants_the_slope_from_yesterdays_signal_only(seed):
    m = sf.cross_section(seed)
    alive = m["truth"]["alive"]
    # exact: today's planted mean is slope x the signal published at yesterday's close, nothing later
    live = alive[:, 1:]
    assert np.array_equal(m["truth"]["planted_mean"][:, 1:][live], 0.0005 * m["signal"][:, :-1][live])
    est, se = xs_slope(m, 1, 1260)
    assert planted_ok(est, se, m["planted"]["slope"])


@pytest.mark.parametrize("seed", SEEDS)
def test_cross_section_delists_on_the_stated_dates_at_the_stated_return(seed):
    m = sf.cross_section(seed)
    dl = m["planted"]["delisted"]
    assert len(dl) == round(0.15 * 200) == 30
    idx = {s: i for i, s in enumerate(m["symbols"])}
    dates = [str(d) for d in m["session_date"]]
    for d in dl:
        i, t = idx[d["symbol"]], dates.index(d["last_date"])
        row = m["close"][i]
        assert np.isfinite(row[:t + 1]).all() and np.isnan(row[t + 1:]).all() and t + 1 < len(row)
        c0, c1 = row[t - 1], row[t]
        # rounding bound on a ratio of two 2-decimal prices
        assert abs(c1 / c0 - (1 + d["delisting_return"])) <= 0.005 * (1 + abs(1 + d["delisting_return"])) / (c0 - 0.005)
    survivors = [i for i in range(200) if np.isfinite(m["close"][i, -1])]
    assert len(survivors) == 170


@pytest.mark.parametrize("seed", SEEDS)
def test_cross_section_null_and_regime_break(seed):
    est, se = xs_slope(sf.cross_section(seed, effect=False), 1, 1260)
    assert null_ok(est, se)
    m = sf.cross_section(seed, break_at=630)
    before, after = xs_slope(m, 1, 630), xs_slope(m, 631, 1260)
    assert planted_ok(*before, 0.0005) and null_ok(*after)


# ---------- carry ----------

@pytest.mark.parametrize("seed", SEEDS)
def test_carry_plants_its_share_from_yesterdays_rate_only(seed):
    m = sf.carry(seed)
    want = np.zeros_like(m["carry"])
    want[:, 1:] = 1.0 * m["carry"][:, :-1] / 252.0
    assert np.array_equal(m["truth"]["planted_mean"], want)
    # the published index is the truth's returns compounded, to its 4-decimal rounding
    assert np.abs(rets(m["close"]) - m["truth"]["returns"][:, 1:]).max() <= 2 * 0.00005 / (m["close"].min() - 0.00005)
    assert planted_ok(*carry_share(m, 1, 2520), m["planted"]["share"])


@pytest.mark.parametrize("seed", SEEDS)
def test_carry_null_and_regime_break(seed):
    assert null_ok(*carry_share(sf.carry(seed, effect=False), 1, 2520))
    m = sf.carry(seed, break_at=1260)
    # the half-sample estimate has twice the variance; separation is then about 4 to 6 standard errors, so here the
    # check is the stated value within K standard errors, and the after-break estimate within K of zero
    g, se = carry_share(m, 1, 1260)
    assert abs(g - 1.0) <= K * se and null_ok(*carry_share(m, 1261, 2520))
    assert (m["truth"]["planted_mean"][:, 1261:] == 0).all()


# ---------- events ----------

@pytest.mark.parametrize("seed", SEEDS)
def test_events_plant_the_signed_drift_after_the_published_surprise(seed):
    m = sf.events(seed)
    ev, w = m["events"], 5
    pm = m["truth"]["planted_mean"]
    want = np.zeros_like(pm)
    for e, s in zip(ev["index"], ev["surprise"]):
        want[e + 1:e + 1 + w] = s * 0.02 / w           # never on the event day itself: the sign is known at its close
    assert np.array_equal(pm, want)
    assert len(ev["index"]) == 120 and (np.diff(ev["index"]) >= w + 1).all()
    assert planted_ok(*event_drift(m, 0, 2520), m["planted"]["signed_drift"])


@pytest.mark.parametrize("seed", SEEDS)
def test_events_null_and_regime_break(seed):
    assert null_ok(*event_drift(sf.events(seed, effect=False), 0, 2520))
    m = sf.events(seed, break_at=1260)
    est, se = event_drift(m, 0, 1260)
    assert abs(est - 0.02) <= K * se and null_ok(*event_drift(m, 1260, 2520))
    assert (m["truth"]["planted_mean"][1261:] == 0).all()


# ---------- every generator: seed, label, files ----------

@pytest.mark.parametrize("kind", sf.KINDS)
def test_reproduces_from_its_seed(kind):
    g = sf.GENERATORS[kind]
    a, b, c = g(5), g(5), g(6)
    assert np.array_equal(a["close"], b["close"], equal_nan=True) and a["planted"] == b["planted"]
    assert not np.array_equal(a["close"], c["close"], equal_nan=True)
    assert a["label"] == "synthetic, not market data"


@pytest.mark.parametrize("kind", sf.KINDS)
def test_cli_writes_the_market_labelled_and_without_the_truth(kind, tmp_path):
    out = io.StringIO()
    for run in ("a", "b"):
        assert cli.main(["sim-market", kind, "--seed", "9", "--out", str(tmp_path / run)], cli.Deps(out=out, err=out)) == 0
    assert out.getvalue().count("synthetic, not market data") == 2
    meta = json.loads((tmp_path / "a" / "SIM.json").read_text())
    assert meta["label"] == "synthetic, not market data" and "truth" not in meta and "planted" not in meta
    assert (tmp_path / "a" / "SIM.json").read_bytes() == (tmp_path / "b" / "SIM.json").read_bytes()
    assert (tmp_path / "a" / "panel.parquet").read_bytes() == (tmp_path / "b" / "panel.parquet").read_bytes()
    assert set(pq.read_table(tmp_path / "a" / "panel.parquet").column_names) >= {"session_date", "symbol", "close"}


def test_cli_null_and_break_flags_and_a_bad_break_is_refused(tmp_path):
    out = io.StringIO()
    assert cli.main(["sim-market", "events", "--no-effect", "--out", str(tmp_path / "n")], cli.Deps(out=out, err=out)) == 0
    assert "planted effect off" in out.getvalue()
    assert cli.main(["sim-market", "carry", "--break-at", "99999", "--out", str(tmp_path / "x")],
                    cli.Deps(out=out, err=out)) != 0
    assert "Nothing was counted" in out.getvalue()


def test_events_file_says_when_each_surprise_was_known(tmp_path):
    m = sf.events(3)
    sf.write(m, tmp_path)
    t = pq.read_table(tmp_path / "events.parquet").to_pydict()
    assert t["available_at"][0].endswith(("-05:00", "-04:00")) and "T16:00:00" in t["available_at"][0]
    assert len(t["surprise"]) == 120


# ---------- the cost-spike drill ----------

def _trades(dates, close):
    ns = (dates.astype("datetime64[ns]").astype(np.int64) + 20 * 3600 * 10 ** 9)   # 20:00 UTC: inside the date
    i = np.arange(0, len(dates) - 4, 3)
    return {"entry_ts": ns[i], "exit_ts": ns[i + 3], "entry_price": close[i], "exit_price": close[i + 3],
            "side": np.where(i % 2 == 0, 1.0, -1.0), "qty": (i % 3 + 1).astype(float)}


def _inside(spike, d, ts):
    return spike["inside"][np.searchsorted(d, (ts // 86_400_000_000_000).astype("datetime64[D]"))]


def drill_moved_as_stated(tr, d, base_column, spiked_column, spike, mult) -> bool:
    """The drill's check: the net result moved by exactly the stated amount (1e-9 relative), and only on trades with a
    side inside the window."""
    c = costs.parse({"spread": {"column": "spread"}})
    before = card.net_pnl(sf.attach_spread(tr, d, base_column), c, None, mult)
    after = card.net_pnl(sf.attach_spread(tr, d, spiked_column), c, None, mult)
    stated = sf.stated_cost_change(tr, d, spike, mult)
    out = ~(_inside(spike, d, tr["entry_ts"]) | _inside(spike, d, tr["exit_ts"]))
    return abs((after.sum() - before.sum()) - stated) <= 1e-9 * max(1.0, abs(stated)) and \
        np.array_equal(after[out], before[out])


@pytest.mark.parametrize("factor", [4.0, 0.5])
def test_cost_spike_moves_the_net_result_by_exactly_the_stated_amount(factor):
    bars = simidx.market(7, "2024-01-01", "2024-12-31")
    d = bars["session_date"]
    tr = _trades(d, bars["close"])
    spike = sf.cost_spike(d, 0.25, "2024-03-01", "2024-04-01", factor)
    assert spike["label"] == "synthetic, not market data"
    assert spike["planted"]["extra_per_side"] == (factor - 1) * 0.25
    # the window is [start, end): March 2024's 21 weekdays, not April 1st
    assert [str(x) for x in d[spike["inside"]]] == [str(x) for x in d if "2024-03-01" <= str(x) < "2024-04-01"]
    assert spike["inside"].sum() == 21
    # the stated change, by hand: each side dated inside the window pays (factor - 1) x 0.25 x qty x 5 more
    def day(ts):
        return str((ts // 86_400_000_000_000).astype("datetime64[D]"))
    hand = -sum((factor - 1) * 0.25 * q * 5.0 for side in ("entry_ts", "exit_ts")
                for ts, q in zip(tr[side], tr["qty"]) if "2024-03-01" <= day(ts) < "2024-04-01")
    assert hand != 0 and abs(sf.stated_cost_change(tr, d, spike, 5.0) - hand) <= 1e-9 * abs(hand)
    assert drill_moved_as_stated(tr, d, np.full(len(d), 0.25), spike["spread"], spike, 5.0)


def test_must_fail_a_spike_that_misses_its_window_is_caught():
    bars = simidx.market(7, "2024-01-01", "2024-12-31")
    d = bars["session_date"]
    tr = _trades(d, bars["close"])
    spike = sf.cost_spike(d, 0.25, "2024-03-01", "2024-04-01", 4.0)
    shifted = np.roll(spike["spread"], 5)                                   # the spike lands a week late
    assert not drill_moved_as_stated(tr, d, np.full(len(d), 0.25), shifted, spike, 5.0)
    assert not drill_moved_as_stated(tr, d, np.full(len(d), 0.25), np.full(len(d), 0.25), spike, 5.0)
