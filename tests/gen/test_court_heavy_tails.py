# SPDX-License-Identifier: MIT
"""The court's type-I error stays at or under 5% on heavy-tailed, overlapping synthetic trade
streams. Seeded synthetic data only; the court is quantwright/court.py.

The streams:
- shapes, each location-shifted so the true mean is exact: t2.5 (sd 1.2R); "skewR", a trend rule (35% wins drawn from
  a Pareto with tail index 2.5 and minimum 1.15R, 62% losses of -1R, 3% gaps uniform on -3R..-1R; sd 1.75R, infinite
  third moment); "skewL", a mean reverter (72% +0.6R, 25% -1R, 3% -4R; sd 0.99R, skew -2.2). t3 is in tests/k4b/test_court.py;
- overlap: trades arrive as a Poisson process; trades on one day share a normal factor (same-day correlation rho_w);
  the factor is AR(1) across days (phi). The cells are overlapping ones, plus trades held 5 days, whose
  results are the factor summed over the days they are open;
- blocks: a trade belongs to the 5-trading-day week of its exit day, and weeks are summed into the
  court's b-week blocks, b = court.block_length(max hold, in sessions) (b = max(1 week, the
  frozen rule's maximum hold), rounded up to whole weeks). The frozen spread, the five-block floor and every test run
  on those blocks;
- the frozen spread comes from a long seeded backtest of the same generator (200,000 trades), and a second arm freezes
  it 1.5x too low in sd (s2 x 4/9);
- type-I = P(ever "beats zero" | truth 0) and P(ever "below its claim" | truth = claim 0.2R), at any week close inside
  3,000 trades, on 2,000 paths per cell.

Tolerance: 5% plus the Monte Carlo tolerance MC_TOL = 2 standard errors of a 5% rate at 2,000 paths,
2 sqrt(0.05 x 0.95 / 2000) = 0.0097, so each estimate must be <= 0.0597. The grid puts the 1-day cells at 0.4% to
2.1%; with b following the hold, 5-, 10- and 20-day holds measure 0.15% to 3.4% (seed 240).

Holds longer than a week (5-, 10-, 20-day): with weekly blocks, many concurrent trades held across weeks
make the weeks dependent and type-I runs about 7-9% at 10-day holds and about 20% at 20-day holds. With b following
the hold it is back under 5%. The must-fail keeps b at 1 week on 20-day holds and is red.

Speed: each path's six running sums are numpy cumulative sums (the same left-to-right additions as court.add_week),
and court.crossed is called only at week closes where an upper bound on logE reaches ln 40. The bound drops ln Phi
(<= 0), uses min(V, n s2_frozen) for the variance (no larger than Delyon's weighted V~, the self-normalised V or the
fixed n s2), and skips S <= 0 (there u^2/2 + ln Phi(u) <= -ln 2, so logE <= 0). A test checks the screened count equals
the plain week-by-week court loop."""
from __future__ import annotations

import datetime as dt
import math
import time

import numpy as np
import pytest

from quantwright import court

CLAIM = 0.2
PATHS = 2000
HORIZON = 3000
XM = 1.15                                   # skewR's Pareto minimum, set so its sd is 1.75R


def shape_moments(name: str) -> tuple[float, float]:
    """(mean, sd) of one draw, in closed form."""
    if name == "t2.5":
        return 0.0, 1.2
    if name == "skewR":
        mean = 0.35 * XM * 2.5 / 1.5 - 0.62 - 0.03 * 2.0          # Pareto(2.5, XM) mean = XM a / (a - 1)
        ex2 = 0.35 * XM * XM * 2.5 / 0.5 + 0.62 + 0.03 * 13.0 / 3.0  # E W^2 = XM^2 a / (a - 2); E G^2 = 13/3 on U(-3,-1)
        return mean, math.sqrt(ex2 - mean * mean)
    if name == "skewL":
        mean = 0.72 * 0.6 - 0.25 - 0.03 * 4.0
        ex2 = 0.72 * 0.36 + 0.25 + 0.03 * 16.0
        return mean, math.sqrt(ex2 - mean * mean)
    raise ValueError(name)


