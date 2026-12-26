# SPDX-License-Identifier: MIT
"""Conformance vectors: Sim inputs with their seed and the expected value of each statistic.

Our published expected values; anyone can recompute them. The generator is Tiingo-free and
TradingView-free: every input comes from numpy's seeded generator with the parameters in PROVENANCE.json.
`qwk vectors check <dir>` recomputes every vector and names the statistic, the file and both values on a
mismatch.
"""
from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

import numpy as np

from . import analysis, court, stats

SCHEMA = "qw-vector-1"
TOL = 1e-9
REQUIRED = ("schema", "id", "statistic", "seed", "generator", "input", "expected", "tolerance")


def _returns(seed: int, n: int, mean: float, sd: float, zero_every: int = 0) -> list[float]:
    """Seeded normal returns; with zero_every, every zero_every-th trade is exactly 0.0 (a break-even trade)."""
    rng = np.random.default_rng(seed)
    out = [round(float(x), 10) for x in rng.normal(mean, sd, n)]
    if zero_every:
        out = [0.0 if (i + 1) % zero_every == 0 else x for i, x in enumerate(out)]
    return out


def compute(statistic: str, inp: dict) -> dict:
    if statistic == "court_intake":
        from . import courtintake
        return courtintake.vector(inp)
    if statistic == "court_lifetime":
        from . import courtintake
        return courtintake.lifetime_vector(inp)
    if statistic.startswith("court_"):
        return court.vector(statistic, inp)
    r = inp.get("returns")
    if statistic == "normal_cdf":
        return {"values": [stats.normal_cdf(x) for x in inp["x"]]}
    if statistic == "deflated_sharpe":
        s = stats.per_trade_summary(r, inp["n_tries"])
        return {k: s[k] for k in ("sharpe_per_trade", "skew", "excess_kurtosis", "psr", "dsr")}
    if statistic == "min_track_record_length":
        s = stats.per_trade_summary(r, 1)
        return {"mintrl": stats.min_track_record_length(s["sharpe_per_trade"], s["skew"], s["excess_kurtosis"],
                                                        inp.get("benchmark", 0.0), inp.get("confidence", 0.95))}
    if statistic == "expected_max_sharpe":
        return {"values": [stats.expected_max_sharpe(n, inp["variance"]) for n in inp["n"]]}
    if statistic == "combined_n":
        return {"n": stats.combined_n(inp["rules"], inp["weight_sets"])}
    if statistic == "pbo_cscv":
        return {"pbo": stats.pbo_cscv(np.array(inp["matrix"]), inp.get("partitions", stats.PBO_BLOCKS))}
    if statistic == "snooping_grid":  # every grid test on one matrix, one bootstrap
        from . import snooping
        g = snooping.grid_report(np.array(inp["matrix"]), draws=inp["draws"], block=inp["block"], seed=inp["seed"],
                                 alpha=inp["alpha"], mcs_alpha=inp["mcs_alpha"])
        rc, sp, h = g["reality_check"], g["spa"], g["haircut"]
        return {"reality_check_statistic": rc["statistic"], "reality_check_p": rc["p_value"],
                "spa_statistic": sp["statistic"], "spa_p": sp["p_value"], "spa_p_lower": sp["p_lower"],
                "spa_p_upper": sp["p_upper"], "romano_wolf_p_adjusted": g["romano_wolf"]["p_adjusted"],
                "mcs_p": g["mcs"]["p_mcs"], "mcs_kept": g["mcs"]["kept"], "haircut_best": h["best"],
                "haircut_sharpe_before": h["sharpe"],
                **{f"haircut_sharpe_{m}": h[m]["sharpe"] for m in snooping.METHODS}}
    if statistic == "mechanism_control":
        from . import snooping
        c = snooping.mechanism_control(inp["position"], snooping.hold_pipeline(inp["asset_returns"]),
                                       shuffles=inp["shuffles"], seed=inp["seed"])
        return {k: c[k] for k in ("observed_mean", "observed_t", "control_mean", "control_t_median", "timing_p",
                                  "edge_is_not_the_mechanism")}
    if statistic == "cost_ladder":  # the card's cost ladder on a Sim trade list and a stated cost model
        from . import card, costs
        tr = _trades(inp["trades"])
        lad = card.cost_ladder(tr, costs.parse(inp["costs"]), None, 1.0, inp["capital"], card._day_grid(tr, None))
        return {"labels": lad["labels"], "values": lad["values"]}
    if statistic == "mc_band":  # the card's Monte Carlo percentiles under a fixed seed (numpy default_rng)
        from . import card
        b = card.mc_band(inp["values"], inp["unit"], inp["seed"], inp.get("method", "reshuffle"))
        return {k: b[k] for k in ("x", "p5", "p50", "p95")}
    if statistic == "prop_replay":  # the prop replay's counts out of the paths run
        from . import propreplay
        rows = propreplay.replay(inp["pnl"], propreplay.Rules(**inp["rules"]), inp["levels"], inp["n_paths"], inp["seed"])
        return {"passed": [r["passed"] for r in rows], "breached": [r["breached"] for r in rows],
                "neither": [r["neither"] for r in rows]}
    if statistic == "same_bar":  # the Lens rows: the same-bar ambiguity count (lens_ref's `amb`, per trade)
        from . import cardrows
        return {"amb": cardrows.same_bar(inp["exit_bars"], inp["stops"], inp["targets"], inp["high"], inp["low"])}
    if statistic == "erase_row":  # the app's eraseRow (lib/core/killRows.ts); expected values from its own code
        from . import cardrows
        e = cardrows.erase_row(inp["returns"], inp["measure"], inp["bar"])
        return e if not e["computed"] else {"computed": True, "tries": e["tries"],
                                            "breakEvenCostBp": e["break_even_cost_bp"],
                                            "tradesToRemove": e["trades_to_remove"]}
    if statistic == "noise_intervals":  # the app's noiseTags resampling (lib/core/noiseTags.ts); expected from it
        from . import cardrows
        iv = cardrows.noise_intervals(inp["returns"], tuple(inp["metrics"]))
        return {k: (None if v is None else {"lo": v["lo"], "hi": v["hi"]}) for k, v in iv.items()}
    if statistic == "streak_underwater":
        return {"losing_streak": analysis.max_losing_streak(r), "underwater": analysis.longest_underwater(r)}
    if statistic == "max_drawdown":
        eq = np.cumprod(1 + np.array(r))
        return {"max_dd": float(min(stats.drawdown_path([1.0] + list(eq))))}
    raise ValueError(f"unknown statistic {statistic}")


