# SPDX-License-Identifier: MIT
"""The roll-table builder: qwk builds adjusted series itself.

Input: unadjusted continuous bars plus the roll table (when, from and to contract, gap = to - from).
Output: two aligned series, the adjusted one for signals and the real contract prices for fills and P&L,
plus each bar's contract. The roll schedule goes into the derived dataset's root, so a changed rule or
adjustment is a new version (and a visible try).
"""
from __future__ import annotations

import numpy as np

from ..util import Refused

PRICE = ("open", "high", "low", "close")


def roll_index(key: np.ndarray, rt: dict) -> np.ndarray:
    idx = np.searchsorted(key, rt["at_ns"])
    if (idx <= 0).any() or (idx >= len(key)).any():
        bad = int(np.where((idx <= 0) | (idx >= len(key)))[0][0])
        raise Refused(f"Can't find the outright at the roll number {bad + 1}. Nothing was built; add that "
                      "contract's file or choose --adjust none.")
    return idx


def adjust(a: dict, rt: dict, method: str) -> dict:
    """Back- or ratio-adjusted copy of `a` (unadjusted continuous bars). `method`: back, ratio or none."""
    if method not in ("back", "ratio", "none"):
        raise Refused("--adjust must be back, ratio or none.")
    key = a["ts"] if "ts" in a else a["session_date"].astype("datetime64[D]").astype(np.int64) * 86400 * 10**9
    out = {k: np.array(v, copy=True) for k, v in a.items()}
    n = len(key)
    contract_no = np.zeros(n, dtype=np.int64)
    if method == "none" or len(rt["at_ns"]) == 0:
        out["contract_no"] = contract_no
        return out
    idx = roll_index(key, rt)
    for k, i in enumerate(idx):
        contract_no[i:] = k + 1
    if method == "back":
        add = np.zeros(n)
        for i, g in zip(idx, rt["gap"]):
            add[:i] += g
        for c in PRICE:
            out[c] = a[c] + add
    else:
        mul = np.ones(n)
        for i, g in zip(idx, rt["gap"]):
            prev = a["close"][i - 1]
            if prev == 0 or (prev + g) / prev <= 0:
                raise Refused("A ratio adjustment needs positive prices on both sides of every roll. "
                              "Choose --adjust back.")
            mul[:i] *= (prev + g) / prev
        for c in PRICE:
            out[c] = a[c] * mul
    out["contract_no"] = contract_no
    return out


def schedule(rt: dict, method: str, rule: str) -> dict:
    return {"adjust": method, "rule": rule, "at_ns": [int(x) for x in rt["at_ns"]],
            "gap": [float(x) for x in rt["gap"]],
            "from": rt.get("from_contract"), "to": rt.get("to_contract")}
