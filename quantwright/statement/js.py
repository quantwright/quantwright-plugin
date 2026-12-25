# SPDX-License-Identifier: MIT
"""JavaScript semantics, where /check's TypeScript and this port must agree to the bit.

/check runs in the browser; `qwk statement` must give the same answer on the same file. These helpers copy the few
places where JavaScript and Python differ: what `trim()` removes, what `Number()` accepts, `Math.round`, `toFixed`,
division by zero, and the mulberry32 PRNG.
"""
from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

# ECMAScript WhiteSpace and LineTerminator: what String.prototype.trim() and \s remove (Python's set differs).
WS = "\t\n\v\f\r                  　﻿"
WS_CLASS = "[" + re.escape(WS) + "]"
NAN = float("nan")
_NUM = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", re.ASCII)


def trim(s: str) -> str:
    return s.strip(WS)


def number(s) -> float:
    """`Number(s)` for a string: blank is 0, anything else not a decimal literal is NaN."""
    if s is None:
        return NAN
    t = trim(str(s))
    if t == "":
        return 0.0
    if _NUM.fullmatch(t):
        return float(t)
    if re.fullmatch(r"0[xX][0-9a-fA-F]+", t):
        return float(int(t, 16))
    if t in ("Infinity", "+Infinity"):
        return math.inf
    if t == "-Infinity":
        return -math.inf
    return NAN


def finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def div(a: float, b: float) -> float:
    """a / b as JavaScript gives it (no ZeroDivisionError)."""
    if b == 0:
        if a == 0 or math.isnan(a):
            return NAN
        return math.copysign(math.inf, a) * math.copysign(1.0, b)
    return a / b


def js_round(x: float) -> float:
    """Math.round: halves go up (towards +infinity)."""
    return float(math.floor(x + 0.5))


def to_fixed(x: float, digits: int) -> str:
    """Number.prototype.toFixed: the exact binary value rounded half up."""
    q = Decimal(1).scaleb(-digits)
    d = Decimal(abs(x)).quantize(q, rounding=ROUND_HALF_UP)
    s = f"{d:.{digits}f}"
    return ("-" + s) if x < 0 and d != 0 else s


def mulberry32(seed: int):
    """lib/statementCheck.ts's PRNG, bit for bit."""
    state = [seed & 0xFFFFFFFF]

    def imul(x: int, y: int) -> int:
        return (x * y) & 0xFFFFFFFF

    def rand() -> float:
        a = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        state[0] = a
        t = imul(a ^ (a >> 15), 1 | a)
        t = ((t + imul(t ^ (t >> 7), 61 | t)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return rand


def clean(obj):
    """What JSON.stringify writes: a non-finite number is null."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return obj
