# SPDX-License-Identifier: MIT
"""The weekly control chart's false-alarm and detection-delay simulation.

The chart itself stays HIDDEN on cards; this only makes its limits exist, measured on `qwk sim` markets
(edge 0 = a no-edge market). Same seeds, same output. No court maths here.

Method: a market gives weekly log returns (5-bar weeks). The chart freezes its centre and spread from the first B
weeks (mean, sample sd) and then watches every later week: an alarm is |x - centre| > L * sd. ARL0 is the average
number of watched weeks to a false alarm, pooled over the family's charts: watched weeks / alarms (the limits stay
frozen, so each chart's alarm rate is constant and runs restart after an alarm).
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from statistics import NormalDist

import numpy as np

from . import sim

SCHEMA = "qw-spcsim-1"
SEED0 = 51800
MARKETS = 4000
BARS = 1830                       # about 366 weeks per market
BASELINES = (26, 52, 104)         # weeks the limits are frozen from
TARGETS = (52, 104, 260, 370, 520)     # ARL0 in weeks: one false alarm a year ... ten years
SHIFTS = (0.5, 1.0, 1.5, 2.0, 3.0)  # planted mean shift, in true weekly standard deviations
HORIZON = 104                     # delay is capped here (weeks)
DELAY_B = 52
SIGMA_W = 0.01 * math.sqrt(5)     # the sim's true weekly sd (daily innovations are 0.01, edge 0)
SHIP_TARGET = 370                 # ARL0 of at least 370 weeks, limits frozen from 52 weeks
SHIP_B = 52
SHIP_STEP = 0.05                  # the shipped limit is rounded UP to this, so the target holds with margin
COPY = "If nothing changed, a false alarm about once in 7 years of weekly checks."
OLD_L = 3.0                       # the old in-sample 3-sigma rule


def weekly_returns(seed: int, bars: int = BARS, edge: float = 0.0) -> np.ndarray:
    """Weekly log returns of Sim seed's market, whole 5-bar weeks only."""
    a = sim.market(seed, bars, edge)
    wk = a["session_date"].astype("datetime64[W]").astype(np.int64)
    logc = np.log(a["close"])
    last = np.flatnonzero(np.diff(wk, append=wk[-1] + 1))      # index of each week's last bar
    first = np.flatnonzero(np.diff(wk, prepend=wk[0] - 1))
    full = (last - first + 1) == 5
    ends = logc[last]
    r = np.diff(ends)                                          # return of weeks 1..W-1
    return r[full[1:]]


def family(markets: int = MARKETS, seed0: int = SEED0, bars: int = BARS, edge: float = 0.0) -> np.ndarray:
    rows = [weekly_returns(seed0 + i, bars, edge) for i in range(markets)]
    n = min(len(r) for r in rows)
    return np.array([r[:n] for r in rows])


def standardise(w: np.ndarray, baseline: int, known: bool = False, shift: float = 0.0) -> np.ndarray:
    """z of every watched week against limits frozen from the first `baseline` weeks.
    known=True uses the true centre 0 and true sd instead (the textbook chart). `shift` is in true weekly sds."""
    x = w[:, baseline:] + shift * SIGMA_W
    if known:
        return x / SIGMA_W
    base = w[:, :baseline]
    return (x - base.mean(axis=1, keepdims=True)) / base.std(axis=1, ddof=1, keepdims=True)


def arl0(z: np.ndarray, L: float) -> float:
    alarms = int((np.abs(z) > L).sum())
    return float("inf") if not alarms else z.size / alarms


def arl0_se(z: np.ndarray, L: float) -> float:
    """Standard error of the pooled ARL0 (alarm count treated as Poisson)."""
    alarms = int((np.abs(z) > L).sum())
    return float("inf") if not alarms else arl0(z, L) / math.sqrt(alarms)


def limit_for(z: np.ndarray, target: float) -> float:
    """L with pooled false-alarm rate 1/target: the 1 - 1/target quantile of |z|."""
    return float(np.quantile(np.abs(z), 1 - 1 / target))


def theory_limit(target: float) -> float:
    return NormalDist().inv_cdf(1 - 0.5 / target)


def theory_arl0(L: float) -> float:
    return 1 / (2 * (1 - NormalDist().cdf(L)))


def delay(z: np.ndarray, L: float, horizon: int = HORIZON) -> dict:
    hit = np.abs(z[:, :horizon]) > L
    first = np.where(hit.any(axis=1), hit.argmax(axis=1) + 1, horizon)   # weeks to the first alarm, capped
    return {"mean": float(first.mean()), "median": float(np.median(first)), "detected": float(hit.any(axis=1).mean())}


def shipped_limit(z: np.ndarray, target: float = SHIP_TARGET) -> float:
    return round(math.ceil(limit_for(z, target) / SHIP_STEP - 1e-9) * SHIP_STEP, 2)


def kit_sha() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()
    except Exception:
        return "unknown"


def build(sha: str | None = None, markets: int = MARKETS) -> dict:
    w = family(markets)
    n_weeks = int(w.shape[1])
    out = {"schema": SCHEMA, "kit_sha": sha or kit_sha(), "statistic": "weekly_chart_arl0_and_delay",
           "generator": {"market": "qwk sim edge 0", "seeds": [SEED0, SEED0 + markets - 1], "markets": markets,
                         "bars": BARS, "weeks_per_market": n_weeks, "week": "5 bars, log return",
                         "chart": "two-sided, centre and sd frozen from the first B weeks",
                         "hidden_on_cards": True},
           "arl0": {}, "limits": {}, "delay": {}}
    zs = standardise(w, SHIP_B)
    out["shipped"] = {"L": shipped_limit(zs), "baseline_weeks": SHIP_B, "target_arl0_weeks": SHIP_TARGET,
                      "arl0_on_these_markets": round(arl0(zs, shipped_limit(zs)), 1), "copy": COPY}
    for B in BASELINES:
        z = standardise(w, B)
        watched = int(z.shape[1])
        out["arl0"][str(B)] = {"watched_weeks_per_market": watched,
                               "frozen_3sigma": {"arl0": round(arl0(z, OLD_L), 3), "se": round(arl0_se(z, OLD_L), 3)},
                               "known_3sigma": {"arl0": round(arl0(standardise(w, B, known=True), OLD_L), 3),
                                                "theory": round(theory_arl0(OLD_L), 3)}}
        out["limits"][str(B)] = {str(t): {"L": round(limit_for(z, t), 4), "L_if_limits_were_known": round(theory_limit(t), 4)}
                                 for t in TARGETS}
    for t in TARGETS:
        L = out["limits"][str(DELAY_B)][str(t)]["L"]
        out["delay"][str(t)] = {"L": L, "weeks_capped_at": HORIZON, "baseline_weeks": DELAY_B,
                                "by_shift": {str(s): {k: round(v, 4) for k, v in
                                                      delay(standardise(w, DELAY_B, shift=s), L).items()}
                                             for s in SHIFTS}}
    return out


def write(path: Path, sha: str | None = None, markets: int = MARKETS) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build(sha, markets), indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    import sys
    print(write(Path(sys.argv[1] if len(sys.argv) > 1 else "vectors/spc/arl0-limits.json")))