def _trades(rows: list[dict]) -> dict:
    """A trade list's arrays, as card.read_trades makes them from a file."""
    from . import card
    return {"entry_ts": card._ns([r["entry_ts"] for r in rows]), "exit_ts": card._ns([r["exit_ts"] for r in rows]),
            "side": np.array([1.0 if r["side"] == "long" else -1.0 for r in rows]),
            "qty": np.array([float(r["qty"]) for r in rows]), "entry_price": np.array([float(r["entry_price"]) for r in rows]),
            "exit_price": np.array([float(r["exit_price"]) for r in rows]), "symbol": None}


def schema_errors(v: dict) -> list[str]:
    e = [f"missing {k}" for k in REQUIRED if k not in v]
    if v.get("schema") != SCHEMA:
        e.append("schema must be " + SCHEMA)
    if "seed" in v and not isinstance(v["seed"], int):
        e.append("seed must be an integer")
    return e


def _close(a, b, tol) -> bool:
    if isinstance(a, dict):
        return isinstance(b, dict) and set(a) == set(b) and all(_close(a[k], b[k], tol) for k in a)
    if isinstance(a, (str, bool)) or isinstance(b, (str, bool)):
        return a == b and type(a) is type(b)
    if isinstance(a, (list, tuple)):
        return isinstance(b, list) and len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    if a is None or b is None:
        return a is b
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(b)))


def check_dir(d: Path) -> list[str]:
    out = []
    files = sorted(Path(d).glob("*.json")) + sorted((Path(d) / "court").glob("*.json")) \
        + sorted((Path(d) / "court-intake").glob("*.json")) + sorted((Path(d) / "court-lifetime").glob("*.json")) \
        + [p for sub in SUBDIRS for p in sorted((Path(d) / sub).glob("*.json")) if p.name != "inputs.json"]
    for p in files:
        if p.name in ("schema.json", "PROVENANCE.json"):
            continue
        v = json.loads(p.read_text(encoding="utf-8"))
        errs = schema_errors(v)
        if errs:
            out.append(f"{p.name}: {'; '.join(errs)}")
            continue
        got = json.loads(json.dumps(compute(v["statistic"], v["input"])))
        for k, want in v["expected"].items():
            if not _close(got[k], want, v["tolerance"]):
                out.append(f"{p.name}: {v['statistic']}.{k} expected {want}, got {got[k]}")
    return out


SUBDIRS = ("card", "prop", "lens", "erase", "noise")  # erase/ and noise/ are written by the app's code

GENERATORS = [
    ("dsr-n1", "deflated_sharpe", 41001, {"n": 250, "mean": 0.002, "sd": 0.01}, {"n_tries": 1}),
    ("dsr-n10", "deflated_sharpe", 41002, {"n": 250, "mean": 0.002, "sd": 0.01}, {"n_tries": 10}),
    ("dsr-n100", "deflated_sharpe", 41003, {"n": 500, "mean": 0.001, "sd": 0.012}, {"n_tries": 100}),
    ("mintrl", "min_track_record_length", 41004, {"n": 300, "mean": 0.003, "sd": 0.01}, {}),
    ("streak", "streak_underwater", 41005, {"n": 400, "mean": 0.0, "sd": 1.0}, {}),
    ("streak-zeros", "streak_underwater", 41008, {"n": 400, "mean": 0.0, "sd": 1.0, "zero_every": 4}, {}),
    ("maxdd", "max_drawdown", 41006, {"n": 500, "mean": 0.0002, "sd": 0.01}, {}),
]


