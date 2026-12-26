# SPDX-License-Identifier: MIT
"""The court kernel: the values worked out in its spec, the type-I gates on seeded
synthetic null paths and the shipped vectors, and the guards that keep one e-value method everywhere.
Seeded synthetic data only."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from helpers import same_result
from quantwright import card, court, records, validate, vectors
from quantwright.util import Refused

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "vectors"


# ---------- section 5's expected values ----------

def test_kernel_and_rho_equal_section_5():
    assert round(court.log_mix(10, 50, 5), 6) == 0.310336
    assert round(court.log_mix(-3, 50, 5), 6) == -1.494254
    assert round(court.LN40, 6) == 3.688879
    assert round(court.rho(0.3, 1.5), 6) == 19.475922
    assert round(court.rho_for(100), 6) == 12.600561


def test_ln_phi_is_exact_to_1e_13_with_no_asymptotic_branch():
    """The continued fraction for every u < -2; the old asymptotic below -5 was off by 7.9e-4."""
    for u in np.linspace(-37, 40, 7701):
        want = math.log(0.5 * math.erfc(-float(u) / math.sqrt(2)))
        assert abs(court.ln_phi(float(u)) - want) <= 1e-13 * max(1.0, abs(want)), u
    assert abs(court.ln_phi(-5.0) - (-15.064998393988727)) <= 1e-12        # scipy log_ndtr(-5)
    assert abs(court.ln_phi(-40.0) - (-804.6084420137538)) <= 1e-12        # scipy log_ndtr(-40)


def test_block_vector_equals_section_5():
    s = court.sums_of([{"y": y, "k": k} for y, k in zip([3, -2, 4.5, 1, -1.5, 2, 0.5, 3.5, -0.5, 2.5],
                                                         [4, 3, 5, 2, 3, 4, 2, 5, 3, 4])])
    z = court.log_e(s, 0.0, 1, 19.475922, 1.5)
    assert (z["n"], z["S"], z["V"], z["Vt"], round(z["logE"], 4)) == (35, 13.0, 59.5, 59.5, 0.9887)
    c = court.log_e(s, 0.3, -1, 19.475922, 1.5)
    assert (c["S"], round(c["V"], 2), round(c["Vt"], 4), round(c["logE"], 4)) == (-2.5, 34.87, 46.6233, -0.8402)
    assert not court.crossed(s, 0.0, 1, 19.475922, 1.5) and not court.crossed(s, 0.3, -1, 19.475922, 1.5)


def test_shrink_equals_section_5():
    assert round(math.sqrt(2.25 / 300), 6) == 0.086603
    assert court.claim(0.30, 2.25, 300, 1) == 0.30
    assert round(court.e_n(50), 6) == 2.276303 and round(court.claim(0.30, 2.25, 300, 50), 5) == 0.10287
    assert round(court.e_n(200), 6) == 2.765524 and round(court.claim(0.30, 2.25, 300, 200), 5) == 0.06050


@pytest.mark.parametrize("delta,s2,q,kind,want", [
    (0.5, 2.66, 11, "end", (195, 277, 325)), (0.3, 1.46, 6, "end", (183, 281, 341)),
    (0.2, 1.0, 6, "end", (250, 391, 480)), (0.2, 1.0, 6, "mid", (534, 757, 883))])
def test_trades_needed_equals_section_5(delta, s2, q, kind, want):
    r = court.rho(delta, s2)
    assert tuple(court.trades_needed(delta, s2, q, r, p, kind) for p in (50, 80, 90)) == want


def _weeks(rng, n_weeks, mean, sd=1.2, rate=2.0, beta=0.0):
    out = []
    for w in range(n_weeks):
        k = int(rng.poisson(5 * rate))
        x = mean + sd * rng.standard_t(3, k) / np.sqrt(3.0)
        b = beta + 0.12 * rng.normal(0, 1, k)
        out.append({"week": f"W{w:04d}", "settle_date": f"S{w:04d}", "x_y": float(x.sum()), "x_k": k,
                    "z_y": float((x - b).sum()), "z_k": k, "z_b": float(b.sum())})
    return out


def _freeze(weeks, n_eff=1, days=None):
    xb = [{"week": w["week"], "y": w["x_y"], "k": w["x_k"]} for w in weeks]
    zb = [{"week": w["week"], "y": w["z_y"], "k": w["z_k"], "b": w["z_b"]} for w in weeks]
    return court.freeze(xb, zb, days or 5 * len(weeks), n_eff)


def test_a_slow_rule_waits_for_years_and_only_a_hopeless_one_is_refused():
    f = _freeze(_weeks(np.random.default_rng(42107), 150, 0.12), n_eff=1)
    slow = dict(f, r_bt=0.05)  # a trade a month
    assert f["day_one"] is None and f["N0"] / 0.05 > 504
    st, _, more = court.state(slow, dict(court.new_acc(), x=dict(court.empty_sums(), sk=60)))
    assert st == "too_early" and more == f["N0"] - 60
    assert " years at its backtest pace; it can come earlier)." in court.line(dict(slow, r_bt=0.5), {"state": st, "qualifier": False, "n": 60, "n_more": more}, "2026-12-28")
    assert [court.about_time(w) for w in (1, 104, 105, 260, 1040, 1041)] == ["about 1 week", "about 104 weeks", "about 2 years", "about 5 years", "about 20 years", "more than 20 years"]


def test_day_one_states_and_refusals_equal_section_5():
    rng = np.random.default_rng(5)
    f = _freeze(_weeks(rng, 60, 0.0), n_eff=100)
    assert f["c"] <= 0 and f["day_one"] == "within_luck"
    f = _freeze(_weeks(rng, 60, 0.3, beta=0.4), n_eff=2)
    assert f["c"] > 0 and f["c_z"] <= 0 and f["day_one"] == "random_entries"
    rows = court.ledger(f, "SIM-f", _weeks(rng, 3, 0.3))
    assert {r["state"] for r in rows} == {"cant_reach"}
    one = [{"week": f"W{i}", "y": 1.0 + (i % 3), "k": 1} for i in range(40)]
    zs = [dict(b, b=0.0) for b in one]
    # under 30 trades or 5 weeks the freeze is kept, decided on its first day: it can get no verdict
    f = court.freeze(one[:29], zs[:29], 200, 1)
    assert f["day_one"] == "too_few" and f["N0"] is None and court.ledger(f, "SIM-f", _weeks(rng, 1, 0.3))[0]["state"] == "cant_reach"
    assert court.day_one_text(f) == ("Can't be judged yet: the backtest has 29 trades in 29 weeks, and a verdict needs at least 30 trades in 5 weeks. "
                                     "The rule and its date are kept; when you have a longer run of it, freeze that one.")
    assert court.freeze(one[:29], [], 200, 1)["day_one"] == "too_few"  # nothing is tested, so no baseline is needed
    with pytest.raises(Refused, match="no backtest trade has a matched baseline"):
        court.freeze(one, [], 200, 1)
    with pytest.raises(Refused, match="has no trades"):
        court.freeze([], [], 200, 1)
    four = [{"week": f"W{i}", "y": 3.0 + i, "k": 10} for i in range(4)]
    assert court.freeze(four, [dict(b, b=0.0) for b in four], 20, 1)["day_one"] == "too_few"
    flat = [{"week": f"W{i}", "y": 0.5 * 6, "k": 6} for i in range(10)]
    with pytest.raises(Refused, match="no spread"):
        court.freeze(flat, [dict(b, b=0.0) for b in flat], 50, 1)
    with pytest.raises(Refused, match="unpriced"):
        court.freeze(one, zs, 200, 1, unpriced=True)


def test_no_verdict_before_30_trades_and_5_weeks():
    rng = np.random.default_rng(6)
    f = _freeze(_weeks(rng, 120, 0.3), n_eff=1)
    huge = [{"week": f"F{i}", "settle_date": f"2029-01-0{i + 1}", "x_y": 50.0, "x_k": 10, "z_y": 50.0, "z_k": 10,
             "z_b": 0.0} for i in range(4)]
    rows = court.ledger(f, "SIM-f", huge)
    assert [r["state"] for r in rows] == ["too_early"] * 4      # 40 trades, 4 weeks: no verdict however large
    assert court.line(f, rows[0], "2029-01-01").startswith("Clock running since 2029-01-01, no verdict yet.")


def _rows_until(f, weeks, state):
    rows = court.ledger(f, "SIM-f", weeks)
    return next(r for r in rows if r["state"] == state)


def test_futility_and_no_trades_lines_are_the_rulings_words():
    rng = np.random.default_rng(42118)
    v = json.loads((SHIPPED / "court/ledger-futility.json").read_text())
    f = court.freeze(v["input"]["x_blocks"], v["input"]["z_blocks"], v["input"]["trading_days"], v["input"]["n_eff"])
    r = _rows_until(f, v["input"]["weeks"], "cant_reach")
    assert f["day_one"] is None and court.line(f, r, "2029-01-01") == (
        "Can't reach its claim in the trades we planned for. The check keeps running.")
    f = _freeze(_weeks(rng, 120, 0.3, rate=0.4), n_eff=1)
    r = court.ledger(f, "SIM-f", [{"week": "F0", "settle_date": "2029-01-05", "x_y": 0.0, "x_k": 0, "z_y": 0.0,
                                   "z_k": 0, "z_b": 0.0}])[0]
    d_min = math.ceil(3 / f["r_bt"])
    assert "No trades counted since the freeze." in court.line(f, r, "2029-01-01", d_min)
    assert "No trades counted since the freeze." not in court.line(f, r, "2029-01-01", d_min - 1)
    assert "No trades counted since the freeze." not in court.line(f, dict(r, n=1), "2029-01-01", 10 * d_min)


def test_holding_up_ends_when_what_held_up_is_lost():
    """80 weeks as the backtest, then its edge the other way round: the flag stands while its evidence does (vectors/court/ledger-turned.json)."""
    v = json.loads((Path(__file__).resolve().parents[2] / "vectors/court/ledger-turned.json").read_text(encoding="utf-8"))
    states = [r["state"] for r in v["expected"]["rows"]]
    total = np.cumsum([w["x_y"] for w in v["input"]["weeks"]])
    assert "holding_up" in states[:80] and states[-1] == "looks_like_luck"
    assert all(t > 0 for s, t in zip(states, total) if s == "holding_up") and total[-1] < 0


# ---------- section 5.10: leak and determinism ----------

def test_served_rows_leak_nothing_and_rerun_identically():
    rng = np.random.default_rng(7)
    f = _freeze(_weeks(rng, 120, 0.3), n_eff=5)
    a = _weeks(rng, 12, 0.0)
    b = [dict(w, x_y=w["x_y"] * -0.5 + 0.01, z_y=w["z_y"] * 0.3) for w in a]   # same dates and counts, other P&L
    ra, rb = court.ledger(f, "SIM-f", a), court.ledger(f, "SIM-f", b)
    assert all(r["state"] == "too_early" for r in ra + rb)
    assert json.dumps(ra) == json.dumps(rb)
    assert json.dumps(court.ledger(f, "SIM-f", a)) == json.dumps(ra)
    for r in ra:
        assert tuple(r) == court.ROW_FIELDS
    more = [r["n_more"] for r in ra]
    assert all(x >= y for x, y in zip(more, more[1:]))
    assert ra[0]["prev_hash"] == court.GENESIS and all(x["row_hash"] == y["prev_hash"] for x, y in zip(ra, ra[1:]))


# ---------- type-I on 2,000 seeded null paths ----------

def _paths(seed, reps, n, mu, lam=2.0, rho_w=0.3, phi=0.2, sd=1.2):
    """5.7's generator: t3, sd 1.2R, Poisson trades, same-day correlation, AR(1) across days; blocks by 5-day weeks."""
    rng = np.random.default_rng(seed)
    day = np.floor(np.cumsum(rng.exponential(1 / lam, (reps, n)), 1)).astype(np.int64)
    eps = rng.normal(size=(reps, int(day[:, -1].max()) + 1))
    F = np.empty_like(eps)
    F[:, 0] = eps[:, 0]
    for d in range(1, eps.shape[1]):
        F[:, d] = phi * F[:, d - 1] + math.sqrt(1 - phi * phi) * eps[:, d]
    e = rng.standard_t(3, (reps, n)) / math.sqrt(3.0)
    X = mu + sd * (math.sqrt(rho_w) * np.take_along_axis(F, day, 1) + math.sqrt(1 - rho_w) * e)
    out = []
    for r in range(reps):
        wk = day[r] // 5
        ks = np.bincount(wk)
        ys = np.bincount(wk, weights=X[r])
        out.append([(float(y), int(k)) for y, k in zip(ys, ks) if k > 0])
    return out


