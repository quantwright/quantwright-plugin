# SPDX-License-Identifier: MIT
"""`SIM:IDX1`, the kit half: a synthetic index future, synthetic, not market data.

Tick 0.25, point value 5 (the Sim's own money per point, never real dollars), one daily bar per weekday covering
09:30-16:00 New York, no holidays. The bars are the course
generator's `market()` (course/sim/simmarket.py, every data-quality hook off, effect off) on design 6 (scale 1, first
level 4000, 1,000,000 contracts a day), with every price then snapped to the tick grid. The server's
`lib/sim/simMarket.ts` `buildFixtureCsv` is the same generator: the same seed and calendar give the same bars, byte
for byte in the server's CSV format (`vectors/sim/idx1.json`, made by the server's code).

The server's own `SIM:IDX1` file comes from a private seed that is never in the kit; a seed you choose here makes a
different synthetic market with the same contract terms.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np

LABEL = "synthetic, not market data"
SYMBOL = "SIM:IDX1"
TICK_SIZE = 0.25
POINT_VALUE = 5.0
SESSION = "09:30-16:00 America/New_York, Monday to Friday, no holidays"
FROM, TO = "2006-01-02", "2025-12-31"           # the server's calendar for SIM:IDX1
DESIGN = 6                                      # the generator's stream id: default_rng([seed, 6])

# The course generator's design constants (fixed 9 Nov 2026, never fitted to data); design 6 is SIM:IDX1.
MU, DF = 0.0003, 6
REGIME_VOL, STAY = (0.008, 0.020), (0.99, 0.96)
GARCH_A, GARCH_B = 0.05, 0.90
OVERNIGHT, BARS = 0.20, 78
SCALE, FIRST_LEVEL, CONTRACTS = 1.0, 4000.0, 1_000_000
_I = np.arange(BARS)
U = 1 + 3 * np.exp(-_I / 4) + 1.5 * np.exp(-(BARS - 1 - _I) / 4)
V = np.concatenate([[OVERNIGHT], (1 - OVERNIGHT) * U / U.sum()])
TYPICAL_VOL = np.sqrt(0.8 * REGIME_VOL[0] ** 2 + 0.2 * REGIME_VOL[1] ** 2)


def weekdays(start: str = FROM, end: str = TO) -> np.ndarray:
    d = np.arange(np.datetime64(start, "D"), np.datetime64(end, "D") + np.timedelta64(1, "D"), dtype="datetime64[D]")
    return d[np.is_busday(d)]


def _t(rng, size):
    return rng.standard_t(DF, size) * np.sqrt((DF - 2) / DF)


def _round_half_up(x: np.ndarray) -> np.ndarray:
    """JavaScript's Math.round (ties toward +infinity), which the server's snapToTick uses."""
    f = np.floor(x)
    return f + (x - f >= 0.5)


def snap(px: np.ndarray, tick: float = TICK_SIZE) -> np.ndarray:
    return _round_half_up(px / tick) * tick


def market(seed: int, start: str = FROM, end: str = TO) -> dict:
    """Daily bars of SIM:IDX1 for `seed` on the weekdays from `start` to `end`, every price on the tick grid."""
    if int(seed) < 0:
        raise ValueError("seed must be a non-negative integer")
    days = weekdays(start, end)
    T = len(days)
    if T < 1:
        raise ValueError("the calendar has no weekday")
    rng = np.random.default_rng([int(seed), DESIGN])
    u_regime = rng.random(T)
    z = _t(rng, T)
    e = _t(rng, (T, BARS + 1)) * np.sqrt(V)
    hl = np.abs(rng.standard_normal((T, BARS, 2)))
    vol_noise = rng.lognormal(0.0, 0.25, (T, BARS))
    rng.standard_normal(T)                      # the course generator's `signal`, drawn last; unused (effect off)

    regime, sigma, r = np.zeros(T, int), np.zeros(T), np.zeros(T)
    h = 1.0
    for t in range(T):
        if t > 0:
            regime[t] = regime[t - 1] if u_regime[t] < STAY[regime[t - 1]] else 1 - regime[t - 1]
            h = (1 - GARCH_A - GARCH_B) + GARCH_A * z[t - 1] ** 2 + GARCH_B * h
        sigma[t] = SCALE * REGIME_VOL[regime[t]] * np.sqrt(h)
        r[t] = MU + sigma[t] * z[t]

    x = e + V * (z - e.sum(1))[:, None]
    pieces = sigma[:, None] * x + MU * V
    prev_close = np.log(FIRST_LEVEL) + np.concatenate([[0.0], np.cumsum(r)[:-1]])
    path = prev_close[:, None] + np.cumsum(pieces, axis=1)
    o, c = path[:, :-1], path[:, 1:]
    bar_sd = sigma[:, None] * np.sqrt(V[1:])
    hi = np.maximum(o, c) + 0.5 * hl[..., 0] * bar_sd
    lo = np.minimum(o, c) - 0.5 * hl[..., 1] * bar_sd
    o, hi, lo, c = (np.round(np.exp(a), 2) for a in (o, hi, lo, c))
    rel = sigma[:, None] / (SCALE * TYPICAL_VOL) * np.ones((1, BARS))
    volume = np.round(CONTRACTS / BARS * U / U.mean() * rel * vol_noise).astype(np.int64)
    return {"session_date": days, "open": snap(o[:, 0]), "high": snap(hi.max(1)), "low": snap(lo.min(1)),
            "close": snap(c[:, -1]), "volume": volume.sum(1)}


def _num(x: float) -> str:
    """JavaScript's shortest number text for the values a bar holds (on the tick grid, or a whole volume)."""
    s = repr(float(x))
    return s[:-2] if s.endswith(".0") else s


