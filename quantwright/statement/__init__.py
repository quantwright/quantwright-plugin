# SPDX-License-Identifier: MIT
"""`qwk statement`: the user's own broker statement, read the way /check reads it.

/check (quantwright.com/check) and this package read the same file to the same Statement and the same numbers: this is
a line-for-line Python port of lib/statementCheck.ts and lib/check/parsers, checked against /check's own output on its
fixtures (vectors/statement/). Local only: the file never leaves the machine, and nothing here calls a model. A
TradingView export is never read here (it is refused as unreadable, as on /check).
"""
from __future__ import annotations

from . import generic, ibkr_flex, mt, ninjatrader, tradovate
from .errors import KitError
from .generic import DATE_ORDER_FLAG
from .rules import detect_shape
from .text import decode_bytes, is_binary_container

__all__ = ["DATE_ORDER_FLAG", "KitError", "detect_format", "read", "parse_broker_statement", "UNREADABLE_TEXT"]

UNREADABLE_TEXT = ("We couldn't read this file as MT4, MT5, Tradovate, NinjaTrader or an IBKR Flex statement. Nothing "
                   "was uploaded. Export your trade history as CSV and try again.")
NO_TRADES = "This file has no closed trades in it. Nothing was uploaded."
_PARSER_FORMAT = {"ninjatrader": "ninjatrader", "tradovate": "tradovate", "ibkr_flex": "ibkr_flex"}


def detect_format(b: bytes):
    """'ninjatrader', 'tradovate', 'ibkr_flex', 'mt4', 'mt5' or None (detectStatementFormat)."""
    if is_binary_container(b):
        return None
    shape = detect_shape(b)
    if shape and shape["id"] == "mt4_statement":
        return "mt4"
    if shape and shape["id"] == "mt5_report":
        return "mt5"
    return _PARSER_FORMAT.get((shape or {}).get("parser") or "")


def parse_broker_statement(b: bytes, utc_offset_minutes=None) -> dict:
    fmt = None if is_binary_container(b) else _PARSER_FORMAT.get((detect_shape(b) or {}).get("parser") or "")
    if not fmt:
        raise KitError(UNREADABLE_TEXT)
    text = decode_bytes(b)
    if fmt == "ibkr_flex":
        parsed = ibkr_flex.parse(text)
    elif fmt == "tradovate":
        parsed = tradovate.parse(text)
    else:
        parsed = ninjatrader.parse(text, utc_offset_minutes)
    if not parsed:
        raise KitError(UNREADABLE_TEXT)
    if not parsed["statement"]["trades"]:
        raise KitError(NO_TRADES)
    return parsed


def _generic(b: bytes, date_order, after_date_error: bool = False):
    parsed = generic.parse(b, date_order, after_date_error)
    if parsed is None:
        return None
    if not parsed["statement"]["trades"]:
        raise KitError(NO_TRADES)
    return parsed


def read(b: bytes, utc_offset_minutes=None, date_order=None) -> dict:
    """As /check's page: a broker format goes to its reader; MetaTrader or anything else to the statement reader.

    A file none of them reads, but whose columns are a generic executions or closed-positions CSV, goes to generic.py.
    `date_order` ('dmy' or 'mdy') is the user's word for a file whose dates are all ambiguous (qwk's DATE_ORDER_FLAG).
    """
    fmt = detect_format(b)
    if fmt and fmt not in ("mt4", "mt5"):
        return {"format": fmt, **parse_broker_statement(b, utc_offset_minutes)}
    try:
        return {"format": fmt, "statement": mt.read_statement(b)}
    except KitError as e:
        g = None if fmt else _generic(b, date_order, "Can't read a date" in e.text)
        if not g:
            raise
        return g