def _s2(paths):
    s, n = 0.0, 0
    for p in paths:
        ys, ks = np.array([y for y, _ in p]), np.array([k for _, k in p])
        m = ys.sum() / ks.sum()
        s += ((ys - m * ks) ** 2).sum()
        n += ks.sum()
    return s / n


def _ever(paths, m, side, rho_, s2f):
    hits = 0
    for p in paths:
        s = court.empty_sums()
        for y, k in p:
            s = court.add_week(s, y, k)
            if court.crossed(s, m, side, rho_, s2f):
                hits += 1
                break
    return hits / len(paths)


@pytest.fixture(scope="module")
def frozen_s2():
    return _s2(_paths(229000, 20, 10000, 0.0))      # the frozen spread from a long seeded backtest of the generator


def test_type_one_zero_on_2000_null_paths(frozen_s2):
    paths, c = _paths(229001, 2000, 3000, 0.0), 0.2
    right = _ever(paths, 0.0, 1, court.rho(c, frozen_s2), frozen_s2)
    low = _ever(paths, 0.0, 1, court.rho(c, frozen_s2 * 4 / 9), frozen_s2 * 4 / 9)
    print(f"AT-1b-229 ZERO false 'beats zero': {right:.4f} (frozen sd right), {low:.4f} (frozen sd 2/3 of truth)")
    assert right <= 0.05 and low <= 0.05