def draw(rng, name: str, size) -> np.ndarray:
    if name == "t2.5":
        return 1.2 * rng.standard_t(2.5, size) / math.sqrt(5.0)     # var of t(nu) is nu / (nu - 2) = 5
    u = rng.random(size)
    if name == "skewR":
        w = XM * (1.0 + rng.pareto(2.5, size))                      # numpy's pareto is Lomax: 1 + it is Pareto(2.5, 1)
        g = rng.uniform(-3.0, -1.0, size)
        return np.where(u < 0.35, w, np.where(u < 0.97, -1.0, g))
    return np.where(u < 0.72, 0.6, np.where(u < 0.97, -1.0, -4.0))


def paths(seed: int, reps: int, n: int, mu: float, name: str, lam: float, rho_w: float, phi: float, hold: int = 0,
          b: int = 1):
    """reps paths of n trades as b-week blocks [(y, k), ...] by exit day; true mean per trade = mu exactly."""
    rng = np.random.default_rng(seed)
    day = np.floor(np.cumsum(rng.exponential(1 / lam, (reps, n)), 1)).astype(np.int64)
    D = int(day[:, -1].max()) + hold + 1
    eps = rng.normal(size=(reps, D))
    F = np.empty_like(eps)
    F[:, 0] = eps[:, 0]
    for d in range(1, D):
        F[:, d] = phi * F[:, d - 1] + math.sqrt(1 - phi * phi) * eps[:, d]
    if hold:
        cs = np.concatenate([np.zeros((reps, 1)), np.cumsum(F, 1)], 1)
        var = hold + 2 * sum((hold - k) * phi ** k for k in range(1, hold))   # var of a sum of `hold` AR(1) days
        G = (np.take_along_axis(cs, day + hold + 1, 1) - np.take_along_axis(cs, day + 1, 1)) / math.sqrt(var)
        exit_day = day + hold
    else:
        G = np.take_along_axis(F, day, 1)
        exit_day = day
    m0, sd = shape_moments(name)
    X = mu + math.sqrt(rho_w) * sd * G + math.sqrt(1 - rho_w) * (draw(rng, name, (reps, n)) - m0)
    out = []
    for r in range(reps):
        wk = exit_day[r] // (5 * b)                                 # the 5-day week of the exit, then its b-week block
        ks, ys = np.bincount(wk), np.bincount(wk, weights=X[r])
        keep = ks > 0
        out.append((ys[keep], ks[keep]))
    return out


def frozen_s2(blocks) -> float:
    s = n = 0.0
    for y, k in blocks:
        m = y.sum() / k.sum()
        s += ((y - m * k) ** 2).sum()
        n += k.sum()
    return s / n


def arms(s2f: float):
    return [(court.rho(CLAIM, s2f), s2f), (court.rho(CLAIM, s2f * 4 / 9), s2f * 4 / 9)]


def ever_exact(blocks, m: float, side: int, s2f: float) -> list[float]:
    """Plain week-by-week court loop: the share of paths that ever cross, per arm."""
    hits = [0, 0]
    for y, k in blocks:
        for j, (rho_, sf) in enumerate(arms(s2f)):
            s = court.empty_sums()
            for yy, kk in zip(y, k):
                s = court.add_week(s, float(yy), int(kk))
                if court.crossed(s, m, side, rho_, sf):
                    hits[j] += 1
                    break
    return [h / len(blocks) for h in hits]


def ever_fast(blocks, m: float, side: int, s2f: float) -> list[float]:
    """The same count, with court.crossed called only where the logE bound reaches ln 40 (see the docstring)."""
    hits = [0, 0]
    for y, k in blocks:
        y = y.astype(float)
        k = k.astype(np.int64)
        sy, sk, syy, syk, skk = np.cumsum(y), np.cumsum(k), np.cumsum(y * y), np.cumsum(y * k), np.cumsum(k * k)
        weeks = np.arange(1, len(y) + 1)
        S = side * (sy - m * sk)
        V = syy - 2 * m * syk + m * m * skk
        for j, (rho_, sf) in enumerate(arms(s2f)):
            vr = np.minimum(V, sk * sf) + rho_
            ub = math.log(2.0) + 0.5 * np.log(rho_ / vr) + S * S / (2 * vr)
            for i in np.nonzero((S > 0) & (ub >= court.LN40 - 1e-6) & (sk >= court.MIN_TRADES)
                                & (weeks >= court.MIN_WEEKS))[0]:
                s = {"sy": float(sy[i]), "sk": int(sk[i]), "syy": float(syy[i]), "syk": float(syk[i]),
                     "skk": int(skk[i]), "weeks": int(weeks[i])}
                if court.crossed(s, m, side, rho_, sf):
                    hits[j] += 1
                    break
    return [h / len(blocks) for h in hits]


