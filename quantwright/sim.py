# SPDX-License-Identifier: MIT
"""`qwk sim`: seeded synthetic markets, always labelled "synthetic, not market data".

Same seed, same bars. `--edge 0` is a no-edge market; a positive edge plants one-day momentum. The last
30% of bars is a self-sealed hold-out, written only when you ask (`--holdout`), and each look is logged.
`--leak --check` is the planted-leak fixture: a rule that peeks one bar
ahead, and the truncation check that must catch it.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from . import records
from .util import Refused, iso, utcnow

LABEL = "synthetic, not market data"
HOLDOUT_SHARE = 0.3
START = np.datetime64("2015-01-02")


def market(seed: int, bars: int = 2000, edge: float = 0.0) -> dict:
    if bars < 50 or bars > 200_000:
        raise Refused("The synthetic market couldn't be built (bars must be 50 to 200000). Nothing was counted.")
    if not -0.5 < edge < 0.5:
        raise Refused("The synthetic market couldn't be built (edge must be between -0.5 and 0.5). Nothing was counted.")
    rng = np.random.default_rng(seed)
    eps = rng.standard_normal(bars) * 0.01
    r = np.empty(bars)
    r[0] = eps[0]
    for i in range(1, bars):
        r[i] = edge * r[i - 1] + eps[i]
    close = np.round(100 * np.exp(np.cumsum(r)), 2)
    prev = np.concatenate([[100.0], close[:-1]])
    opn = np.round(prev * (1 + rng.standard_normal(bars) * 0.001), 2)
    high = np.round(np.maximum(opn, close) * (1 + np.abs(rng.standard_normal(bars)) * 0.002), 2)
    low = np.round(np.minimum(opn, close) * (1 - np.abs(rng.standard_normal(bars)) * 0.002), 2)
    vol = rng.integers(1000, 5000, bars).astype(float)
    days = np.busday_offset(START, np.arange(bars), roll="forward")
    return {"session_date": days, "open": opn, "high": high, "low": low, "close": close, "volume": vol}


def _write(a: dict, path: Path) -> None:
    pq.write_table(pa.table({"session_date": pa.array(a["session_date"].astype("datetime64[D]")),
                             **{k: pa.array(a[k]) for k in ("open", "high", "low", "close", "volume")}}), path)


def build(seed: int, out: Path, bars: int = 2000, edge: float = 0.0) -> str:
    a = market(seed, bars, edge)
    cut = int(round(bars * (1 - HOLDOUT_SHARE)))
    vis = {k: v[:cut] for k, v in a.items()}
    out.mkdir(parents=True, exist_ok=True)
    _write(vis, out / "bars.parquet")
    sym = f"SIM-{seed}"
    (out / "dataset.toml").write_text(
        f'# {LABEL}\ncontract = "qw-data-1"\nkind = "bars"\nsymbol = "{sym}"\nsource = "Sim seed {seed} edge {edge:g}"\n'
        f'venue = "SIM"\nbar = "1d"\noriginal_tz = "UTC"\nstamp = "open"\nprice_units = "dollars"\n'
        f'adjustment = "none"\nretrieved_at = "{iso(utcnow())}"\ndata = "bars.parquet"\n', encoding="utf-8")
    (out / "SIM.json").write_text(json.dumps({"seed": seed, "bars": bars, "edge": edge, "visible": cut,
                                              "holdout": bars - cut, "label": LABEL}), encoding="utf-8")
    return (f"{sym}: {cut} bars written to {out} ({LABEL}). The last {bars - cut} bars are a self-sealed hold-out; "
            f"ask for them once with --holdout.")


def holdout(seed: int, out: Path, bars: int = 2000, edge: float = 0.0, study: str = "default", lab=None) -> str:
    from . import forwardcheck  # a second request for the same hidden bars is refused
    forwardcheck.request_hidden_years(f"SIM-{seed}", study, lab, log=False)  # this function logs its own look below
    looks = sum(1 for e in records.read(lab) if e.get("kind") == "holdout_look" and e.get("params", {}).get("seed") == seed)
    a = market(seed, bars, edge)
    cut = int(round(bars * (1 - HOLDOUT_SHARE)))
    out.mkdir(parents=True, exist_ok=True)
    _write({k: v[cut:] for k, v in a.items()}, out / "holdout.parquet")
    records.record(f"hold-out look {looks + 1} on SIM-{seed}", study, params={"seed": seed}, lab=lab,
                   kind="holdout_look", mode=4)
    if looks:
        return (f"Hold-out written to {out / 'holdout.parquet'} ({LABEL}). This is look {looks + 1} at the same hidden "
                "bars: it no longer counts as a hold-out.")
    return f"Hold-out written to {out / 'holdout.parquet'} ({LABEL}). This is your one look; it is logged."


# ---- the planted-leak fixture ----

def _ma(c: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(c), np.nan)
    cs = np.cumsum(np.concatenate([[0.0], c]))
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def clean_rule(close: np.ndarray) -> np.ndarray:
    """Long when the 10-bar average is above the 30-bar average, using bars up to t only."""
    return (_ma(close, 10) > _ma(close, 30)).astype(int)


def leaky_rule(close: np.ndarray) -> np.ndarray:
    """The same rule with a one-bar look-ahead: it reads close[t+1] at t."""
    nxt = np.concatenate([close[1:], close[-1:]])
    return (_ma(nxt, 10) > _ma(nxt, 30)).astype(int)


def truncation_check(rule, close: np.ndarray, start: int = 40) -> list[int]:
    """Bars where the signal on data up to t differs from the signal at t on all the data: look-ahead."""
    full = rule(close)
    bad = []
    for t in range(start, len(close) - 1):
        if rule(close[: t + 1])[t] != full[t]:
            bad.append(int(t))
    return bad


def leak_check(seed: int = 20261125) -> tuple[bool, str]:
    close = market(seed, 600, 0.0)["close"]
    leaky = truncation_check(leaky_rule, close)
    clean = truncation_check(clean_rule, close)
    ok = bool(leaky) and not clean
    return ok, (f"Planted one-bar leak: {'caught' if leaky else 'NOT caught'} ({len(leaky)} bars differ when the future "
                f"is cut off). Clean rule: {'passes' if not clean else 'flagged'} ({LABEL}).")
