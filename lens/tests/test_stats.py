"""The Lens statistics reference on planted Sim runs."""
import math
import random
from statistics import NormalDist

import pytest

from lens_ref import stats as S

DAY = 86400000
T0 = 1704067200000  # 2024-01-01 00:00 UTC
ND = NormalDist()


def bar(i, close, high=None, low=None, equity=10000.0, pos=0.0, t=None, **kw):
    return {"time": t if t is not None else T0 + i * DAY, "close": close, "high": high if high is not None else close,
            "low": low if low is not None else close, "equity": equity, "position_size": pos, **kw}


def run_of(bars, trades=(), **settings):
    return {"initial_capital": 10000.0, "pointvalue": 1.0, "bars": list(bars), "trades": list(trades),
            "settings": settings}


# ── maths ──────────────────────────────────────────────────────────────────────────────────
def test_ncdf_and_ninv_are_exact_enough():
    for k in range(-800, 801):
        x = k / 100
        assert abs(S.ncdf(x) - ND.cdf(x)) < 1e-14
    for p in [1e-9, 1e-5, 0.01, 0.02425, 0.3, 0.5, 0.77, 0.975, 0.999999]:
        assert abs(S.ninv(p) - ND.inv_cdf(p)) < 1e-10


def independent_dsr(rets, nt):
    """Bailey & López de Prado 2014 with V = (1 + SR²/2)/n, written independently with NormalDist."""
    n = len(rets)
    m = sum(rets) / n
    sd = (sum((r - m) ** 2 for r in rets) / (n - 1)) ** 0.5
    p2 = sum((r - m) ** 2 for r in rets) / n
    sk = sum((r - m) ** 3 for r in rets) / n / p2 ** 1.5
    ku = sum((r - m) ** 4 for r in rets) / n / p2 ** 2 - 3
    sr = m / sd
    b = 0.0
    if nt > 1:
        b = max(0.0, ((1 + 0.5 * sr * sr) / n) ** 0.5 * ((1 - S.EULER) * ND.inv_cdf(1 - 1 / nt)
                                                         + S.EULER * ND.inv_cdf(1 - 1 / (nt * math.e))))
    return ND.cdf((sr - b) * math.sqrt((n - 1) / max(1 - sk * sr + (ku + 2) / 4 * sr * sr, 1e-9)))


def fixture_returns(seed, n=60, edge=0.004):
    rng = random.Random(seed)
    return [rng.gauss(edge, 0.02) for _ in range(n)]


@pytest.mark.parametrize("seed", range(30))
def test_dsr_matches_independent_formula(seed):
    rets = fixture_returns(seed)
    n, m, sd, sk, ku = S.moments(rets)
    for nt in (1, 10, 100, 37):
        assert abs(S.dsr(m / sd, n, sk, ku, nt) - independent_dsr(rets, nt)) < 1e-9


# ── the erase row (against brute force) ────────────────────────────────────────────
def brute_tries(rets, ceiling=10000):
    n, m, sd, sk, ku = S.moments(rets)
    for nt in range(1, ceiling + 1):
        if S.dsr(m / sd, n, sk, ku, nt) < S.BAR:
            return nt
    return None


def brute_k(rets, nused):
    srt = sorted(rets, reverse=True)
    for k in range(1, len(rets)):
        rest = srt[k:]
        if len(rest) < 10:
            return None
        n, m, sd, sk, ku = S.moments(rest)
        if sd > 0 and S.dsr(m / sd, n, sk, ku, nused) < S.BAR:
            return k
    return None


@pytest.mark.parametrize("seed", range(12))
def test_erase_row_against_brute_force(seed):
    rets = fixture_returns(seed, n=80, edge=0.006)
    e = S.erase(rets, 1)
    if e["state"] != "ok":
        pytest.skip(e["state"])
    assert e["tries"] == brute_tries(rets)
    assert e["trades"] == brute_k(rets, 1)
    n, m, sd, sk, ku = S.moments([r - e["cost"] for r in rets])
    assert abs(S.dsr(m / sd, n, sk, ku, 1) - S.BAR) < 1e-9