def block_of(hold: int) -> int:
    """The court's b for a rule whose maximum hold is `hold` sessions (5 sessions a week)."""
    return court.block_length(max_hold=hold, days_per_week=5)


def type_one(name: str, cell: tuple, reps: int = PATHS, seed: int = 240, b: int | None = None) -> dict:
    """False-verdict rates with blocks of b weeks; b follows the hold unless given (the must-fail fixes it)."""
    lam, rho_w, phi, hold = cell
    b = block_of(hold) if b is None else b
    s2f = frozen_s2(paths(seed * 1000, 20, 10_000, 0.0, name, lam, rho_w, phi, hold, b))
    zero = ever_fast(paths(seed * 1000 + 1, reps, HORIZON, 0.0, name, lam, rho_w, phi, hold, b), 0.0, 1, s2f)
    claim = ever_fast(paths(seed * 1000 + 2, reps, HORIZON, CLAIM, name, lam, rho_w, phi, hold, b), CLAIM, -1, s2f)
    return {"zero_right": zero[0], "zero_low": zero[1], "claim_right": claim[0], "claim_low": claim[1]}


SHAPES = ("t2.5", "skewR", "skewL")
MC_TOL = 2 * math.sqrt(0.05 * 0.95 / PATHS)                    # 0.0097: 2 standard errors of a 5% rate
GATE = 0.05 + MC_TOL
# (trades/day, same-day correlation, cross-day AR, days held): overlapping cells (held within the day)
CELLS = ((2.0, 0.3, 0.2, 0), (5.0, 0.6, 0.2, 0), (2.0, 0.3, 0.4, 0), (10.0, 0.5, 0.3, 0))
HOLDS = (5, 10, 20)
HOLD_CELLS = ((2.0, 0.3, 0.2), (5.0, 0.5, 0.2))


# ---------- the generator and the screen are what they say ----------

@pytest.mark.parametrize("name", SHAPES)
def test_shapes_have_the_stated_mean_and_spread(name):
    x = draw(np.random.default_rng(2400), name, 2_000_000)
    mean, sd = shape_moments(name)
    assert abs(x.mean() - mean) <= 5 * sd / math.sqrt(len(x))          # finite variance: the CLT applies
    # sd: skewL is bounded (tight); t2.5 has no 4th moment and skewR no 3rd, so the sample sd converges slowly (10%)
    assert abs(x.std() / sd - 1) <= (0.01 if name == "skewL" else 0.10)
    assert abs(sd - {"t2.5": 1.2, "skewR": 1.75, "skewL": 0.99}[name]) <= 0.005


def test_paths_carry_the_exact_mean_and_the_stated_overlap():
    blocks = paths(2401, 200, 3000, 0.3, "skewL", 5.0, 0.6, 0.2)
    y, k = np.concatenate([b[0] for b in blocks]), np.concatenate([b[1] for b in blocks])
    assert k.sum() == 200 * 3000
    m = y.sum() / k.sum()
    assert abs(m - 0.3) <= 5 * math.sqrt(frozen_s2(blocks) / k.sum())  # the block spread includes the overlap
    # overlap is real: the block spread per trade is well above one trade's variance
    assert frozen_s2(blocks) > 3 * shape_moments("skewL")[1] ** 2