def csv_text(a: dict) -> str:
    """The server's fixture CSV format (`toFixtureCsv`): a header and one line per day."""
    lines = ["date,open,high,low,close,volume"]
    for i in range(len(a["close"])):
        lines.append(f"{a['session_date'][i]},{_num(a['open'][i])},{_num(a['high'][i])},{_num(a['low'][i])},"
                     f"{_num(a['close'][i])},{int(a['volume'][i])}")
    return "\n".join(lines) + "\n"


def sha256(a: dict) -> str:
    return hashlib.sha256(csv_text(a).encode("utf-8")).hexdigest()


def contract() -> dict:
    return {"symbol": SYMBOL, "tick_size": TICK_SIZE, "point_value": POINT_VALUE, "session": SESSION,
            "label": LABEL}


def build(seed: int, out, start: str = FROM, end: str = TO) -> str:
    """`qwk sim-market SIM:IDX1`: bars.parquet, dataset.toml and SIM.json in `out`."""
    from pathlib import Path

    from . import sim
    from .util import Refused, iso, utcnow
    try:
        a = market(seed, start, end)
    except ValueError as e:
        raise Refused(f"SIM:IDX1 couldn't be built ({e}). Nothing was counted.")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    sim._write(a, out / "bars.parquet")
    (out / "dataset.toml").write_text(
        f'# {LABEL}\ncontract = "qw-data-1"\nkind = "bars"\nsymbol = "{SYMBOL}"\n'
        f'source = "Sim seed {int(seed)}, SIM:IDX1 generator (design {DESIGN})"\nvenue = "SIM"\nbar = "1d"\n'
        f'original_tz = "America/New_York"\nstamp = "open"\nprice_units = "dollars"\nadjustment = "none"\n'
        f'retrieved_at = "{iso(utcnow())}"\ndata = "bars.parquet"\n', encoding="utf-8")
    (out / "SIM.json").write_text(json.dumps({**contract(), "seed": int(seed), "from": start, "to": end,
                                              "bars": len(a["close"]), "csv_sha256": sha256(a)}, indent=1) + "\n",
                                  encoding="utf-8")
    return (f"{SYMBOL}: {len(a['close'])} daily bars written to {out} ({LABEL}). Tick {TICK_SIZE:g}, point value "
            f"{POINT_VALUE:g} (the Sim's own money per point), session {SESSION}. Seed {int(seed)}: the server's "
            f"{SYMBOL} has its own private seed, so its bars are not these.")