def test_erase_states():
    assert S.erase(fixture_returns(1, n=9), 1)["state"] == "under_10"
    assert S.erase(fixture_returns(1, n=20), 1)["state"] == "too_few"
    assert S.erase(fixture_returns(2, n=60, edge=-0.01), 1)["state"] == "already_below"


# ── noise tags ──────────────────────────────────────────────────────────────────────────────
def test_noise_tags_constant_never_random_mostly():
    const = S.noise([0.01] * 40)
    assert const["win_rate"]["noisy"] is False and const["expectancy"]["noisy"] is False
    rng = random.Random(7)
    tagged = sum(S.noise([rng.choice([-1, 1]) * rng.uniform(0.005, 0.02) for _ in range(40)])["expectancy"]["noisy"]
                 for _ in range(20))
    assert tagged >= 19
    assert S.noise([0.01] * 9) is None


# ── drawdown: bar-by-bar leads when the intrabar dip is deeper ───────────────────
def test_intrabar_dip_leads_drawdown():
    bars = [bar(0, 100), bar(1, 100, equity=10000, pos=10),
            bar(2, 101, low=80, equity=10010, pos=10),  # intrabar dip: equity at the low is 9800
            bar(3, 105, equity=10050, pos=0)]
    trades = [{"entry_time": T0 + DAY, "exit_time": T0 + 3 * DAY, "entry_price": 100, "size": 10, "profit": 50.0,
               "commission": 0.0, "exit_bar": 3}]
    out = S.lens_stats(run_of(bars, trades))
    assert out["dd_bar"] == pytest.approx(200.0, abs=1e-9)
    assert out["dd_closed"] == 0.0 and out["dd_lead"] == "bar"
    assert out["commission_zero"] is True


def test_sealed_net_is_what_the_trades_before_the_seal_made():
    # the seal closes the position on bar 2; its commission of 3 shows in the equity from bar 3 on
    tr = {"entry_time": T0 + DAY, "exit_time": T0 + 2 * DAY, "entry_price": 100, "size": 10, "profit": 44.0, "commission": 6.0,
          "exit_bar": 2}
    bars = [bar(0, 100), bar(1, 100, equity=9997, pos=10), bar(2, 105, equity=10047, pos=10), bar(3, 90, equity=10044),
            bar(4, 80, equity=10044)]
    out = S.lens_stats(run_of(bars, [tr], seal_date=T0 + 3 * DAY))
    assert out["net"] == out["is_net"] == 44.0
    assert out["cagr"] == pytest.approx(1.0044 ** (365.25 / 2) - 1, rel=1e-12)
    # the position is only closed a bar later, and an order still fills on the day of the seal: that one isn't in the figure
    late = [dict(tr, exit_bar=4, exit_time=T0 + 3 * DAY, profit=30.0),
            {"entry_time": T0 + 3 * DAY, "exit_time": T0 + 3 * DAY, "entry_price": 90, "size": 1, "profit": -12.0, "exit_bar": 4}]
    bars[3:] = [bar(3, 90, equity=10033, pos=11), bar(4, 80, equity=10018)]
    out = S.lens_stats(run_of(bars, late, seal_date=T0 + 3 * DAY))
    assert out["net"] == out["is_net"] == 30.0
    # opened, the net runs to the last bar
    assert S.lens_stats(run_of(bars, late, seal_date=T0 + 3 * DAY, seal_open=True))["net"] == 18.0


def test_cagr_exposure_buy_and_hold():
    bars = [bar(i, 100 + i, equity=10000 + 10 * i, pos=1 if i % 2 else 0) for i in range(366)]
    out = S.lens_stats(run_of(bars))
    years = 365 / 365.25
    assert out["cagr"] == pytest.approx((13650 / 10000) ** (1 / years) - 1, abs=1e-12)
    assert out["exposure"] == pytest.approx(183 / 366, abs=1e-12)
    assert out["bh_dd_pct"] == 0.0


# ── prop replay ──────────────────────────────────────────────────────────────────
H = 3600000