def generate(d: Path) -> list[Path]:
    d.mkdir(parents=True, exist_ok=True)
    written = []
    prov = {"_note": "Every generator parameter, with where it comes from. Sim only: numpy default_rng(seed).normal; "
                     "no market data, no Tiingo or TradingView value, no PineTS output.", "vectors": {}}

    def put(vid, statistic, seed, gen, inp):
        v = {"schema": SCHEMA, "id": vid, "statistic": statistic, "seed": seed, "generator": gen, "input": inp,
             "expected": compute(statistic, inp), "tolerance": TOL}
        p = d / f"{vid}.json"
        p.write_text(json.dumps(v, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        written.append(p)
        prov["vectors"][vid] = {k: "chosen by the kit authors for coverage (no market source)" for k in gen}

    for vid, statistic, seed, gen, extra in GENERATORS:
        put(vid, statistic, seed, dict(gen, method="numpy.default_rng(seed).normal(mean, sd, n), rounded to 1e-10"),
            dict(extra, returns=_returns(seed, gen["n"], gen["mean"], gen["sd"], gen.get("zero_every", 0))))
    put("normal-cdf", "normal_cdf", 0, {"grid": "linspace(-6, 6, 25)"},
        {"x": [round(float(x), 10) for x in np.linspace(-6, 6, 25)]})
    put("expected-max", "expected_max_sharpe", 0, {"grid": "n in 2..1000"}, {"n": [2, 5, 10, 50, 100, 1000], "variance": 1.0})
    put("combined-n", "combined_n", 0, {"case": "10, 25 and 40 tries, two weight sets"}, {"rules": [10, 25, 40], "weight_sets": 2})
    rng = np.random.default_rng(41007)
    put("pbo", "pbo_cscv", 41007, {"rows": 256, "cols": 12, "sd": 0.01},
        {"matrix": [[round(float(x), 10) for x in row] for row in rng.normal(0, 0.01, (256, 12))], "partitions": 16})
    _snooping_vectors(put)
    written += generate_card(d, prov)
    written += generate_court(d / "court", prov)
    written += generate_intake(d / "court-intake", prov)
    written += generate_lifetime(d / "court-lifetime", prov)
    (d / "PROVENANCE.json").write_text(json.dumps(prov, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return written


def _snooping_vectors(put) -> None:
    """The grid tests on a null grid and on a grid with one planted version, and the mechanism
    control. The bootstrap p-values are counts out of `draws` from numpy's default_rng(seed) (PCG64): another
    language needs the same generator and draw order (quantwright/snooping.py) to match them; the haircut Sharpe
    values don't depend on the draws."""
    def grid(seed, planted_mean):
        rng = np.random.default_rng(seed)
        m = rng.normal(0, 0.01, (200, 6))
        m[:, 2] += planted_mean
        return [[round(float(x), 10) for x in row] for row in m]

    tests = {"draws": 500, "block": 10.0, "alpha": 0.05, "mcs_alpha": 0.10}
    for vid, seed, planted in (("snooping-null", 41009, 0.0), ("snooping-planted", 41010, 0.003)):
        put(vid, "snooping_grid", seed, {"rows": 200, "cols": 6, "sd": 0.01, "planted_column": 2,
                                         "planted_mean": planted, "draws": 500, "block": 10.0,
                                         "method": "numpy.default_rng(seed).normal(0, sd, (rows, cols)), planted_mean "
                                                   "added to the planted column, rounded to 1e-10"},
            dict(tests, seed=seed, matrix=grid(seed, planted)))
    rng = np.random.default_rng(41011)
    entries = rng.random(300) < 1 / 15
    position = [1.0 if entries[max(0, t - 5):t].any() else 0.0 for t in range(300)]
    put("negative-control", "mechanism_control", 41011,
        {"periods": 300, "entry_rate": 1 / 15, "hold": 5, "asset_mean": 0.0005, "asset_sd": 0.01, "shuffles": 200,
         "method": "default_rng(seed): entries = random(periods) < entry_rate, held the next `hold` periods; then "
                   "normal(asset_mean, asset_sd, periods), rounded to 1e-10"},
        {"position": position, "asset_returns": [round(float(x), 10) for x in rng.normal(0.0005, 0.01, 300)],
         "shuffles": 200, "seed": 41011})


def generate_card(d: Path, prov: dict) -> list[Path]:
    """vectors/card/ (cost ladder, Monte Carlo percentiles), vectors/prop/ (the prop replay), vectors/lens/ (the
    same-bar row), and vectors/app-shared/inputs.json, the returns that vectors/app-shared/generate.mjs runs through the
    app's own erase row and noise resampling to write vectors/erase/ and vectors/noise/."""
    written = []
    why = "chosen by the kit authors for coverage (no market source)"

    def put(sub, vid, statistic, seed, gen, inp):
        (d / sub).mkdir(parents=True, exist_ok=True)
        v = {"schema": SCHEMA, "id": f"{sub}-{vid}", "statistic": statistic, "seed": seed, "generator": gen,
             "input": inp, "expected": json.loads(json.dumps(compute(statistic, inp))), "tolerance": TOL}
        p = d / sub / f"{vid}.json"
        p.write_text(json.dumps(v, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        written.append(p)
        prov["vectors"][v["id"]] = {k: why for k in gen}

    rng = np.random.default_rng(43001)
    days = np.busday_offset(np.datetime64("2026-01-05"), np.arange(240), roll="forward")
    trades = []
    for i in range(80):
        ep = round(100 + float(rng.normal()) * 2, 4)
        xp = round(ep * (1 + 0.002 + float(rng.normal()) * 0.01), 4)
        trades.append({"entry_ts": f"{days[3 * i]}T14:30:00", "exit_ts": f"{days[3 * i + 2]}T20:00:00",
                       "side": "long" if i % 3 else "short", "qty": 10, "entry_price": ep, "exit_price": xp})
    put("card", "cost-ladder", "cost_ladder", 43001, {"trades": 80, "method": "default_rng(seed): entry 100 + 2 N(0,1), exit entry x "
                                       "(1.002 + 0.01 N(0,1)), every third trade short, rounded to 1e-4; one trade "
                                       "every 3 business days from 2026-01-05", "costs": "commission and slippage"},
        {"trades": trades, "capital": 100000.0,
         "costs": {"commission": {"value": 0.01, "unit": "per_share"}, "slippage": {"value": 2.0, "unit": "bp_notional"}}})
    vals = [round(float(x), 10) for x in np.random.default_rng(43002).normal(0.1, 1.0, 120)]
    put("card", "mc-band", "mc_band", 43002, {"values": 120, "method": "default_rng(seed).normal(0.1, 1, 120), rounded to 1e-10"},
        {"values": vals, "unit": "Equity (R)", "seed": 20261125})
    pnl = [round(float(x), 6) for x in np.random.default_rng(43003).normal(40.0, 300.0, 60)]
    put("prop", "replay", "prop_replay", 43003, {"pnl": 60, "method": "default_rng(seed).normal(40, 300, 60), rounded to 1e-6",
                                  "rules": "a trailing 2,000 limit, a 3,000 target, locked at 0"},
        {"pnl": pnl, "rules": {"drawdown": 2000.0, "target": 3000.0, "trailing": True, "lock": 0.0},
         "levels": [0.5, 1.0, 2.0], "n_paths": 10000, "seed": 20261202})
    rng = np.random.default_rng(43004)
    close = 100 + np.cumsum(rng.normal(0, 1, 200))
    high = [round(float(c + abs(x)), 4) for c, x in zip(close, rng.normal(0, 1.5, 200))]
    low = [round(float(c - abs(x)), 4) for c, x in zip(close, rng.normal(0, 1.5, 200))]
    exit_bars = sorted(int(i) for i in rng.choice(np.arange(1, 200), 40, replace=False))
    stops = [round(float(close[i - 1] - 1.0), 4) for i in exit_bars]
    targets = [round(float(close[i - 1] + 1.0), 4) if j % 5 else None for j, i in enumerate(exit_bars)]
    put("lens", "same-bar", "same_bar", 43004, {"bars": 200, "trades": 40, "method": "default_rng(seed): close = 100 + cumsum N(0,1); "
                                    "high/low = close +/- |N(0, 1.5)|; 40 exit bars; stop/target 1 under/over the "
                                    "previous close, every fifth trade with no target; rounded to 1e-4"},
        {"exit_bars": exit_bars, "stops": stops, "targets": targets, "high": high, "low": low})
    # The inputs only; the expected values come from the app's own code (vectors/app-shared/generate.mjs)
    cases = []
    for vid, seed, n, mean, sd, measure, bar in (("planted-sharpe", 43101, 200, 0.008, 0.02, "sharpe", 0.0),
                                                 ("planted-expectancy", 43102, 80, 0.003, 0.015, "expectancy", 0.0),
                                                 ("weak-sharpe", 43103, 60, 0.0005, 0.02, "sharpe", 0.0),
                                                 ("winrate", 43104, 50, 0.002, 0.01, "win_rate", 0.5),
                                                 ("profit-factor", 43105, 70, 0.002, 0.01, "profit_factor", 1.0),
                                                 ("few-trades", 43106, 8, 0.01, 0.01, "sharpe", 0.0)):
        cases.append({"id": vid, "seed": seed, "generator": {"n": n, "mean": mean, "sd": sd, "method": "numpy.default_rng"
                      "(seed).normal(mean, sd, n), rounded to 1e-10"}, "returns": _returns(seed, n, mean, sd),
                      "measure": measure, "bar": bar})
        prov["vectors"][f"erase-{vid}"] = {k: why for k in ("n", "mean", "sd", "method", "source")}
        prov["vectors"][f"noise-{vid}"] = {k: why for k in ("n", "mean", "sd", "method", "source")}
    (d / "app-shared").mkdir(parents=True, exist_ok=True)
    p = d / "app-shared" / "inputs.json"
    p.write_text(json.dumps({"cases": cases, "noise_metrics": ["win_rate", "profit_factor", "expectancy"]}, indent=1,
                            sort_keys=True) + "\n", encoding="utf-8")
    written.append(p)
    return written


def _court_weeks(rng, weeks: int, rate: float, mean: float, sd: float, beta: float = 0.0, start: str = "2027-01-04",
                 gap_every: int = 0) -> list[dict]:
    """Seeded weekly blocks of x and z = x - b. Per week: k ~ Poisson(5 rate) trades, x = mean + sd t3/sqrt(3),
    b = beta + 0.12 N(0, 1) (the mean of 100 matched random entries), every `gap_every`-th week empty."""
    import datetime as dt
    out, monday = [], dt.date.fromisoformat(start)
    for w in range(weeks):
        k = 0 if gap_every and (w + 1) % gap_every == 0 else int(rng.poisson(5 * rate))
        x = mean + sd * rng.standard_t(3, k) / np.sqrt(3.0)
        b = beta + 0.12 * rng.normal(0.0, 1.0, k)
        day = monday + dt.timedelta(days=7 * w)
        out.append({"week": court.iso_week(day.isoformat()), "settle_date": (day + dt.timedelta(days=4)).isoformat(),
                    "x_y": round(float(x.sum()), 10), "x_k": k, "z_y": round(float((x - b).sum()), 10), "z_k": k,
                    "z_b": round(float(b.sum()), 10), "days": 5 * (w + 1)})
    return out


def _bt(weeks: list[dict]) -> tuple[list[dict], list[dict]]:
    return ([{"week": w["week"], "y": w["x_y"], "k": w["x_k"]} for w in weeks],
            [{"week": w["week"], "y": w["z_y"], "k": w["z_k"], "b": w["z_b"]} for w in weeks])


# (id, seed, backtest {weeks, rate, mean, sd, beta}, n_eff, forward {weeks, rate, mean, sd, beta, gap_every}, extra)
COURT_LEDGERS = [
    ("ledger-null", 42101, dict(weeks=120, rate=2.0, mean=0.3, sd=1.2, beta=0.0), 10,
     dict(weeks=150, rate=2.0, mean=0.0, sd=1.2, beta=0.0, gap_every=9), {}),
    ("ledger-true", 42102, dict(weeks=120, rate=2.0, mean=0.3, sd=1.2, beta=0.0), 10,
     dict(weeks=150, rate=2.0, mean=0.3, sd=1.2, beta=0.0, gap_every=0), {}),
    ("ledger-half", 42103, dict(weeks=120, rate=2.0, mean=0.4, sd=1.0, beta=0.0), 5,
     dict(weeks=200, rate=2.0, mean=0.2, sd=1.0, beta=0.0, gap_every=0), {}),
    ("ledger-drift", 42104, dict(weeks=120, rate=2.0, mean=0.4, sd=1.2, beta=0.1), 5,
     dict(weeks=150, rate=2.0, mean=0.1, sd=1.2, beta=0.1, gap_every=0), {}),
    ("ledger-futility", 42118, dict(weeks=120, rate=2.0, mean=0.3, sd=1.2, beta=0.0), 5,
     dict(weeks=90, rate=2.0, mean=0.15, sd=1.2, beta=0.0, gap_every=0), {}),
    ("ledger-no-trades", 42119, dict(weeks=120, rate=0.4, mean=0.3, sd=1.2, beta=0.0), 1,
     dict(weeks=6, rate=0.0, mean=0.0, sd=1.2, beta=0.0, gap_every=0), {}),
    ("ledger-day-one-luck", 42105, dict(weeks=60, rate=1.0, mean=0.02, sd=1.2, beta=0.0), 100,
     dict(weeks=10, rate=1.0, mean=0.0, sd=1.2, beta=0.0, gap_every=0), {}),
    ("ledger-day-one-random", 42106, dict(weeks=60, rate=1.0, mean=0.3, sd=1.0, beta=0.3), 2,
     dict(weeks=10, rate=1.0, mean=0.3, sd=1.0, beta=0.3, gap_every=0), {}),
    ("ledger-slow", 42107, dict(weeks=150, rate=0.2, mean=0.12, sd=1.2, beta=0.0), 1,
     dict(weeks=10, rate=0.2, mean=0.1, sd=1.2, beta=0.0, gap_every=0), {}),
    ("ledger-few-trades", 42108, dict(weeks=8, rate=0.7, mean=0.3, sd=1.2, beta=0.0), 1,
     dict(weeks=1, rate=1.0, mean=0.0, sd=1.0, beta=0.0, gap_every=0), {"take_trades": 29}),
    ("ledger-few-weeks", 42109, dict(weeks=4, rate=4.0, mean=0.3, sd=1.2, beta=0.0), 1,
     dict(weeks=1, rate=1.0, mean=0.0, sd=1.0, beta=0.0, gap_every=0), {}),
    ("ledger-refused-spread", 42110, dict(weeks=20, rate=1.0, mean=0.3, sd=0.0, beta=0.0), 1,
     dict(weeks=1, rate=1.0, mean=0.0, sd=1.0, beta=0.0, gap_every=0), {}),
    ("ledger-refused-unpriced", 42111, dict(weeks=20, rate=1.0, mean=0.3, sd=1.2, beta=0.0), 1,
     dict(weeks=1, rate=1.0, mean=0.0, sd=1.0, beta=0.0, gap_every=0), {"unpriced": True}),
]


def _take(bl: list[dict], n: int) -> list[dict]:
    out, left = [], n
    for b in bl:
        if left <= 0:
            break
        if b["k"] > left:
            b = dict(b, y=round(b["y"] * left / b["k"], 10), k=left, **({"b": round(b["b"] * left / b["k"], 10)}
                                                                         if "b" in b else {}))
        out.append(b)
        left -= b["k"]
    return out


def generate_court(d: Path, prov: dict) -> list[Path]:
    """vectors/court/: section 5's expected values plus seeded ledgers, checks and baseline draws."""
    d.mkdir(parents=True, exist_ok=True)
    written = []
    why = "chosen by the kit authors for coverage (no market source)"
    spec5 = "the acceptance values in the court's written specification"

    def put(vid, statistic, seed, gen, inp):
        v = {"schema": SCHEMA, "id": f"court-{vid}", "statistic": statistic, "seed": seed, "generator": gen,
             "input": inp, "expected": json.loads(json.dumps(compute(statistic, inp))), "tolerance": TOL}
        p = d / f"{vid}.json"
        p.write_text(json.dumps(v, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        written.append(p)
        prov["vectors"][f"court-{vid}"] = {k: (spec5 if k == "source" else why) for k in gen}

    u = [round(float(x), 10) for x in np.linspace(-40, 40, 81)] + [-5.0000001, -5.0, -4.9999999, -2.0000001, -2.0,
                                                                     2.0, 2.0000001, -1e-9, 0.0, 1e-9]
    put("kernel", "court_kernel", 0, {"source": "5.1, 5.2", "grid": "ln_phi on -40..40 and both sides of -5, -2, 2"},
        {"u": u, "log_mix": [[10.0, 50.0, 5.0], [-3.0, 50.0, 5.0], [0.0, 1.0, 1.0], [40.0, 30.0, 2.0],
                             [-60.0, 30.0, 2.0]],
         "rho": [[0.3, 1.5], [0.5, 2.66], [0.1, 1.0], [2.0, 0.25]], "rho_for": [100.0, 1.0]})
    put("log-e", "court_log_e", 0, {"source": "5.3"},
        {"blocks": [{"y": y, "k": k} for y, k in zip([3, -2, 4.5, 1, -1.5, 2, 0.5, 3.5, -0.5, 2.5],
                                                      [4, 3, 5, 2, 3, 4, 2, 5, 3, 4])],
         "tests": [{"name": "ZERO", "m": 0.0, "side": 1, "rho": 19.475922, "s2f": 1.5},
                   {"name": "CLAIM", "m": 0.3, "side": -1, "rho": 19.475922, "s2f": 1.5}]})
    put("claim", "court_claim", 0, {"source": "5.4"},
        {"m_bt": 0.30, "s2_bt": 2.25, "n_bt": 300, "n_eff": [1, 2, 10, 50, 200, 1.2]})
    put("trades-needed", "court_trades_needed", 0, {"source": "5.5"},
        {"cases": [dict(delta=dl, s2=s2, q=q, p=p, kind=kd) for dl, s2, q in ((0.5, 2.66, 11), (0.3, 1.46, 6),
                                                                              (0.2, 1.0, 6), (0.1, 1.5, 3))
                   for kd in ("end", "mid") for p in (50, 80, 90)]})
    for vid, seed, bt, n_eff, fw, extra in COURT_LEDGERS:
        rng = np.random.default_rng(seed)
        xb, zb = _bt(_court_weeks(rng, **bt))
        if "take_trades" in extra:
            xb, zb = _take(xb, extra["take_trades"]), _take(zb, extra["take_trades"])
        fwd = _court_weeks(rng, start="2029-01-01", **fw)
        put(vid, "court_ledger", seed, dict({f"backtest_{k}": v for k, v in bt.items()},
                                            **{f"forward_{k}": v for k, v in fw.items()}, n_eff=n_eff,
                                            method="_court_weeks: Poisson(5 rate) trades a week, t3 shape, "
                                                   "b = beta + 0.12 N(0,1); rounded to 1e-10"),
            {"x_blocks": xb, "z_blocks": zb, "trading_days": 5 * len(xb), "n_eff": n_eff,
             "unpriced": bool(extra.get("unpriced")), "freeze_id": f"SIM-{vid}", "since": "2029-01-01",
             "weeks": fwd})
    rng = np.random.default_rng(42120)
    xb, zb = _bt(_court_weeks(rng, weeks=120, rate=2.0, mean=0.3, sd=1.2))
    turned = _court_weeks(rng, start="2029-01-01", weeks=80, rate=2.0, mean=0.3, sd=1.2) + \
        _court_weeks(rng, start="2030-07-15", weeks=120, rate=2.0, mean=-0.3, sd=1.2)
    put("ledger-turned", "court_ledger", 42120, {"case": "80 weeks as the backtest, then 120 weeks with its edge the other way round",
                                                 "method": "_court_weeks, rounded to 1e-10"},
        {"x_blocks": xb, "z_blocks": zb, "trading_days": 5 * len(xb), "n_eff": 10, "unpriced": False,
         "freeze_id": "SIM-ledger-turned", "since": "2029-01-01", "weeks": [dict(w, days=5 * (j + 1)) for j, w in enumerate(turned)]})
    for vid, seed, wk, mean in (("check-shown", 42201, 80, 0.4), ("check-not-yet", 42202, 30, 0.15),
                                ("check-negative", 42203, 40, -0.1)):
        rng = np.random.default_rng(seed)
        bl = [{"week": w["week"], "y": w["x_y"], "k": w["x_k"]} for w in _court_weeks(rng, wk, 2.0, mean, 1.2)]
        put(vid, "court_check", seed, {"weeks": wk, "rate": 2.0, "mean": mean, "sd": 1.2,
                                       "method": "_court_weeks, x only"},
            {"blocks": bl, "unit": 1.0, "n_versions": 3})
    put("baseline", "court_baseline", 0, {"case": "seeds and draws for two trades at 19, 20, 57 and 300 candidates"},
        {"freeze_id": "SIM-freeze-1", "i": [0, 7], "candidates": [19, 20, 57, 300],
         "z": [[0.8, [0.1 * j - 1.0 for j in range(25)]], [0.5, [0.2] * 19]]})
    rng = np.random.default_rng(42301)
    trades = [{"id": f"t{j}", "exit": f"2027-03-{1 + j % 5:02d}T16:00", "entry": f"2027-03-01T{9 + j % 3:02d}:30",
               "symbol": ["SIM-A", "SIM-B"][j % 2], "side": ["long", "short"][(j // 2) % 2]} for j in range(12)]
    perm = [int(x) for x in rng.permutation(12)]
    put("order", "court_order", 42301, {"case": "12 trades with tied exits, shuffled; 4 forward"},
        {"backtest": [trades[j] for j in perm[:8]], "forward": [trades[j] for j in perm[8:]]})
    put("window-daily", "court_window", 0, {"case": "daily bars: k from 2 up to C >= 20, near the settle and the start"},
        {"kind": "daily", "n_bars": 300, "bars_per_day": 1.0, "freeze_id": "SIM-daily",
         "cases": [{"i": 0, "entry": 150, "hold": 3, "last": 160}, {"i": 1, "entry": 150, "hold": 1, "last": 299},
                   {"i": 2, "entry": 3, "hold": 5, "last": 40}, {"i": 3, "entry": 290, "hold": 8, "last": 299},
                   {"i": 4, "entry": 100, "hold": 30, "last": 120}]})
    put("window-weekly", "court_window", 0, {"case": "weekly bars: k from 1, some at the cap of 60, some dropped"},
        {"kind": "weekly", "n_bars": 150, "bars_per_day": 0.2, "freeze_id": "SIM-weekly",
         "cases": [{"i": 0, "entry": 75, "hold": 2, "last": 149}, {"i": 1, "entry": 140, "hold": 4, "last": 145},
                   {"i": 2, "entry": 10, "hold": 52, "last": 70}, {"i": 3, "entry": 5, "hold": 40, "last": 50},
                   {"i": 4, "entry": 120, "hold": 10, "last": 131}]})
    days = [d for d in range(10) for _ in range(13)]
    sessions = ["rth" if m < 12 else "eth" for _ in range(10) for m in range(13)]
    put("window-intraday", "court_window", 0, {"case": "13 bars a day (12 RTH, 1 ETH), +-2 trading days"},
        {"kind": "intraday", "days": days, "sessions": sessions, "freeze_id": "SIM-intraday",
         "cases": [{"i": 0, "entry": 65, "hold": 4, "last": 129}, {"i": 1, "entry": 64, "hold": 2, "last": 129},
                   {"i": 2, "entry": 2, "hold": 3, "last": 129}, {"i": 3, "entry": 60, "hold": 30, "last": 80}]})
    for vid, seed, b in (("freeze-b2", 42501, 2), ("freeze-b4", 42502, 4), ("freeze-b4-few", 42503, 4)):
        rng = np.random.default_rng(seed)
        xb, zb = _bt(_court_weeks(rng, weeks=12 if vid.endswith("few") else 120, rate=2.0, mean=0.6, sd=1.0))
        put(vid, "court_freeze_blocks", seed, {"backtest_weeks": len(xb), "block_weeks": b,
                                               "method": "_court_weeks, rounded to 1e-10"},
            {"x_blocks": xb, "z_blocks": zb, "trading_days": 5 * len(xb), "n_eff": 3, "block_weeks": b,
             "block_length": [{"max_hold": 7}, {"max_hold": 7.01}, {"max_hold": 14}, {"max_hold": 15.5},
                              {"holds": [2] * 95 + [40] * 5}, {"holds": [2] * 94 + [40] * 6}, {"holds": []},
                              {"max_hold": 3, "holds": [30] * 10}, {"holds": [0.04, 1, 3]}, {"max_hold": 183}]})
    for vid, seed, n, gap, known in (("normal-range", 42601, 120, 5, True), ("normal-range-no-account", 42602, 34, 12, False),
                                     ("normal-range-few", 42603, 19, 5, True)):
        rng = np.random.default_rng(seed)
        first, at, tr = _dt.date(2022, 1, 3), 0, []
        for _ in range(n):
            at += int(rng.integers(0, 2 * gap))
            ret = round(float(rng.normal(0.002, 0.02)), 10)
            tr.append({"exit": (first + _dt.timedelta(days=at)).isoformat(), "ret": ret, "account": round(ret / 2, 10) if known else None})
        last = (first + _dt.timedelta(days=at + 9)).isoformat()
        w = court.week_ordinal(court.iso_week(last))
        put(vid, "court_normal_range", seed, {"trades": n, "days_between": gap, "method": "exits 0 to 2 x days_between days apart, normal returns"},
            {"trades": tr, "first": first.isoformat(), "last": last, "seed": 4_000_000_000 + n,
             "since": [{"trades": tr[-m:], "weeks": wk} for m, wk in ((5, None), (12, [w - 14, w]), (min(n, 34), [w - 60, w]))]
             + [{"trades": [dict(t, ret=-0.03, account=-0.03 if known else None) for t in tr[-10:]], "weeks": [w + 20, w + 40]}]})
    # A fast rule: 40 trades a week and one quiet week of 14, so only a few futures ever look at their last 10 trades.
    rng, first, tr = np.random.default_rng(42604), _dt.date(2022, 1, 3), []
    for w in range(18):
        for k in range(14 if w == 9 else 40):
            ret = round(float(rng.normal(0.0002, 0.002)), 10)
            tr.append({"exit": f"{(first + _dt.timedelta(days=7 * w + k % 5)).isoformat()}T{k // 5 + 8:02d}:00:00Z", "ret": ret, "account": ret})
    ten = [dict(t, ret=abs(t["ret"]) + 1e-4, account=abs(t["ret"]) + 1e-4) for t in tr[-12:]]
    ten[6] = dict(ten[6], ret=-0.001, account=-0.001)
    put("normal-range-fast", "court_normal_range", 42604, {"trades": len(tr), "method": "40 trades a week, one week of 14, normal returns"},
        {"trades": tr, "first": first.isoformat(), "last": (first + _dt.timedelta(days=7 * 18)).isoformat(), "seed": 4_000_000_604,
         "since": [{"trades": ten, "weeks": None}, {"trades": tr[-34:], "weeks": None}]})
    put("iso-week", "court_iso_week", 0, {"case": "year edges (ISO weeks 1, 52, 53)"},
        {"days": ["2026-01-01", "2026-12-28", "2026-12-31", "2027-01-03", "2027-01-04", "2020-12-31", "2021-01-03",
                  "2024-12-30", "2029-01-05"]})
    return written


def _intake_row(f: dict) -> dict:
    """A court_freezes row's statistics from a frozen dict (the columns the intake reads); block_weeks when b > 1."""
    return {"n_eff": int(f["n_eff"]), "n_bt": f["n_bt"], "b_bt": f["B_bt"], "m_bt": f["m_bt"], "s2_bt": f["s2_bt"],
            "q_bt": f["q_bt"], "r_bt": f["r_bt"], "beta_bt": f["beta_bt"], "s2z_bt": f["s2z_bt"], "c": f["c"],
            **({"block_weeks": f["block_weeks"]} if "block_weeks" in f else {})}


def generate_lifetime(d: Path, prov: dict) -> list[Path]:
    """vectors/court-lifetime/: a freeze's e-value for the lifetime check (section 4.8) on its b-week blocks,
    b = 1, 2 and 4, stopped at the court's bar (ln 40) and at higher e-LOND bars, from the weeks
    as stored (late weeks not counted, an open block not counted). Seeded Sim weeks only."""
    import datetime as dt
    d.mkdir(parents=True, exist_ok=True)
    why = "chosen by the kit authors for coverage (no market source)"
    cases, names = [], []
    for b in (1, 2, 4):
        rng = np.random.default_rng(42600 + b)
        xb, zb = _bt(_court_weeks(rng, weeks=120, rate=2.0, mean=0.6, sd=1.0))
        row = _intake_row(court.freeze(xb, zb, 5 * len(xb), 3, block_weeks=b))
        for name, seed, mean, n_wk, late_every in (("true", 42610 + b, 0.6, 60, 0), ("null", 42620 + b, 0.0, 60, 0),
                                                   ("weak-late", 42630 + b, 0.25, 60, 9), ("early", 42640 + b, 0.6, 7, 0)):
            fwd = _court_weeks(np.random.default_rng(seed), n_wk, 2.0, mean, 1.0, start="2029-01-01")
            weeks = [{"iso_week": w["week"], "net_sum": w["x_y"], "k": w["x_k"], "baseline_sum": w["z_y"],
                      "late": bool(late_every and (j + 1) % late_every == 0)} for j, w in enumerate(fwd)]
            mon = dt.date.fromisoformat("2029-01-01") + dt.timedelta(days=7 * n_wk)
            cases.append({"row": row, "weeks": weeks, "now": f"{mon.isoformat()}T00:00:01Z"})
            names.append(f"b{b}-{name}")
    inp = {"bars": [court.LN40, 7.5, 10.0], "cases": cases}
    v = {"schema": SCHEMA, "id": "court-lifetime", "statistic": "court_lifetime", "seed": 42600,
         "generator": {"cases": names, "method": "_court_weeks, rounded to 1e-10; the freeze row from court.freeze on a "
                       "seeded Sim backtest at block_weeks b; 60 forward weeks leave the last 2- and 4-week block open"},
         "input": inp, "expected": json.loads(json.dumps(compute("court_lifetime", inp))), "tolerance": TOL}
    p = d / "lifetime.json"
    p.write_text(json.dumps(v, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    prov["vectors"]["court-lifetime"] = {k: why for k in v["generator"]}
    return [p]


def generate_intake(d: Path, prov: dict) -> list[Path]:
    """vectors/court-intake/: the weekly intake's calendar (settle, late) and the state both sides compute from the
    weeks that arrived. Seeded Sim weeks only."""
    import datetime as dt
    d.mkdir(parents=True, exist_ok=True)
    why = "chosen by the kit authors for coverage (no market source)"
    rng = np.random.default_rng(42401)
    bt = dict(weeks=120, rate=2.0, mean=0.6, sd=1.0, beta=0.0)
    xb, zb = _bt(_court_weeks(rng, **bt))
    row = _intake_row(court.freeze(xb, zb, 5 * len(xb), 3))
    first_at = "2028-12-28T15:30:00Z"

    def weeks_of(fwd, late_every=0, drop_every=0, drop_idx=()):
        out = []
        for j, w in enumerate(fwd):
            if (drop_every and (j + 1) % drop_every == 0) or j in drop_idx:
                continue
            out.append({"iso_week": w["week"], "net_sum": w["x_y"], "k": w["x_k"], "baseline_sum": w["z_y"],
                        "late": bool(late_every and (j + 1) % late_every == 0)})
        return out

    def now_after(fwd):
        mon = dt.date.fromisoformat("2029-01-01") + dt.timedelta(days=7 * len(fwd))
        return f"{mon.isoformat()}T00:00:01Z"

    scenarios = []
    for name, seed, mean, n_wk, kw in (("on-time-true", 42402, 0.6, 150, {}), ("on-time-null", 42403, 0.0, 150, {}),
                                       ("gaps-and-late", 42404, 0.6, 150, {"late_every": 7, "drop_every": 11}),
                                       ("early-days", 42405, 0.6, 4, {}),
                                       ("five-percent-gaps", 42407, 0.6, 150, {"drop_every": 20}),
                                       ("three-missing-in-last-13", 42408, 0.6, 150, {"drop_idx": (140, 141, 142)}),
                                       ("null-with-gaps", 42409, 0.0, 150, {"drop_every": 4})):
        fwd = _court_weeks(np.random.default_rng(seed), n_wk, 2.0, mean, 1.0, start="2029-01-01")
        scenarios.append((name, {"row": row, "weeks": weeks_of(fwd, **kw), "first_at": first_at, "now": now_after(fwd)}))
    fwd = _court_weeks(np.random.default_rng(42410), 150, 2.0, 0.6, 1.0, start="2029-01-01")
    worst = sorted(range(150), key=lambda j: fwd[j]["x_y"])[:22]           # the 15% worst weeks, withheld
    scenarios.append(("withheld-worst-15", {"row": row, "weeks": weeks_of(fwd, drop_idx=set(worst)),
                                            "first_at": first_at, "now": now_after(fwd)}))
    day_one = dict(row, c=-0.05)
    scenarios.append(("day-one", {"row": day_one, "weeks": weeks_of(_court_weeks(np.random.default_rng(42406), 6, 2.0,
                                                                                0.0, 1.2, start="2029-01-01")),
                                  "first_at": first_at, "now": "2029-02-20T00:00:01Z"}))
    inp = {"calendar": [{"iso_week": w, "received": r} for w, r in (
        ("2029-W01", ["2029-01-08T00:00:00Z", "2029-01-15T00:00:00Z", "2029-01-15T00:00:01Z", "2029-01-14T23:59:59Z"]),
        ("2026-W53", ["2027-01-04T00:00:00Z", "2027-01-11T00:00:00Z", "2027-01-11T00:00:01Z"]),
        ("2027-W01", ["2027-01-11T00:00:00Z", "2027-01-18T00:00:01Z"]))],
           "scenarios": [s for _, s in scenarios]}
    v = {"schema": SCHEMA, "id": "court-intake", "statistic": "court_intake", "seed": 42401,
         "generator": {"scenarios": [n for n, _ in scenarios], "method": "_court_weeks, rounded to 1e-10; the freeze row "
                       "from court.freeze on a seeded Sim backtest"},
         "input": inp, "expected": json.loads(json.dumps(compute("court_intake", inp))), "tolerance": TOL}
    p = d / "intake.json"
    p.write_text(json.dumps(v, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    prov["vectors"]["court-intake"] = {k: why for k in v["generator"]}
    return [p]
