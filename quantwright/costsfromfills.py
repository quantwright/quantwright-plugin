# SPDX-License-Identifier: MIT
"""`qwk costs from-fills <fills.csv>`: a `costs.toml` from the user's own fills. Mode 3 only, local only.

The fills file is the user's own CSV, one row per fill, with the price the rule intended next to the price they got:

    time,symbol,side,qty,fill_price,intended_price,commission[,session]

Slippage is adverse: a buy filled above, or a sell filled below, the intended price. It is measured in ticks for a
future in qwk's contract-spec table and in bp of the intended price otherwise, and the median is taken per side, per
market (and per session when the file has a `session` column). The commission is the median per contract (or share) per
fill. The numbers that fit `costs.toml` go in as fields; the split, n and the dates covered go in as comments, because
`costs.parse` refuses a field it doesn't know. A broker statement carries no intended price, so it is not read here.
"""
from __future__ import annotations

import csv
import difflib
import statistics
from pathlib import Path

from .data import peek, specs
from .util import Refused

MIN_FILLS = 20  # fills with an intended price; under it a median is a guess, so nothing is written
_NEED = ("time", "symbol", "side", "qty", "fill_price", "intended_price")
_TV = "TradingView"


def _refuse_tv(path: Path, header: list[str], rows: list[dict]) -> None:
    fp = peek.fingerprint(path) or ""
    src = " ".join(str(r.get("source", "")) for r in rows).lower()
    if fp.startswith("tradingview") or "tradingview" in src or "tradingview" in path.name.lower():
        raise Refused(f"This file comes from {_TV}; costs.toml is never made from {_TV} rows. Nothing was written.")
    if fp == "broker_statement":
        raise Refused("A broker statement has no price your rule intended, so slippage can't be measured from it. Give "
                      "a fills file with an intended_price column. Nothing was written.")


def read_fills(path: Path) -> list[dict]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            rd = csv.DictReader(f)
            header = [h.strip().lower() for h in (rd.fieldnames or [])]
            rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rd]
    except (OSError, UnicodeDecodeError) as e:
        raise Refused(f"Couldn't read the fills file ({e.__class__.__name__}). Nothing was written.")
    _refuse_tv(Path(path), header, rows)
    missing = [c for c in _NEED if c not in header]
    if missing:
        raise Refused(f"The fills file needs these columns: {', '.join(_NEED)} (and commission). Missing: "
                      f"{', '.join(missing)}. Nothing was written.")
    return rows


def measure(rows: list[dict]) -> dict:
    fills = []
    for r in rows:
        if not r["intended_price"]:
            continue
        try:
            qty, px, want = float(r["qty"]), float(r["fill_price"]), float(r["intended_price"])
            comm = float(r["commission"]) if r.get("commission") else None
        except ValueError:
            raise Refused("A fills row has a number that isn't one. Nothing was written.")
        side = r["side"].lower()
        if side not in ("buy", "sell") or qty <= 0 or want <= 0:
            raise Refused("A fills row has a side that isn't buy or sell, or a quantity or price that isn't positive. "
                          "Nothing was written.")
        adverse = (px - want) if side == "buy" else (want - px)
        root = specs.root_of(r["symbol"])
        tick = specs.tick_size(root)
        fills.append({"time": r["time"], "side": side, "root": root, "session": r.get("session") or None,
                      "slip": adverse / tick if tick else adverse / want * 1e4, "ticks": bool(tick),
                      "comm": comm / qty if comm is not None else None})
    return {"fills": fills, "skipped": len(rows) - len(fills)}


def build(fills: list[dict]) -> dict:
    n = len(fills)
    if n < MIN_FILLS:
        raise Refused(f"Only {n} fills have an intended price; {MIN_FILLS} are needed for a median worth writing. "
                      "Nothing was written.")
    by_root: dict[str, list] = {}
    for f in fills:
        by_root.setdefault(f["root"], []).append(f)
    main = max(sorted(by_root), key=lambda k: len(by_root[k]))  # the market with most fills sets the fields
    mf = by_root[main]
    unit = "ticks" if mf[0]["ticks"] else "bp_notional"
    med = statistics.median
    comms = [f["comm"] for f in mf if f["comm"] is not None]
    times = sorted(f["time"] for f in fills)
    split = []
    for root in sorted(by_root):
        for side in ("buy", "sell"):
            xs = [f["slip"] for f in by_root[root] if f["side"] == side]
            if xs:
                split.append((root, side, None, len(xs), med(xs), by_root[root][0]["ticks"]))
        for sess in sorted({f["session"] for f in by_root[root] if f["session"]}):
            xs = [f["slip"] for f in by_root[root] if f["session"] == sess]
            split.append((root, "both", sess, len(xs), med(xs), by_root[root][0]["ticks"]))
    return {"n": n, "main": main, "n_main": len(mf), "unit": unit, "slip": max(0.0, med(f["slip"] for f in mf)),
            "slip_raw": med(f["slip"] for f in mf), "tick": specs.tick_size(main), "comm": med(comms) if comms else None,
            "comm_unit": "per_contract" if mf[0]["ticks"] else "per_share", "first": times[0], "last": times[-1],
            "split": split}


def render(b: dict) -> str:
    L = ["# Written by `qwk costs from-fills` from your own fills. Medians, not means.",
         f"# n = {b['n']} fills with an intended price, {b['first']} to {b['last']}.",
         f"# Fields below come from {b['main']} ({b['n_main']} fills); other markets are in the split."]
    for root, side, sess, n, m, ticks in b["split"]:
        what = f"{root} {side}" + (f" {sess}" if sess else "")
        L.append(f"# median slippage, {what}: {m:.4g} {'ticks' if ticks else 'bp'} (n = {n})")
    if b["slip_raw"] < 0:
        L.append("# the median fill was better than the intended price; slippage is written as 0, not as a gain.")
    if b["comm"] is not None:
        L.append(f"commission = {{ value = {b['comm']:.6g}, unit = \"{b['comm_unit']}\" }}")
    else:
        L.append("# no commission column: commission not written.")
    s = f"slippage = {{ value = {b['slip']:.6g}, unit = \"{b['unit']}\""
    L.append(s + (f", tick_size = {b['tick']:g} }}" if b["unit"] == "ticks" else " }"))
    return "\n".join(L) + "\n"


def write(fills_path: Path, target: Path, replace: bool) -> str:
    """Returns what to tell the user. Never overwrites `target` without `replace`; shows the diff instead."""
    text = render(build(measure(read_fills(fills_path))["fills"]))
    if target.exists():
        old = target.read_text(encoding="utf-8")
        if old == text:
            return f"{target} already says this. Nothing was changed."
        if not replace:
            d = "".join(difflib.unified_diff(old.splitlines(True), text.splitlines(True), "costs.toml (yours now)",
                                              "costs.toml (from your fills)"))
            raise Refused(f"{target} exists. Nothing was written; add --replace to overwrite it. The change:\n{d}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return f"Wrote {target} from your fills.\n{text}"
