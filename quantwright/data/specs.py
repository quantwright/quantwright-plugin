# SPDX-License-Identifier: MIT
"""qwk's contract-spec table: facts only (tick size, multiplier, venue calendar, a plausible price band).

The multiplier always comes from here, never from a sidecar. A user override needs the user's
typed value on the command line and is shown on the card. Re-check each row against the exchange's own
contract page before a release; the price band only catches unit mistakes (cents, 1e-9, x10,000).
"""
from __future__ import annotations

# root: (tick_size, multiplier, venue, (low, high) plausible quote band, description)
FUTURES = {
    "ES": (0.25, 50.0, "CME_GLOBEX", (300, 30000), "E-mini S&P 500"),
    "MES": (0.25, 5.0, "CME_GLOBEX", (300, 30000), "Micro E-mini S&P 500"),
    "NQ": (0.25, 20.0, "CME_GLOBEX", (500, 80000), "E-mini Nasdaq-100"),
    "MNQ": (0.25, 2.0, "CME_GLOBEX", (500, 80000), "Micro E-mini Nasdaq-100"),
    "YM": (1.0, 5.0, "CME_GLOBEX", (3000, 150000), "E-mini Dow"),
    "MYM": (1.0, 0.5, "CME_GLOBEX", (3000, 150000), "Micro E-mini Dow"),
    "RTY": (0.1, 50.0, "CME_GLOBEX", (200, 8000), "E-mini Russell 2000"),
    "M2K": (0.1, 5.0, "CME_GLOBEX", (200, 8000), "Micro E-mini Russell 2000"),
    "CL": (0.01, 1000.0, "CME_GLOBEX", (-60, 400), "Crude oil"),
    "MCL": (0.01, 100.0, "CME_GLOBEX", (-60, 400), "Micro crude oil"),
    "NG": (0.001, 10000.0, "CME_GLOBEX", (0.5, 40), "Natural gas"),
    "GC": (0.1, 100.0, "CME_GLOBEX", (100, 20000), "Gold"),
    "MGC": (0.1, 10.0, "CME_GLOBEX", (100, 20000), "Micro gold"),
    "SI": (0.005, 5000.0, "CME_GLOBEX", (2, 300), "Silver"),
    "HG": (0.0005, 25000.0, "CME_GLOBEX", (0.3, 30), "Copper"),
    "6E": (0.00005, 125000.0, "CME_GLOBEX", (0.5, 2.5), "Euro FX"),
    "6B": (0.0001, 62500.0, "CME_GLOBEX", (0.8, 3.0), "British pound"),
    "ZN": (0.015625, 1000.0, "CME_GLOBEX", (60, 200), "10-year T-note"),
    "ZB": (0.03125, 1000.0, "CME_GLOBEX", (60, 300), "30-year T-bond"),
    "ZF": (0.0078125, 1000.0, "CME_GLOBEX", (60, 160), "5-year T-note"),
    # The synthetic index future; point value 5 is the Sim's own money per point, never dollars.
    "SIM:IDX1": (0.25, 5.0, "SIM", (100, 1_000_000), "SIM:IDX1 synthetic index future (synthetic, not market data)"),
}

SIM_PREFIX = "SIM-"


def root_of(symbol: str) -> str:
    """'ESZ4' / 'ES.c.0' / 'ES' -> 'ES'; 'MESH5' -> 'MES'. Longest matching root wins."""
    s = symbol.upper().split(".")[0]
    for r in sorted(FUTURES, key=len, reverse=True):
        if s == r or (s.startswith(r) and len(s) - len(r) in (2, 3) and s[len(r)] in "FGHJKMNQUVXZ"
                      and s[len(r) + 1:].isdigit()):
            return r
    return s


def future(symbol: str):
    return FUTURES.get(root_of(symbol))


def multiplier(symbol: str) -> float:
    f = future(symbol)
    return f[1] if f else 1.0


def tick_size(symbol: str) -> float | None:
    f = future(symbol)
    return f[0] if f else None