def intraday_bars():
    """One firm day: equity runs up 1,500 intrabar, then falls 2,200 from that peak; never 2,000 below the start."""
    t = T0 + 14 * H
    eqs = [10000, 11500, 9300, 9800]
    return [bar(i, 100, equity=e, t=t + i * H) for i, e in enumerate(eqs)] + [bar(4, 100, equity=9800, t=t + 30 * H)]


def test_intrabar_peak_breaches_intraday_not_eod():
    prop = {"dd": 2000.0, "boundary": "17:00", "tz": "America/New_York"}
    intra = S.lens_stats(run_of(intraday_bars(), prop=dict(prop, trailing="intraday")))["prop"]
    eod = S.lens_stats(run_of(intraday_bars(), prop=dict(prop, trailing="eod")))["prop"]
    assert intra["breached"] and intra["breach_level"] == 9500.0
    assert not eod["breached"]


def test_lock_stops_the_trailing():
    prop = {"dd": 2000.0, "trailing": "intraday", "lock": 9200.0}
    out = S.lens_stats(run_of(intraday_bars(), prop=prop))["prop"]
    assert not out["breached"]  # threshold capped at 9,200; the low is 9,300


def test_day_boundary_and_eligibility():
    ny = "America/New_York"
    # 2024-01-02 16:30 and 17:30 New York (UTC-5): either side of a 17:00 boundary
    t_a, t_b = T0 + DAY + 21 * H + 30 * 60000, T0 + DAY + 22 * H + 30 * 60000
    _, bmin = S.parse_boundary("17:00")
    assert S.daykey(t_b, bmin, ny) == S.daykey(t_a, bmin, ny) + 1
    assert S.daykey(t_a, 0, "UTC") == S.daykey(t_b, 0, "UTC")
    bars = [bar(0, 100, t=t_a - H), bar(1, 100, t=t_a), bar(2, 100, t=t_b)]
    trades = [{"entry_time": t_a - H, "exit_time": t_a, "entry_price": 100, "size": 1, "profit": 1.0, "exit_bar": 1},
              {"entry_time": t_a, "exit_time": t_b, "entry_price": 100, "size": 1, "profit": 1.0, "exit_bar": 2}]
    p = S.lens_stats(run_of(bars, trades, prop={"dd": 500.0, "boundary": "17:00", "tz": ny, "min_days": 3}))["prop"]
    assert p["days"] == 2 and not p["eligible"]
    p0 = S.lens_stats(run_of(bars, trades, prop={"dd": 500.0, "min_days": 1}))["prop"]
    assert p0["days"] == 1 and p0["boundary_text"] == "day boundary: 00:00 UTC (not typed)"


# ── TradingView keeps the details of the latest 9,000 trades ────────────────────
def test_trimmed_trades_are_counted_and_the_split_is_refused():
    kept = [{"entry_time": T0 + i * H, "exit_time": T0 + i * H + 60000, "entry_price": 100, "size": 1,
             "profit": 0.5 if i % 2 else -0.4, "exit_bar": 0} for i in range(9000)]
    whole = S.lens_stats(run_of([bar(0, 100)], kept, seal_date=T0 + 8990 * H, seal_open=True))
    assert not whole["trimmed"] and not whole["refuse_split"] and whole["trades"] == 9000 and whole["dsr"]
    r = dict(run_of([bar(0, 100)], kept, seal_date=T0 + 8990 * H, seal_open=True), first_index=100, trimmed_profit=-500.0)
    out = S.lens_stats(r)
    assert out["trimmed"] and out["refuse_split"] and out["trades"] == 9100 and out["dsr"]
    assert out["dd_closed"] == pytest.approx(0.4) and out["dd_closed_pct"] == pytest.approx(0.4 / 9500)


