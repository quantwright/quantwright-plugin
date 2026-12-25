# SPDX-License-Identifier: MIT
"""What an agent writes about its own work, with dates and figures in it (ORDINARY), and price series and return series copied from a
TradingView call (COPIED), in the forms each is found in."""
from __future__ import annotations

import datetime as dt
import json


def _days(n, start="2024-01-02", step=1):
    d, out = dt.date.fromisoformat(start), []
    while len(out) < n:
        if step > 1 or d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=step)
    return out


def _md(head, rows):
    return "| " + " | ".join(head) + " |\n|" + "---|" * len(head) + "\n" + "".join("| " + " | ".join(map(str, r)) + " |\n" for r in rows)


def _csv(head, rows):
    return ",".join(head) + "\n" + "".join(",".join(map(str, r)) + "\n" for r in rows)


D = _days(8)
CLOSES = [472.65, 468.79, 467.28, 467.92, 474.60, 473.88, 476.56, 476.35]
RETURNS = [-0.0056, -0.0082, -0.0032, 0.0014, 0.0143, -0.0015, 0.0057, -0.0004]
YEARS = [("2015-01-01", "2016-12-31", 1.21, 0.084, -0.112), ("2017-01-01", "2018-12-31", 0.74, 0.051, -0.163),
         ("2019-01-01", "2020-12-31", 1.02, 0.117, -0.204), ("2021-01-01", "2022-12-31", -0.31, -0.028, -0.221)]
RUNS = ["run-3fa94c0e12bd", "run-91bb20ce77a1", "run-0c4de8a95f32", "run-d2e7716bb049"]

ORDINARY = {
    "walk-forward table": "## Walk-forward\n" + _md(["Start", "End", "Sharpe", "Return", "Max drawdown"], YEARS),
    "walk-forward csv": _csv(["train_start", "train_end", "test_start", "test_end", "sharpe"],
                             [("2015-01-01", "2016-12-31", "2017-01-01", "2017-12-31", 1.21), ("2016-01-01", "2017-12-31", "2018-01-01", "2018-12-31", 0.4),
                              ("2017-01-01", "2018-12-31", "2019-01-01", "2019-12-31", 0.92)]),
    "walk-forward bullets": "".join(f"- {a} to {b}: Sharpe {s}, max drawdown {d:.1%}\n" for a, b, s, _, d in YEARS),
    "walk-forward in code": "FOLDS = [\n" + "".join(f'    {{"start": "{a}", "end": "{b}", "sharpe": {s}, "return": {r}}},\n' for a, b, s, r, _ in YEARS) + "]\n",
    "sharpe per window start": _md(["Window start", "Sharpe", "Trades"], [(a, s, 40 + i) for i, (a, _, s, _, _) in enumerate(YEARS)]),
    "sharpe on each day it was run": _csv(["date", "sharpe"], zip(D, [0.81, 0.92, 1.1, 1.04, 0.99])),
    "run log": "# Run log\n" + _md(["Date", "Run", "Sharpe", "Return"], [(d, r, 0.8 + i / 10, f"{4 + i}.1%") for i, (d, r) in enumerate(zip(D, RUNS))]),
    "run log by version": _md(["Date", "Version", "Sharpe", "Drawdown"], [(d, f"v{i + 1}", 0.8 + i / 10, f"-{12 - i}.4%") for i, d in enumerate(D[:4])]),
    "run log lines": "".join(f"{d} 14:3{i} {r} sharpe={0.8 + i / 10:.2f} trades={120 + i}\n" for i, (d, r) in enumerate(zip(D, RUNS))),
    "run log json": json.dumps([{"date": d, "run_id": r, "sharpe": 0.8 + i / 10, "return": 0.04 + i / 100} for i, (d, r) in enumerate(zip(D, RUNS))]),
    "changelog": "## Changelog\n- 2026-12-01 v1.2: fee raised to 0.10\n- 2026-12-03 v1.3: lookback 20 to 50\n- 2026-12-08 v1.4: stop 2.5 ATR\n- 2026-12-09 v1.5: lookback 60\n",
    "changelog table": _md(["Date", "Change", "Commit"], [("2026-12-01", "lookback 20 to 50", "a1b2c3d"), ("2026-12-02", "fee 0.05 to 0.10", "9f8e7d6"),
                                                         ("2026-12-03", "stop 2.0 to 2.5", "0011aab")]),
    "diary": "2026-12-14: slept 6.5 hours, sat out\n2026-12-15: took 2 trades, felt rushed after 10:30\n2026-12-16: no trades, read 40 pages\n2026-12-17: stopped at 15:45, tired\n",
    "diary in bullets": "- **2026-12-14** Ran 12 variants, kept 3.\n- **2026-12-15** Dropped the 200 day filter.\n- **2026-12-16** Asked for 10 more years.\n",
    "diary table": _md(["Date", "Hours", "Mood"], [("2026-12-14", 6.5, "calm"), ("2026-12-15", 4.0, "rushed"), ("2026-12-16", 7.5, "tired")]),
    "deposits": "## Deposits\n" + _md(["Date", "Deposit"], [("2026-01-05", 500), ("2026-02-05", 500), ("2026-03-05", 750), ("2026-04-07", 500)]),
    "deposits and withdrawals": _csv(["date", "deposit", "withdrawal"], [("2026-01-05", 500, 0), ("2026-02-05", 500, 0), ("2026-03-05", 0, 250)]),
    "deposits in code": 'DEPOSITS = {"2026-01-05": 500, "2026-02-05": 500, "2026-03-05": 750}\n',
    "fee schedule": "# Fees\n" + _md(["From", "Commission", "Fee"], [("2020-01-01", 0.35, "0.10%"), ("2022-01-01", 0.25, "0.08%"), ("2024-01-01", 0.2, "0.05%")]),
    "fee schedule yaml": "commission:\n  2020-01-01: 0.35\n  2022-01-01: 0.25\n  2024-01-01: 0.20\n",
    "settings by start date": _csv(["start_date", "lookback", "threshold", "stop"], [("2018-01-01", 20, 1.5, 2.0), ("2020-01-01", 50, 1.5, 2.5), ("2022-01-01", 60, 2.0, 2.5)]),
    "indicator settings by start date": _md(["From", "RSI length", "ATR multiplier"], [("2018-01-01", 14, 2.0), ("2020-01-01", 10, 2.5), ("2022-01-01", 2, 3.0)]),
    "settings in code": 'SETTINGS = {"2018-01-01": {"lookback": 20, "risk": 0.5}, "2020-01-01": {"lookback": 50, "risk": 0.5}, "2022-01-01": {"lookback": 60, "risk": 1.0}}\n',
    "win rate and profit factor": _md(["As of", "Win rate", "Profit factor", "Number of trades"], [(d, f"{52 + i}%", 1.2 + i / 10, 100 + i) for i, d in enumerate(D[:5])]),
    "tries per day": _csv(["date", "tries", "kept"], [(d, 10 + i, i) for i, d in enumerate(D[:5])]),
    "tasks": "- [x] 2026-12-14 add 10 years of data\n- [ ] 2026-12-15 check 3 more markets\n- [ ] 2026-12-18 write up the 12 tries\n",
    "invoices": _md(["Date", "Data subscription cost"], [("2026-10-01", "$49.00"), ("2026-11-01", "$49.00"), ("2026-12-01", "$59.00")]),
    "date ranges": "Tested 2015-01-01 to 2019-12-31, then 2020-01-01 to 2022-12-31. Kept back 2023-01-01 to 2024-12-31 (24 months).\n",
    "data coverage": _md(["First day", "Last day", "Rows", "File"], [("2010-01-04", "2024-12-31", 3773, "spy.csv"), ("2012-05-18", "2024-12-31", 3176, "qqq.csv"),
                                                                    ("2015-01-02", "2024-12-31", 2516, "iwm.csv")]),
    "yearly returns with their range": _csv(["from", "to", "return", "max drawdown"], [(f"{y}-01-01", f"{y}-12-31", 0.02 * (y - 2018), -0.1) for y in range(2019, 2024)]),
    "equity at each deposit, with the run": _md(["Date", "Run id", "Equity"], [(d, r, 10000 + 137 * i) for i, (d, r) in enumerate(zip(D, RUNS))]),
    "aligned text table": "date         sharpe   trades\n" + "".join(f"{d}   {0.8 + i / 10:.2f}     {40 + i}\n" for i, d in enumerate(D[:4])),
}