def test_the_screen_never_misses_a_crossing():
    for name, cell, mu, m, side in (("t2.5", (2.0, 0.3, 0.4, 0), 0.0, 0.0, 1), ("skewR", (5.0, 0.5, 0.2, 10), 0.0, 0.0, 1),
                                    ("skewL", (2.0, 0.3, 0.2, 5), CLAIM, CLAIM, -1)):
        for b in sorted({1, block_of(cell[3])}):
            s2f = frozen_s2(paths(2402, 10, 10_000, 0.0, name, *cell, b))
            bl = paths(2403, 300, HORIZON, mu, name, *cell, b)
            assert ever_fast(bl, m, side, s2f) == ever_exact(bl, m, side, s2f)


def test_the_harness_blocks_are_the_courts_blocks():
    """The harness's integer grid (exit day // 5b) groups trades as court.aggregate groups ISO weeks."""
    rng = np.random.default_rng(2404)
    exit_day = np.sort(rng.integers(0, 400, 300))
    x = rng.normal(size=300)
    monday = dt.date(2000, 1, 3)                                    # court.BLOCK_EPOCH: block 0 starts here
    weekly = court.blocks((str(monday + dt.timedelta(days=int(7 * (d // 5) + d % 5))), float(v))
                          for d, v in zip(exit_day, x))
    for b in (1, 2, 4):
        got = court.aggregate(weekly, b)
        wk = exit_day // (5 * b)
        ks, ys = np.bincount(wk), np.bincount(wk, weights=x)
        assert [g["k"] for g in got] == [int(k) for k in ks[ks > 0]]
        assert np.allclose([g["y"] for g in got], ys[ks > 0], rtol=0, atol=1e-12)



def _gate(name: str, cells) -> float:
    t0 = time.time()
    worst = 0.0
    for cell in cells:
        r = type_one(name, cell)
        print(f"AT-1b-240 {name:5s} {cell[0]:4.1f}/day corr {cell[1]} AR {cell[2]} held {cell[3]}d "
              f"(b = {block_of(cell[3])} wk): false 'beats zero' {r['zero_right']:.4f} (sd right) {r['zero_low']:.4f} "
              f"(sd 2/3); false 'below its claim' {r['claim_right']:.4f} / {r['claim_low']:.4f}")
        worst = max(worst, *r.values())
    print(f"AT-1b-240 {name}: worst {worst:.4f} over {len(cells)} cells x 2 tests x 2 arms, {time.time() - t0:.1f}s")
    return worst


@pytest.mark.parametrize("name", SHAPES)
def test_type_one_at_most_5pct_on_heavy_tailed_overlapping_trades(name):
    assert _gate(name, CELLS) <= GATE


@pytest.mark.parametrize("name", SHAPES)
def test_type_one_at_most_5pct_when_the_block_follows_the_hold(name):
    """5-, 10- and 20-day holds, b = 1, 2 and 4 weeks."""
    assert [block_of(h) for h in HOLDS] == [1, 2, 4]
    assert _gate(name, [c + (h,) for h in HOLDS for c in HOLD_CELLS]) <= GATE


def test_must_fail_a_court_that_trusts_the_frozen_variance_alone(monkeypatch):
    """Planted defect: V~ = n s2_frozen (the mSPRT with a fixed variance). With the frozen sd 1.5x low it
    crosses on noise far above 5%, and this gate sees it."""
    def fixed_variance(s, m, side, rho_, s2f):
        n = s["sk"]
        S = side * (s["sy"] - m * n)
        V = s["syy"] - 2 * m * s["syk"] + m * m * s["skk"]
        return {"n": n, "S": S, "V": V, "Vt": n * s2f, "logE": court.log_mix(S, n * s2f, rho_)}
    monkeypatch.setattr(court, "log_e", fixed_variance)
    r = type_one("t2.5", (2.0, 0.3, 0.2, 0), reps=400)
    assert max(r.values()) > 0.05


def test_must_fail_weekly_blocks_on_twenty_day_holds():
    """Planted defect: b fixed at 1 week on 20-day holds. Weeks overlap, and false
    verdicts run near 20%, far above the gate; with b = 4 the same cell is under it."""
    cell = (2.0, 0.3, 0.2, 20)
    weekly = type_one("t2.5", cell, reps=1000, b=1)
    print(f"AT-1b-240 must-fail, 20-day holds in 1-week blocks: {weekly}")
    assert max(weekly.values()) > GATE