def test_an_opened_hold_out_counts_its_trades_beside_the_net():
    bars = [bar(0, 100), bar(1, 100, equity=10030), bar(2, 100, equity=10018)]
    trades = [{"entry_time": T0 + i * DAY, "exit_time": T0 + i * DAY, "entry_price": 100, "size": 1, "profit": p, "exit_bar": i}
              for i, p in ((1, 30.0), (2, -12.0))]
    out = S.lens_stats(run_of(bars, trades, seal_date=T0 + 2 * DAY, seal_open=True))
    assert (out["net"], out["trades"], out["dd_closed"]) == (18.0, 2, 12.0)
    assert (out["is_net"], out["is_trades"], out["oos_net"], out["oos_trades"]) == (30.0, 1, -12.0, 1)
    out = S.lens_stats(run_of(bars, trades, seal_date=T0 + 2 * DAY))
    assert (out["net"], out["trades"], out["dd_closed"]) == (30.0, 1, 0.0)


def test_trades_after_a_past_seal_to_are_in_no_figure():
    bars = [bar(0, 100), bar(1, 100, equity=10030), bar(2, 100, equity=10030), bar(3, 100, equity=10018)]
    trades = [{"entry_time": T0 + i * DAY, "exit_time": T0 + i * DAY, "entry_price": 100, "size": 1, "profit": p, "commission": 2.0,
               "exit_bar": i} for i, p in ((1, 30.0), (3, -12.0))]
    r = run_of(bars, trades, seal_date=T0 + 2 * DAY, seal_to=T0 + 3 * DAY)
    out = S.lens_stats(r)
    assert (out["net"], out["trades"], out["commission"], out["dd_closed"]) == (30.0, 1, 2.0, 0.0)
    # 50 trades trimmed, 20 of them after the seal: 30 count, and the kept one before it
    out = S.lens_stats(dict(r, first_index=50, trimmed_before_seal=30))
    assert out["trades"] == 31
    # opened: everything
    out = S.lens_stats(run_of(bars, trades, seal_date=T0 + 2 * DAY, seal_to=T0 + 3 * DAY, seal_open=True))
    assert (out["net"], out["trades"], out["commission"]) == (18.0, 2, 4.0)


# ── same-bar ambiguity and conditions that never fire ───────────────────────────
def test_ambiguity_counts_exactly_the_planted_trades():
    lv = [[95.0, 110.0]]
    bars = [bar(0, 100, levels=lv), bar(1, 100, high=111, low=94, levels=lv),  # both inside: planted
            bar(2, 100, levels=lv), bar(3, 100, high=111, low=99, levels=lv),  # target only
            bar(4, 100, levels=lv), bar(5, 100, high=112, low=90)]  # both inside: planted
    trades = [{"entry_time": T0, "exit_time": T0 + DAY, "entry_price": 100, "size": 1, "profit": 10, "exit_bar": 1},
              {"entry_time": T0 + 2 * DAY, "exit_time": T0 + 3 * DAY, "entry_price": 100, "size": 1, "profit": 10,
               "exit_bar": 3},
              {"entry_time": T0 + 4 * DAY, "exit_time": T0 + 5 * DAY, "entry_price": 100, "size": 1, "profit": -5,
               "exit_bar": 5}]
    out = S.lens_stats(run_of(bars, trades))
    assert out["amb"] == 2 and out["amb_share"] == pytest.approx(2 / 3, abs=1e-12)
    none = S.lens_stats(run_of([dict(b, levels=None) for b in bars], trades))
    assert none["amb"] == 0


def test_condition_that_never_fires():
    bars = [bar(i, 100, conds={"goLong": False, "goFlat": i % 3 == 0}) for i in range(10)]
    assert S.lens_stats(run_of(bars))["fires"] == {"goLong": 0, "goFlat": 4}


def test_fill_sensitivity_premium_and_essential():
    prem = S.fill_sensitivity(True, 1200.0, 300.0, 950.0, 410.0)
    assert prem["state"] == "both_runs" and prem["net"][2] == -250.0 and prem["dd"][2] == pytest.approx(110.0)
    ess = S.fill_sensitivity(False, 1200.0, 300.0, 950.0, 410.0)
    assert ess["text"] == "fill sensitivity: needs Premium (Bar detalization)"
    assert S.fill_sensitivity(True, 0.0, 0.0, 950.0, 410.0)["state"] == "run_1_of_2"