def test_type_one_claim_on_2000_true_claim_paths(frozen_s2):
    c = 0.2
    paths = _paths(229002, 2000, 3000, c)
    right = _ever(paths, c, -1, court.rho(c, frozen_s2), frozen_s2)
    low = _ever(paths, c, -1, court.rho(c, frozen_s2 * 4 / 9), frozen_s2 * 4 / 9)
    print(f"AT-1b-229 CLAIM false 'below its claim': {right:.4f} (frozen sd right), {low:.4f} (frozen sd 2/3)")
    assert right <= 0.05 and low <= 0.05


def test_baseline_gate_drift_without_skill_is_not_holding_up():
    """5.9: drift 0.1R a trade, no skill, claim about 0.3: P(holding up) <= 5%; with skill 0.2: >= 95%."""
    rng = np.random.default_rng(229003)
    f = _freeze(_weeks(rng, 300, 0.3, beta=0.1), n_eff=1)
    assert f["day_one"] is None and abs(f["c"] - 0.3) < 0.05 and abs(f["beta_bt"] - 0.1) < 0.01

    def holding(mean, reps):
        hits = 0
        for _ in range(reps):
            acc = court.new_acc()
            for w in _weeks(rng, 300, mean, beta=0.1):
                acc = court.settle_week(f, acc, w["week"], w["x_y"], w["x_k"], w["z_y"], w["z_k"])
                if acc["zero"] and acc["base"]:
                    hits += 1
                    break
        return hits / reps
    drift, skill = holding(0.1, 300), holding(0.3, 100)
    print(f"AT-1b-229 baseline gate: P(holding up | drift, no skill) = {drift:.3f}; with skill 0.2 = {skill:.3f}")
    assert drift <= 0.05 and skill >= 0.95


