# SPDX-License-Identifier: MIT
"""Family-shaped Sim generators and their drills. Synthetic, not market data.

Four generators, each with one planted effect that is stated in its `planted` block and can be switched off
(`effect=False` is the null market of the same shape):
- `pairs`: two prices tied by a hedge ratio, whose spread mean-reverts with a stated half-life;
- `cross_section`: a panel of names whose published signal predicts the next day's return by a stated slope, with
  delistings on stated dates at a stated delisting return;
- `carry`: assets whose published carry rate is earned as a stated share of the next day's excess return;
- `events`: one name with dated events whose published surprise sign is followed by a stated signed drift.

Two drills:
- regime break: `break_at` (a day index) switches the planted effect off from that day on, in every generator
  (for `pairs`, the spread becomes a random walk: the pair breaks);
- cost spike: `cost_spike` puts a half-spread column on bars, multiplied by a stated factor inside a window, and
  `stated_cost_change` is the exact amount a fixed trade list's net result moves.

Same seed, same numbers: each generator draws from numpy's default_rng([seed, family id]). `truth` holds the parts a
test needs to check the plant exactly (never written beside the data by `write`).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

LABEL = "synthetic, not market data"
START = np.datetime64("2015-01-02")
FAMILY_ID = {"pairs": 101, "cross_section": 102, "carry": 103, "events": 104}
KINDS = ("pairs", "cross-section", "carry", "events")


def _days(n: int) -> np.ndarray:
    return np.busday_offset(START, np.arange(n), roll="forward")


def _check(days: int, break_at) -> int:
    if days < 100 or days > 20_000:
        raise ValueError("days must be 100 to 20000")
    if break_at is None:
        return days
    if not 1 <= int(break_at) < days:
        raise ValueError("break_at must be a day index inside the market (1 to days - 1)")
    return int(break_at)


def _on(days: int, until: int, effect: bool) -> np.ndarray:
    """1.0 on the days the planted effect is on (before the break), else 0.0."""
    on = np.zeros(days)
    if effect:
        on[:until] = 1.0
    return on


def _out(family, seed, params, planted, dates, truth, **data) -> dict:
    return {"family": family, "label": LABEL, "seed": int(seed), "params": params, "planted": planted,
            "session_date": dates, "truth": truth, **data}


def pairs(seed: int, days: int = 1500, hedge_ratio: float = 1.5, half_life: float = 10.0, spread_sd: float = 0.004,
          break_at: int | None = None, effect: bool = True) -> dict:
    """log A = alpha + hedge_ratio x log B + s, with s an AR(1) of coefficient 0.5^(1/half_life) while the effect is on
    and a random walk after the break (or throughout when off)."""
    until = _check(days, break_at)
    rng = np.random.default_rng([int(seed), FAMILY_ID["pairs"]])
    lb = np.log(50.0) + np.cumsum(rng.normal(0.0, 0.012, days))
    eta = rng.normal(0.0, spread_sd, days)
    phi = 0.5 ** (1.0 / half_life)
    coef = np.where(_on(days, until, effect) > 0, phi, 1.0)
    s = np.empty(days)
    s[0] = eta[0]
    for t in range(1, days):
        s[t] = coef[t] * s[t - 1] + eta[t]
    alpha = np.log(40.0) - hedge_ratio * np.log(50.0)
    la = alpha + hedge_ratio * lb + s
    planted = {"hedge_ratio": hedge_ratio if effect else None, "ar1": phi if effect else 1.0,
               "half_life_days": half_life if effect else None,
               "break_at": int(break_at) if (effect and break_at is not None) else None,
               "after_break": "the spread is a random walk (the pair no longer reverts)"}
    params = {"days": days, "hedge_ratio": hedge_ratio, "half_life": half_life, "spread_sd": spread_sd,
              "break_at": break_at, "effect": effect}
    return _out("pairs", seed, params, planted, _days(days), {"spread": s, "alpha": alpha, "ar1_by_day": coef},
                symbols=["SIM-PAIR-A", "SIM-PAIR-B"], close=np.round(np.exp(np.vstack([la, lb])), 2))


def cross_section(seed: int, names: int = 200, days: int = 1260, slope: float = 0.0005, delist_share: float = 0.15,
                  delist_return: float = -0.5, break_at: int | None = None, effect: bool = True) -> dict:
    """r[i, t+1] = beta_i m[t+1] + slope x signal[i, t] + noise; signal is published at day t's close. A stated share of
    names delists: its last day's return is `delist_return`, and it has no price after that day."""
    until = _check(days, break_at)
    if names < 10 or names > 5000:
        raise ValueError("names must be 10 to 5000")
    if not 0 <= delist_share < 1 or not -1 < delist_return < 0:
        raise ValueError("delist_share must be in [0, 1) and delist_return in (-1, 0)")
    rng = np.random.default_rng([int(seed), FAMILY_ID["cross_section"]])
    beta = rng.uniform(0.5, 1.5, names)
    p0 = np.round(rng.uniform(20.0, 100.0, names), 2)
    m = rng.normal(0.0003, 0.01, days)
    noise = rng.normal(0.0, 0.02, (names, days))
    shock = rng.normal(0.0, 1.0, (names, days))
    sig = np.empty((names, days))
    sig[:, 0] = shock[:, 0]
    for t in range(1, days):
        sig[:, t] = 0.9 * sig[:, t - 1] + np.sqrt(1 - 0.81) * shock[:, t]
    n_del = int(round(delist_share * names))
    who = np.sort(rng.choice(names, n_del, replace=False))
    last = rng.integers(days // 4, days - 1, n_del)
    on = _on(days, until, effect)
    planted_mean = np.zeros((names, days))
    planted_mean[:, 1:] = slope * on[None, 1:] * sig[:, :-1]
    r = beta[:, None] * m[None, :] + noise + planted_mean
    alive = np.ones((names, days), bool)
    for i, d in zip(who, last):
        r[i, d] = delist_return
        alive[i, d + 1:] = False
    close = p0[:, None] * np.cumprod(1.0 + r, axis=1)
    close = np.where(alive, np.round(close, 2), np.nan)
    dates = _days(days)
    planted = {"slope": slope if effect else 0.0, "meaning": "expected next-day return per unit of the published signal",
               "break_at": int(break_at) if (effect and break_at is not None) else None,
               "delisted": [{"symbol": f"SIM-XS-{i + 1:04d}", "last_date": str(dates[d]), "delisting_return": delist_return}
                            for i, d in zip(who, last)]}
    params = {"names": names, "days": days, "slope": slope, "delist_share": delist_share,
              "delist_return": delist_return, "break_at": break_at, "effect": effect}
    return _out("cross_section", seed, params, planted, dates,
                {"returns": r, "planted_mean": planted_mean, "alive": alive},
                symbols=[f"SIM-XS-{i + 1:04d}" for i in range(names)], close=close, signal=np.where(alive, sig, np.nan))


def carry(seed: int, assets: int = 20, days: int = 2520, share: float = 1.0, vol: float = 0.004,
          break_at: int | None = None, effect: bool = True) -> dict:
    """Excess return r[i, t+1] = share x carry[i, t] / 252 + noise, carry published at day t's close (an annual rate).
    Off, the spot moves away by exactly the carry: the expected excess return is zero."""
    until = _check(days, break_at)
    if assets < 2 or assets > 200:
        raise ValueError("assets must be 2 to 200")
    rng = np.random.default_rng([int(seed), FAMILY_ID["carry"]])
    centre = rng.uniform(-0.04, 0.06, assets)
    shock = rng.normal(0.0, 0.001, (assets, days))
    noise = rng.normal(0.0, vol, (assets, days))
    rate = np.empty((assets, days))
    rate[:, 0] = centre
    for t in range(1, days):
        rate[:, t] = centre + 0.995 * (rate[:, t - 1] - centre) + shock[:, t]
    on = _on(days, until, effect)
    mean = np.zeros((assets, days))
    mean[:, 1:] = share * on[None, 1:] * rate[:, :-1] / 252.0
    r = mean + noise
    planted = {"share": share if effect else 0.0,
               "meaning": "expected next-day excess return = share x carry / 252 (carry an annual rate)",
               "break_at": int(break_at) if (effect and break_at is not None) else None}
    params = {"assets": assets, "days": days, "share": share, "vol": vol, "break_at": break_at, "effect": effect}
    return _out("carry", seed, params, planted, _days(days), {"planted_mean": mean, "returns": r},
                symbols=[f"SIM-CARRY-{i + 1:02d}" for i in range(assets)],
                close=np.round(100.0 * np.cumprod(1.0 + r, axis=1), 4), carry=rate)


def events(seed: int, days: int = 2520, count: int = 120, drift: float = 0.02, window: int = 5, vol: float = 0.012,
           break_at: int | None = None, effect: bool = True) -> dict:
    """One name; `count` dated events, each with a surprise sign published at the event day's close. Over the next
    `window` days the price drifts by surprise x drift in total (drift / window a day). Windows never overlap."""
    until = _check(days, break_at)
    if count < 1 or count * (window + 1) > days - window - 1 or window < 1:
        raise ValueError("too many events for the days (each needs its window plus one day)")
    rng = np.random.default_rng([int(seed), FAMILY_ID["events"]])
    noise = rng.normal(0.0003, vol, days)
    slots = (days - window - 1) // (window + 1)
    at = np.sort(rng.choice(slots, count, replace=False)) * (window + 1)
    sign = rng.choice(np.array([-1.0, 1.0]), count)
    mean = np.zeros(days)
    on = _on(days, until, effect)
    for e, s in zip(at, sign):
        if on[e]:
            mean[e + 1:e + 1 + window] = s * drift / window
    r = noise + mean
    dates = _days(days)
    planted = {"signed_drift": drift if effect else 0.0, "window_days": window,
               "meaning": "after an event, the next `window_days` returns add surprise x signed_drift in total",
               "break_at": int(break_at) if (effect and break_at is not None) else None}
    params = {"days": days, "count": count, "drift": drift, "window": window, "vol": vol, "break_at": break_at,
              "effect": effect}
    ev = {"index": at, "session_date": dates[at], "surprise": sign}
    return _out("events", seed, params, planted, dates, {"planted_mean": mean, "returns": r},
                symbols=["SIM-EVT"], close=np.round(50.0 * np.cumprod(1.0 + r), 2)[None, :], events=ev)


GENERATORS = {"pairs": pairs, "cross-section": cross_section, "carry": carry, "events": events}


# ---------- the cost-spike drill ----------

def cost_spike(dates: np.ndarray, half_spread: float, start: str, end: str, factor: float) -> dict:
    """A half-spread column (price units, per side): `half_spread` every day, `factor` x that from `start` up to, not
    including, `end`. The stated quantity: a side filled inside the window pays (factor - 1) x half_spread more."""
    if half_spread <= 0 or factor <= 0:
        raise ValueError("half_spread and factor must be positive")
    d = np.asarray(dates).astype("datetime64[D]")
    inside = (d >= np.datetime64(start)) & (d < np.datetime64(end))
    return {"label": LABEL, "spread": np.where(inside, half_spread * factor, half_spread), "inside": inside,
            "planted": {"window": [start, end], "factor": factor, "half_spread": half_spread,
                        "extra_per_side": (factor - 1.0) * half_spread}}


def attach_spread(trades: dict, dates: np.ndarray, spread: np.ndarray) -> dict:
    """The trade list with `spread_entry` / `spread_exit` read from the column on each side's session date."""
    d = np.asarray(dates).astype("datetime64[D]")
    out = dict(trades)
    for side, ts in (("spread_entry", "entry_ts"), ("spread_exit", "exit_ts")):
        day = (np.asarray(trades[ts]) // (86_400 * 10 ** 9)).astype("datetime64[D]")
        i = np.searchsorted(d, day)
        if (i >= len(d)).any() or (d[np.clip(i, 0, len(d) - 1)] != day).any():
            raise ValueError("a trade side falls on a day with no bar")
        out[side] = spread[i]
    return out


def stated_cost_change(trades: dict, dates: np.ndarray, spike: dict, mult: float) -> float:
    """How much the spike moves the trade list's net result: minus extra_per_side x qty x multiplier per side inside."""
    d = np.asarray(dates).astype("datetime64[D]")
    inside = spike["inside"]
    total = 0.0
    for ts in ("entry_ts", "exit_ts"):
        day = (np.asarray(trades[ts]) // (86_400 * 10 ** 9)).astype("datetime64[D]")
        hit = inside[np.searchsorted(d, day)]
        total += float(np.sum(np.asarray(trades["qty"], float)[hit])) * spike["planted"]["extra_per_side"] * mult
    return -total


# ---------- writing a market for `qwk sim-market` ----------

def _close_ny(day) -> str:
    """The 16:00 New York close of a session date, as an ISO time with its UTC offset (DST-aware)."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    d = dt.date.fromisoformat(str(day))
    return dt.datetime(d.year, d.month, d.day, 16, 0, tzinfo=ZoneInfo("America/New_York")).isoformat()


def write(m: dict, out: Path) -> list[Path]:
    """`panel.parquet` (session_date, symbol, close and the family's published columns), `events.parquet` for events,
    and `SIM.json` (label, family, seed, params). The planted truth is not written."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    out.mkdir(parents=True, exist_ok=True)
    n, days = m["close"].shape
    cols = {"session_date": pa.array(np.tile(m["session_date"].astype("datetime64[D]"), n)),
            "symbol": pa.array(np.repeat(np.array(m["symbols"]), days)),
            "close": pa.array(m["close"].reshape(-1))}
    for extra in ("signal", "carry"):
        if extra in m:
            cols[extra] = pa.array(m[extra].reshape(-1))
    files = [out / "panel.parquet"]
    pq.write_table(pa.table(cols), files[0])
    if "events" in m:
        ev = m["events"]
        files.append(out / "events.parquet")
        pq.write_table(pa.table({"session_date": pa.array(ev["session_date"].astype("datetime64[D]")),
                                 "available_at": pa.array([_close_ny(d) for d in ev["session_date"]]),
                                 "surprise": pa.array(ev["surprise"])}), files[1])
    files.append(out / "SIM.json")
    files[-1].write_text(json.dumps({"label": LABEL, "family": m["family"], "seed": m["seed"], "params": m["params"],
                                     "symbols": len(m["symbols"])}, indent=1) + "\n", encoding="utf-8")
    return files


def build(kind: str, seed: int, out: Path, effect: bool = True, break_at: int | None = None) -> str:
    """`qwk sim-market <family>`: the market's files in `out` (see `write`)."""
    from .util import Refused
    if kind not in GENERATORS:
        raise Refused(f"Unknown synthetic market {kind!r}: one of SIM:IDX1, {', '.join(KINDS)}. Nothing was counted.")
    try:
        m = GENERATORS[kind](seed, break_at=break_at, effect=effect)
    except ValueError as e:
        raise Refused(f"The synthetic market couldn't be built ({e}). Nothing was counted.")
    write(m, Path(out))
    state = "planted effect on" if effect else "planted effect off (a null market of the same shape)"
    if effect and break_at is not None:
        state += f", switched off from {m['session_date'][int(break_at)]}"
    return (f"{kind}: {len(m['symbols'])} series, {m['close'].shape[1]} days written to {out} ({LABEL}); seed "
            f"{int(seed)}, {state}.")
