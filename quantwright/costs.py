# SPDX-License-Identifier: MIT
"""The typed cost and fill model, `.quant/costs.toml`. Local only: never leaves the machine.

    commission = { value = 2.5, unit = "per_contract" }          # per side: per_contract | per_share | bp_notional
    slippage   = { value = 1, unit = "ticks", tick_size = 0.25 }  # per side: ticks | bp_notional
    spread     = { value = 0.5, unit = "ticks", tick_size = 0.25 } # half-spread per side, or { column = "spread" }
    fill       = "next_bar_open"                                  # next_bar_open | bar_close
    costs_included = false                                        # true: your engine already applied costs
    borrow     = { rate_bp_per_year = 50 }                         # shorts: the stock-borrow fee you pay
    financing  = { rate_bp_per_year = 500, side = "long" }         # margin interest: long | short | both

Borrow and financing are carry costs: notional x rate x days held / 365, where days held are
calendar days from entry to exit (fractional) and notional is the entry price x quantity x multiplier.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .util import Refused, lab_dir

COMM_UNITS = {"per_contract", "per_share", "bp_notional"}
SLIP_UNITS = {"ticks", "bp_notional"}
FILLS = {"next_bar_open", "bar_close"}


def _bad(field: str, why: str):
    return Refused(f"Not checked: costs.toml {field}: {why}.")


@dataclass
class Costs:
    commission: dict | None
    slippage: dict | None
    spread: dict | None
    fill: str | None
    costs_included: bool
    borrow: dict | None = None
    financing: dict | None = None

    def carry(self, price, qty, mult, side: float, days_held: float, scale: float = 1.0) -> float:
        """Borrow (shorts) plus financing, in currency, for one trade held `days_held` calendar days."""
        notional = abs(price) * qty * mult
        c = 0.0
        if self.borrow and side < 0:
            c += notional * self.borrow["rate_bp_per_year"] / 1e4 * days_held / 365
        if self.financing:
            fs = self.financing.get("side", "long")
            if fs == "both" or (fs == "long" and side > 0) or (fs == "short" and side < 0):
                c += notional * self.financing["rate_bp_per_year"] / 1e4 * days_held / 365
        return c * scale

    def per_side(self, price, qty, mult, scale: float = 1.0, spread_value=None):
        """Cost of one side of one trade, in currency."""
        c = 0.0
        notional = abs(price) * qty * mult
        if self.commission:
            v, u = self.commission["value"], self.commission["unit"]
            c += v * qty if u in ("per_contract", "per_share") else v / 1e4 * notional
        for part in (self.slippage, self.spread):
            if not part:
                continue
            if "column" in part:
                if spread_value is not None:
                    c += spread_value * qty * mult
                continue
            v, u = part["value"], part["unit"]
            c += v * part["tick_size"] * qty * mult if u == "ticks" else v / 1e4 * notional
        return c * scale

    def text(self) -> str:
        if self.costs_included:
            return "Fills and costs are your own; not checked."

        def part(p, kind):
            if not p:
                return "none"
            if "column" in p:
                return f"from your bars' {p['column']} column"
            unit = {"per_contract": "per contract", "per_share": "per share", "bp_notional": "bp of notional",
                    "ticks": "ticks"}[p["unit"]]
            return f"{p['value']:g} {unit}"

        fill = {"next_bar_open": "the next bar's open", "bar_close": "the bar's close", None: "your trade list's prices"}[self.fill]
        carry = ""
        if self.borrow:
            carry += f", borrow {self.borrow['rate_bp_per_year']:g} bp a year on shorts"
        if self.financing:
            carry += (f", financing {self.financing['rate_bp_per_year']:g} bp a year on "
                      f"{ {'long': 'longs', 'short': 'shorts', 'both': 'every position'}[self.financing.get('side', 'long')]}")
        return (f"Checked at your stated costs: commission {part(self.commission, 'c')} per side, slippage "
                f"{part(self.slippage, 's')}, spread {part(self.spread, 'p')}, fills at {fill}{carry}")

    def flags(self) -> list[str]:
        if self.costs_included:
            return []
        f = []
        if not self.commission or self.commission["value"] == 0:
            f.append("zero_commission")
        if not self.slippage or self.slippage.get("value", 0) == 0:
            f.append("zero_slippage")
        return f


def _num(d: dict, field: str, name: str):
    v = d.get(name)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise _bad(f"{field}.{name}", "must be a number")
    if v < 0:
        raise _bad(f"{field}.{name}", "can't be negative")
    return float(v)


def parse(doc: dict) -> Costs:
    known = {"commission", "slippage", "spread", "fill", "costs_included", "borrow", "financing"}
    for k in doc:
        if k not in known:
            raise _bad(k, "unknown field")
    inc = doc.get("costs_included", False)
    if not isinstance(inc, bool):
        raise _bad("costs_included", "must be true or false")
    com = doc.get("commission")
    if com is not None:
        if com.get("unit") not in COMM_UNITS:
            raise _bad("commission.unit", f"unknown unit {com.get('unit')!r}")
        com = {"value": _num(com, "commission", "value"), "unit": com["unit"]}
    parts = {}
    for field in ("slippage", "spread"):
        p = doc.get(field)
        if p is None:
            parts[field] = None
            continue
        if field == "spread" and "column" in p:
            parts[field] = {"column": str(p["column"])}
            continue
        if p.get("unit") not in SLIP_UNITS:
            raise _bad(f"{field}.unit", f"unknown unit {p.get('unit')!r}")
        q = {"value": _num(p, field, "value"), "unit": p["unit"]}
        if p["unit"] == "ticks":
            if "tick_size" not in p:
                raise _bad(f"{field}.tick_size", "a ticks value needs tick_size")
            q["tick_size"] = _num(p, field, "tick_size")
        if "multiplier" in p:  # checked against qwk's contract-spec table by the card
            q["multiplier"] = _num(p, field, "multiplier")
        parts[field] = q
    fill = doc.get("fill")
    if fill is not None and fill not in FILLS:
        raise _bad("fill", f"must be next_bar_open or bar_close, not {fill!r}")
    carry = {}
    for field in ("borrow", "financing"):
        c = doc.get(field)
        if c is None:
            carry[field] = None
            continue
        if not isinstance(c, dict) or set(c) - {"rate_bp_per_year", "side"}:
            raise _bad(field, "takes rate_bp_per_year (and side, for financing)")
        q = {"rate_bp_per_year": _num(c, field, "rate_bp_per_year")}
        if field == "financing":
            q["side"] = c.get("side", "long")
            if q["side"] not in ("long", "short", "both"):
                raise _bad("financing.side", "must be long, short or both")
        elif "side" in c:
            raise _bad("borrow.side", "borrow is paid on shorts only")
        carry[field] = q
    return Costs(com, parts["slippage"], parts["spread"], fill, inc, carry["borrow"], carry["financing"])


MISSING = "Not checked: no costs file at {path}. Nothing was made."


def load_from(explicit, lab=None) -> Costs | None:
    """`--costs` when given (refused when no file is there), else the lab's `.quant/costs.toml` when it exists,
    else None (no costs file). One reader for qwk card, kelly, risk-grid and import tv-csv."""
    if explicit and not Path(explicit).exists():
        raise Refused(MISSING.format(path=explicit))
    return load(Path(explicit) if explicit else lab_dir(lab) / "costs.toml")


def load(path: Path | None) -> Costs | None:
    if path is None or not Path(path).exists():
        return None
    try:
        doc = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise _bad("file", str(e))
    return parse(doc)