# ---------- the shipped vectors: the shipped series equal the spec's values ----------

def test_court_vectors_match_and_regenerate_identically(tmp_path):
    assert vectors.check_dir(SHIPPED) == []
    shipped = sorted((SHIPPED / "court").glob("*.json"))
    assert len(shipped) >= 20
    vectors.generate(tmp_path)
    for p in shipped:
        assert same_result((tmp_path / "court" / p.name).read_text(), p.read_text()), p.name
    k = json.loads((SHIPPED / "court/kernel.json").read_text())["expected"]
    assert round(k["log_mix"][0], 6) == 0.310336 and round(k["rho"][0], 6) == 19.475922
    states = {r["state"] for p in shipped if p.name.startswith("ledger-")
              for r in json.loads(p.read_text())["expected"].get("rows", [])}
    assert states == set(court.STATES)


def test_must_fail_a_court_vector_edited_by_1e_6(tmp_path):
    vectors.generate(tmp_path)
    p = tmp_path / "court/kernel.json"
    v = json.loads(p.read_text())
    v["expected"]["log_mix"][0] += 1e-6
    p.write_text(json.dumps(v))
    bad = vectors.check_dir(tmp_path)
    assert len(bad) == 1 and bad[0].startswith("kernel.json: court_kernel.log_mix expected")


