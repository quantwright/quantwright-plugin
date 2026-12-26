# SPDX-License-Identifier: MIT
"""Writes vectors/court-frozen/frozen-stats.json ONCE: the same trades, bars and seed give the same frozen statistics
in the kit (quantwright/courtfreeze.py stats_from_files) and in the app (lib/core/courtFreeze.ts frozenFromRun).

    python vectors/court-frozen/generate.py            # refuses to overwrite; delete the file to regenerate

Inputs are synthetic and drawn by a 64-bit LCG written out below, so nothing depends on numpy's or any library's generator. Prices are
rounded to 4 places and written as JSON decimals, which both sides read to the same doubles. Each case lists its trades in file form
(entry/exit day, side, qty, entry/exit price, pnl, optional risk in money); both sides turn them into the court's fractions of notional
the same way (ret = pnl / (entry_price * qty), risk = risk / notional, cost = gross - ret). The expected statistics are what the
kit's code returned when this file was written.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent / "frozen-stats.json"


class Lcg:
    def __init__(self, seed):
        self.s = seed

    def u(self):
        self.s = (self.s * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        return (self.s >> 11) / float(1 << 53)


def weekdays(start_ord, n):
    import datetime as dt
    d, out = dt.date.fromordinal(start_ord), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def make(with_risk, in_pieces=False):
    g = Lcg(20261203)
    days = weekdays(__import__("datetime").date(2024, 1, 1).toordinal(), 300)
    bars, px = [], 100.0
    for d in days:
        o = round(px * (1 + (g.u() - 0.5) * 0.004), 4)
        c = round(o * (1 + (g.u() - 0.5) * 0.03), 4)
        h = round(max(o, c) * (1 + g.u() * 0.01), 4)
        lo = round(min(o, c) * (1 - g.u() * 0.01), 4)
        bars.append({"date": d, "open": o, "high": h, "low": lo, "close": c, "volume": 1000.0})
        px = c
    trades, i = [], 3
    while i < len(bars) - 8:
        hold = 1 + int(g.u() * 5)
        side = 1 if g.u() < 0.55 else -1
        ep, xp = bars[i]["open"], bars[i + hold]["open"]
        qty = 10.0
        gross = side * (xp - ep) * qty
        pnl = round(gross - 0.5 - 0.0005 * ep * qty, 4)
        t = {"entry": bars[i]["date"], "exit": bars[i + hold]["date"], "side": side, "qty": qty,
             "entry_price": ep, "exit_price": xp, "pnl": pnl}
        if with_risk:
            t["risk"] = round(0.02 * ep * qty, 4)
        if in_pieces and len(trades) % 3 == 0:  # closed in two pieces: a quarter at the next open, the rest at the end
            half = {"exit": bars[i + 1]["date"], "exit_price": bars[i + 1]["open"], "qty": 2.5}
            half["pnl"] = round(side * (half["exit_price"] - ep) * 2.5 - 0.125 - 0.0005 * ep * 2.5, 4)
            rest = {"qty": 7.5, "pnl": round(0.75 * pnl, 4)}
            for piece in (half, rest):
                trades.append({**t, **piece, **({"risk": round(0.02 * ep * piece["qty"], 4)} if with_risk else {})})
        else:
            trades.append(t)
        i += hold + 1 + int(g.u() * 3)
    return {"bars": bars, "trades": trades}


def main():
    if OUT.exists():
        raise SystemExit(f"{OUT.name} exists; delete it first to regenerate (it is generated once and copied byte-equal into the app).")
    import tempfile

    from quantwright import courtfreeze
    from quantwright.court import iso_week  # noqa: F401  (import check only)
    cases = []
    for cid, with_risk, in_pieces in (("r_mode", True, False), ("su_mode", False, False), ("r_mode_pieces", True, True), ("su_mode_pieces", False, True)):
        d = make(with_risk, in_pieces)
        with tempfile.TemporaryDirectory() as tmp:
            tp, bp = Path(tmp, "trades.csv"), Path(tmp, "bars.csv")
            write_files(d, tp, bp)
            made = courtfreeze.stats_from_files(tp, bp, "fz-parity01", 3, 1)
        cases.append({"id": cid, "freeze_id": "fz-parity01", "n_eff": 3, "block_weeks": 1, **d, "expected": made})
    OUT.write_text(json.dumps({
        "schema": "qw.frozen-stats/1",
        "about": "The same trades, bars and seed give the same frozen statistics in quantwright/courtfreeze.py stats_from_files and "
                 "lib/core/courtFreeze.ts frozenFromRun. Generated once by vectors/court-frozen/generate.py; never edit by hand.",
        "tolerance": {"relative": 1e-9, "why": "same IEEE-754 doubles in the same order of operations; only sum and pow order may differ in the last bits"},
        "cases": cases}, indent=1) + "\n")
    print("wrote", OUT)


def write_files(case, trades_path, bars_path):
    """The case as the kit's two files: trades.csv (the contract's columns) and daily bars.csv."""
    cols = ["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "pnl"] + (["risk"] if case["trades"] and "risk" in case["trades"][0] else [])
    rows = [",".join(cols)]
    for t in case["trades"]:
        rows.append(",".join([t["entry"], t["exit"], "long" if t["side"] > 0 else "short", repr(t["qty"]), repr(t["entry_price"]),
                              repr(t["exit_price"]), repr(t["pnl"])] + ([repr(t["risk"])] if "risk" in cols else [])))
    Path(trades_path).write_text("\n".join(rows) + "\n")
    brow = ["session_date,open,high,low,close,volume"]
    brow += [",".join([b["date"]] + [repr(b[k]) for k in ("open", "high", "low", "close", "volume")]) for b in case["bars"]]
    Path(bars_path).write_text("\n".join(brow) + "\n")


if __name__ == "__main__":
    main()