_series = list(zip(D, CLOSES))
COPIED = {
    "closes, csv": _csv(["date", "close"], _series),
    "closes, no header": "".join(f"{d},{c}\n" for d, c in _series),
    "closes with the symbol": "".join(f"{d} SPY {c}\n" for d, c in _series),
    "closes under a symbol": _csv(["date", "SPY"], _series),
    "closes under a small symbol": _csv(["date", "spy", "nvda"], [(d, c, c / 2) for d, c in _series]),
    "closes called value": _csv(["date", "value"], _series),
    "closes under a study's heading": "## STUDY: SPY momentum\n" + "".join(f"{d}, {c}\n" for d, c in _series),
    "closes, table": "# SPY daily\n" + _md(["Date", "Close"], _series),
    "closes with a note beside each": _csv(["date", "close", "comment"], [(d, c, "gap up on strong earnings news") for d, c in _series]),
    "closes with a run id": _csv(["date", "run", "close"], [(d, RUNS[0], c) for d, c in _series]),
    "closes in a dict": "SPY = " + json.dumps(dict(_series)),
    "closes in a dict under another heading": "## Fees\n\nSPY = " + json.dumps(dict(_series)),
    "closes in json": json.dumps([{"time": d, "close": c} for d, c in _series]),
    "closes in seconds": json.dumps([{"time": 1704153600 + 86400 * i, "value": c} for i, c in enumerate(CLOSES)]),
    "closes with blank lines between": "\n".join(f"{d}, {c}\n" for d, c in _series),
    "bars": "".join(f"{d},{c - 1:.2f},{c + 1.2:.2f},{c - 2.1:.2f},{c}\n" for d, c in _series),
    "hourly": "".join(f"2024-01-02 {9 + i:02d}:30,{c}\n" for i, c in enumerate(CLOSES)),
    "weekly": "".join(f"{d},{c}\n" for d, c in zip(_days(8, step=7), CLOSES)),
    "volume": _csv(["date", "volume"], [(d, 71000000 + i * 12345) for i, d in enumerate(D)]),
    "an indicator": _csv(["date", "sma_200"], [(d, c - 12) for d, c in _series]),
    "daily returns": _csv(["date", "return"], zip(D, RETURNS)),
    "daily returns, table": "## Daily returns\n" + _md(["Date", "Return"], [(d, f"{r:.2%}") for d, r in zip(D, RETURNS)]),
    "daily returns in a dict": "spy_returns = " + json.dumps(dict(zip(D, RETURNS))),
    "daily change": _csv(["date", "change %"], [(d, round(100 * r, 2)) for d, r in zip(D, RETURNS)]),
    "rebased": _csv(["date", "rebased to 100"], [(d, round(100 * c / CLOSES[0], 2)) for d, c in _series]),
    "daily equity": _csv(["date", "equity"], [(d, 10000 + 21.5 * i) for i, d in enumerate(D)]),
}
