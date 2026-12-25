# SPDX-License-Identifier: MIT
"""Made-up prices and trades for the card tests, and a plain-Python reference for the daily curve. No market data."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import random
from pathlib import Path

from quantwright import cli

CAP = 100_000.0


def cli_run(args, home):
    out = io.StringIO()
    code = cli.main([str(a) for a in args], cli.Deps(home=Path(home), out=out, err=out))
    return code, out.getvalue()


def weekdays(start: str, n: int) -> list[str]:
    d, out = dt.date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def daily_bars(start="2013-01-02", n=600, seed=5, drift=0.0003) -> list[dict]:
    rng, p, rows = random.Random(seed), 100.0, []
    for d in weekdays(start, n):
        o = p * (1 + rng.gauss(0, 0.002))
        c = o * (1 + rng.gauss(drift, 0.011))
        rows.append({"session_date": d, "open": o, "high": max(o, c) * 1.002, "low": min(o, c) * 0.998, "close": c,
                     "volume": 1000})
        p = c
    return rows


def write(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def swing_trades(bars, holds=((5, 60, "long"), (80, 30, "short"), (130, 150, "long"), (300, 200, "long")), symbol="AAA",
                 lots=1.0, pnl_bp=None) -> list[dict]:
    """Trades filled at the open of bar i and of bar i + hold."""
    out = []
    for i, h, side in holds:
        e, x = bars[i], bars[i + h]
        qty = round(CAP / e["open"])
        t = {"entry_ts": f"{e['session_date']}T00:00:00", "exit_ts": f"{x['session_date']}T00:00:00", "side": side,
             "qty": qty / lots, "entry_price": e["open"], "exit_price": x["open"], "symbol": symbol}
        if pnl_bp is not None:
            sg = 1 if side == "long" else -1
            t["pnl"] = sg * qty * (x["open"] - e["open"]) - qty * (x["open"] + e["open"]) * pnl_bp / 1e4
        out.append(t)
    return out


def reference(bars, trades, bp_side=0.0, start=None, end=None):
    """Day by day in a plain loop: booked P&L plus every open trade at the day's close. Entry cost on the entry day."""
    booked, eq = CAP, []
    days = [b for b in bars if (start or "") <= b["session_date"] <= (end or "9999")]
    for b in days:
        d, open_pnl = b["session_date"], 0.0
        for t in trades:
            sg, e, x = (1 if t["side"] == "long" else -1), t["entry_ts"][:10], t["exit_ts"][:10]
            c_in, c_out = (t["qty"] * p * bp_side / 1e4 for p in (t["entry_price"], t["exit_price"]))
            if x == d:
                booked += sg * t["qty"] * (t["exit_price"] - t["entry_price"]) - c_in - c_out
            elif e <= d < x:
                open_pnl += sg * t["qty"] * (b["close"] - t["entry_price"]) - c_in
        eq.append(booked + open_pnl)
    rets = [v / p - 1 for v, p in zip(eq, [CAP] + eq[:-1])]
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
    peak, dd = CAP, 0.0
    for v in eq:
        peak = max(peak, v)
        dd = min(dd, v / peak - 1)
    return {"sharpe": m / sd * math.sqrt(252), "max_dd": dd, "strategy_return": eq[-1] / CAP - 1, "days": len(eq), "eq": eq}


def lab(tmp_path: Path, runner_results=True) -> Path:
    root = tmp_path / "lab"
    (root / ".quant").mkdir(parents=True)
    (root / ".quant" / "lab.toml").write_text('runner_results = "results.json"\n' if runner_results else "")
    return root


def card(args, home) -> dict:
    code, out = cli_run(["card", "--json", *args], home)
    assert code == 0, out
    return json.loads(out)