# ---------- must-fail guards: one e-value method; no in-sample limits presented as a test ----------

def _skew_left_paths(seed, reps, mean):
    """A mean reverter: 72% small wins, 25% -1R, 3% -4R gaps, shifted to a negative mean. Mostly wins, loses money."""
    rng = np.random.default_rng(seed)
    days = np.busday_offset("2027-01-04", np.arange(400), roll="forward")
    out = []
    for _ in range(reps):
        u = rng.random(400)
        x = np.where(u < 0.72, 0.6 + rng.normal(0, 0.1, 400), np.where(u < 0.97, -1.0, -4.0))
        x = x - x.mean() + mean
        out.append([(str(d), float(v)) for d, v in zip(days, x)])
    return out


def test_must_fail_the_e_value_path_tests_the_mean_not_the_win_rate():
    """validate.evalue_path is the court's: on rules that win 72% of trades but lose money it must not cross ln 40.
    The sign-test e-process it replaced crossed on almost every such path."""
    assert validate.evalue_path is court.evalue_path
    paths = _skew_left_paths(2290, 200, -0.1)
    crossings = sum(max(validate.evalue_path(p)["log_e"]) >= court.LN40 for p in paths)
    assert crossings / len(paths) <= 0.05


def test_must_fail_no_card_series_carries_in_sample_limits(tmp_path):
    rng = np.random.default_rng(4)
    p = tmp_path / "t.csv"
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"]
    for d in np.busday_offset("2023-01-02", np.arange(220), roll="forward"):
        lines.append(f"{d}T15:00:00,{d}T16:00:00,long,1,100,{100 + rng.normal(0.05, 1):.4f},SIMSTOCK")
    p.write_text("\n".join(lines) + "\n")
    records.record("v0", "s", trades=p, capital=10000, mode=3, lab=tmp_path)
    c = card.from_record("latest", lab=tmp_path)
    for name, s in c["series"].items():
        assert not {"ucl", "lcl", "limits"} & set(s), name


def test_must_fail_the_card_never_calls_mintrl_trades_needed(tmp_path):
    """The card's chart is the court's TN on its own weekly blocks, never MinTRL (4.7-8x too low)."""
    rng = np.random.default_rng(4)
    p = tmp_path / "t.csv"
    lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"]
    for d in np.busday_offset("2023-01-02", np.arange(220), roll="forward"):
        lines.append(f"{d}T15:00:00,{d}T16:00:00,long,1,100,{100 + rng.normal(0.05, 1):.4f},SIMSTOCK")
    p.write_text("\n".join(lines) + "\n")
    records.record("v0", "s", trades=p, capital=10000, mode=3, lab=tmp_path)
    c = card.from_record("latest", lab=tmp_path)
    tn = c["series"]["trades_needed"]
    assert tn["x_unit"] == "Assumed edge per trade (SU)" and tn["y_unit"] == "Trades" and tn["x"] == [0.05, 0.1, 0.2, 0.4]
    px = [float(l.split(",")[5]) - 100 for l in lines[1:]]
    sd = float(np.std(px, ddof=1))
    days = [l.split(",")[1][:10] for l in lines[1:]]
    _, _, s2, q = court.spread(court.blocks(zip(days, (x / sd for x in px))))
    assert tn["y"] == [court.trades_needed(d, s2, q, court.rho(d, s2), 80, "end") for d in tn["x"]]
    page = (ROOT / "templates/artifact/tear-sheet.html").read_text()
    assert 'title:"Forward trades to a verdict (4 in 5 decide by then)"' in page and "Trades still needed" not in page
