# SPDX-License-Identifier: MIT
"""Synthetic files in each known vendor shape, written from seeded Sim bars, with messy variants.

No vendor, exchange or TradingView data: every price is made here. Each maker returns (path, truth) where truth is the
contract bars the file stands for (UTC ns, bar open) and the symbol, so a test can compare data_roots.
"""
from __future__ import annotations

import datetime as dt
import gzip
import io
import zipfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from quantwright.data import calendars as cal

NS = 10**9
ET = cal.ET
UTC = dt.timezone.utc


def es_bars(start="2024-03-05", end="2024-03-14", seed=11, step_min=1) -> dict:
    """CME Globex minute bars across the US/EU DST gap (US clocks moved 10 Mar 2024, Europe's on 31 Mar)."""
    d0, d1 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    walls, d = [], d0
    while d <= d1:
        if d.weekday() in (6, 0, 1, 2, 3):
            t = dt.datetime.combine(d, dt.time(18, 0), ET)
            stop = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(17, 0), ET)
            while t < stop:
                walls.append(t)
                t = (t.astimezone(UTC) + dt.timedelta(minutes=step_min)).astimezone(ET)
        d += dt.timedelta(days=1)
    return _ohlc([int(w.timestamp()) * NS for w in walls], seed, 5000.0, 0.25)


def stock_bars(start="2024-03-05", end="2024-03-14", seed=12, lo=(9, 30), hi=(16, 0)) -> dict:
    """XNYS minute bars inside [lo, hi) ET on weekdays."""
    d0, d1 = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    out, d = [], d0
    while d <= d1:
        if d.weekday() < 5:
            t = dt.datetime.combine(d, dt.time(*lo), ET)
            stop = dt.datetime.combine(d, dt.time(*hi), ET)
            while t < stop:
                out.append(int(t.timestamp()) * NS)
                t += dt.timedelta(minutes=1)
        d += dt.timedelta(days=1)
    return _ohlc(out, seed, 150.0, 0.01)


def daily_bars(start="2023-01-02", days=120, seed=13) -> dict:
    ds = np.arange(np.datetime64(start), np.datetime64(start) + np.timedelta64(days * 2, "D"))
    ds = ds[np.is_busday(ds)][:days]
    a = _ohlc(list(range(len(ds))), seed, 80.0, 0.01)
    a.pop("ts")
    a["session_date"] = ds
    return a


def _ohlc(ts, seed, base, tick) -> dict:
    rng = np.random.default_rng(seed)
    n = len(ts)
    close = base + np.cumsum(rng.integers(-2, 3, n)) * tick
    opn = np.concatenate([[base], close[:-1]])
    high = np.maximum(opn, close) + rng.integers(0, 2, n) * tick
    low = np.minimum(opn, close) - rng.integers(0, 2, n) * tick
    r = lambda x: np.round(x / tick) * tick  # noqa: E731
    return {"ts": np.array(ts, dtype=np.int64), "open": r(opn), "high": r(high), "low": r(low), "close": r(close),
            "volume": rng.integers(1, 500, n).astype(float)}


def wall(ts_ns: int, zone: str) -> dt.datetime:
    u = dt.datetime.fromtimestamp(ts_ns // NS, UTC)
    return (u + cal._off(cal.zone(zone), u)).replace(tzinfo=None)


def px(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


def _write(path: Path, text: str, variant: str) -> Path:
    if variant == "bom":
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    elif variant == "utf16":
        path.write_bytes(text.encode("utf-16"))
    elif variant == "zip":
        path = path.with_suffix(path.suffix + ".zip") if not path.name.endswith(".zip") else path
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(path.name[:-4], text)
    elif variant == "gz":
        path = path.with_suffix(path.suffix + ".gz")
        path.write_bytes(gzip.compress(text.encode("utf-8")))
    else:
        path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- the shapes

def mt5_bars(folder: Path, variant: str):
    a = es_bars()
    lines = ["<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "NY+7")  # broker "New York close" server time
        lines.append(f"{w:%Y.%m.%d}\t{w:%H:%M:%S}\t" + "\t".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f"\t{int(a['volume'][i])}\t0\t2")
    return _write(folder / "ES_M1.csv", "\n".join(lines) + "\n", variant), a, "ES"


def ninjatrader_bars(folder: Path, variant: str):
    a = es_bars(seed=21)
    lines = []
    for i, t in enumerate(a["ts"]):
        w = wall(int(t) + 60 * NS, "UTC")  # stamped at the bar's close
        lines.append(f"{w:%Y%m%d %H%M%S};" + ";".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f";{int(a['volume'][i])}")
    return _write(folder / "ES 03-24.Last.txt", "\n".join(lines) + "\n", variant), a, "ES"


def databento_csv(folder: Path, variant: str):
    a = es_bars(seed=31)
    pretty = variant == "pretty"
    head = "ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"
    lines = [head]
    for i, t in enumerate(a["ts"]):
        ts = (np.datetime64(int(t), "ns").astype(str) + "Z") if pretty else str(int(t))
        p = [px(a[k][i]) if pretty else str(int(round(a[k][i] * 1e9))) for k in ("open", "high", "low", "close")]
        lines.append(f"{ts},33,1,4916,{','.join(p)},{int(a['volume'][i])},ESH4")
    return _write(folder / "glbx-ohlcv-1m.csv", "\n".join(lines) + "\n", "plain" if pretty else variant), a, "ESH4"


def lean(folder: Path, variant: str):
    a = stock_bars(start="2024-03-12", end="2024-03-12", seed=41)
    lines = []
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "America/New_York")
        ms = (w.hour * 3600 + w.minute * 60) * 1000
        lines.append(f"{ms}," + ",".join(str(int(round(a[k][i] * 1e4))) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])}")
    text = "\n".join(lines) + "\n"
    if variant == "zip":
        p = folder / "simeq_lean.zip"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("20240312_trade.csv", text)
        return p, a, "SIMEQ"
    return _write(folder / "20240312_trade.csv", text, variant), a, "SIMEQ"


def stooq(folder: Path, variant: str):
    a = daily_bars(seed=51)
    d = ";" if variant == "semicolon" else ","
    lines = [d.join(["<TICKER>", "<PER>", "<DATE>", "<TIME>", "<OPEN>", "<HIGH>", "<LOW>", "<CLOSE>", "<VOL>",
                     "<OPENINT>"])]
    for i, s in enumerate(a["session_date"]):
        lines.append(d.join(["SIMB.US", "D", str(s).replace("-", ""), "000000"] +
                            [px(a[k][i]) for k in ("open", "high", "low", "close")] + [str(int(a["volume"][i])), "0"]))
    return _write(folder / "simb_us_d.csv", "\n".join(lines) + "\n", "bom" if variant == "bom" else "plain"), a, "SIMB.US"


def yahoo(folder: Path, variant: str):
    a = daily_bars(seed=61)
    if variant == "yf3":
        lines = ["Price,Adj Close,Close,High,Low,Open,Volume", "Ticker,SIMC,SIMC,SIMC,SIMC,SIMC,SIMC", "Date,,,,,,"]
        for i, s in enumerate(a["session_date"]):
            lines.append(f"{s},{px(a['close'][i] * 0.98)},{px(a['close'][i])},{px(a['high'][i])},{px(a['low'][i])},"
                         f"{px(a['open'][i])},{int(a['volume'][i])}")
        return _write(folder / "simc.csv", "\n".join(lines) + "\n", "plain"), a, "SIMC"
    lines = ["Date,Open,High,Low,Close,Adj Close,Volume"]
    for i, s in enumerate(a["session_date"]):
        lines.append(f"{s},{px(a['open'][i])},{px(a['high'][i])},{px(a['low'][i])},{px(a['close'][i])},"
                     f"{px(a['close'][i] * 0.98)},{int(a['volume'][i])}")
    return _write(folder / "SIMC.csv", "\n".join(lines) + "\n", variant), a, "SIMC"


def generic(folder: Path, variant: str):
    """A plain CSV on US Central wall time: day-first dates, ';' with decimal commas, or UTF-16."""
    a = es_bars(seed=71)
    d = ";" if variant == "semicolon" else ","
    lines = [d.join(["datetime", "open", "high", "low", "close", "volume"])]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "America/Chicago")
        stamp = f"{w:%d/%m/%Y %H:%M:%S}" if variant == "dayfirst" else f"{w:%Y-%m-%d %H:%M:%S}"
        p = [px(a[k][i]) for k in ("open", "high", "low", "close")]
        if variant == "semicolon":
            p = [x.replace(".", ",") for x in p]
        lines.append(d.join([stamp] + p + [str(int(a["volume"][i]))]))
    return _write(folder / "ES_custom.csv", "\n".join(lines) + "\n", "utf16" if variant == "utf16" else "plain"), a, "ES"


def parquet(folder: Path, variant: str):
    a = es_bars(seed=81)
    if variant == "split":
        w = [wall(int(t), "UTC") for t in a["ts"]]
        cols = {"Date": [f"{x:%Y-%m-%d}" for x in w], "Time": [f"{x:%H:%M:%S}" for x in w]}
    else:
        cols = {"timestamp": pa.array(a["ts"].astype("datetime64[ns]"))}
    cols.update({k: a[k] for k in ("open", "high", "low", "close", "volume")})
    p = folder / "ES_bars.parquet"
    pq.write_table(pa.table(cols), p)
    if variant == "zip":
        zp = folder / "ES_bars.parquet.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.write(p, "ES_bars.parquet")
        p.unlink()
        return zp, a, "ES"
    return p, a, "ES"


# ---------------------------------------------------------------- vendor and platform shapes
# Headers as the vendors document them; every number is made here.

def alpaca(folder: Path, variant: str):
    a = stock_bars(seed=91)
    lines = ["timestamp,symbol,open,high,low,close,volume,trade_count,vwap"]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "UTC")
        z = "+00:00" if variant == "offset" else "Z"
        lines.append(f"{w:%Y-%m-%dT%H:%M:%S}{z},SIMA," + ",".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])},7,{px(a['close'][i])}")
    return _write(folder / "SIMA_1Min.csv", "\n".join(lines) + "\n", "plain" if variant == "offset" else variant), a, "SIMA"


def polygon(folder: Path, variant: str):
    a = stock_bars(seed=92)
    lines = ["ticker,volume,open,close,high,low,window_start,transactions"]
    for i, t in enumerate(a["ts"]):
        lines.append(f"SIMP,{int(a['volume'][i])},{px(a['open'][i])},{px(a['close'][i])},{px(a['high'][i])},"
                     f"{px(a['low'][i])},{int(t)},9")
    return _write(folder / "2024-03-12.csv", "\n".join(lines) + "\n", variant), a, "SIMP"


def tiingo(folder: Path, variant: str):
    a = daily_bars(seed=93)
    lines = ["date,close,high,low,open,volume,adjClose,adjHigh,adjLow,adjOpen,adjVolume,divCash,splitFactor"]
    for i, s in enumerate(a["session_date"]):
        d = f"{s} 00:00:00+00:00" if variant == "stamped" else str(s)
        r = [px(a[k][i]) for k in ("close", "high", "low", "open")]
        lines.append(f"{d},{','.join(r)},{int(a['volume'][i])},{px(a['close'][i] * 0.97)},{px(a['high'][i] * 0.97)},"
                     f"{px(a['low'][i] * 0.97)},{px(a['open'][i] * 0.97)},{int(a['volume'][i])},0.0,1.0")
    return _write(folder / "SIMT.csv", "\n".join(lines) + "\n", "plain" if variant == "stamped" else variant), a, "SIMT"


def alphavantage(folder: Path, variant: str):
    """Intraday on US Eastern wall time across the March 2024 DST change."""
    a = stock_bars(seed=94)
    lines = ["timestamp,open,high,low,close,volume"]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "America/New_York")
        lines.append(f"{w:%Y-%m-%d %H:%M:%S}," + ",".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])}")
    return _write(folder / "SIMV_intraday.csv", "\n".join(lines) + "\n", variant), a, "SIMV"


def dukascopy(folder: Path, variant: str):
    a = es_bars(seed=95)
    lines = ["Gmt time,Open,High,Low,Close,Volume"]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "UTC")
        lines.append(f"{w:%d.%m.%Y %H:%M:%S}.000," + ",".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f",{int(a['volume'][i])}")
    return _write(folder / "ES_Candlestick_1_M_BID.csv", "\n".join(lines) + "\n", variant), a, "ES"


def sierrachart(folder: Path, variant: str):
    a = es_bars(seed=96)
    lines = ["Date, Time, Open, High, Low, Last, Volume, NumberOfTrades, BidVolume, AskVolume"]
    for i, t in enumerate(a["ts"]):
        w = wall(int(t), "America/Chicago")
        lines.append(f"{w:%Y-%m-%d}, {w:%H:%M:%S}.000, " + ", ".join(px(a[k][i]) for k in ("open", "high", "low", "close"))
                     + f", {int(a['volume'][i])}, 5, 1, 1")
    return _write(folder / "ES.scid_BarData.txt", "\n".join(lines) + "\n", variant), a, "ES"


def tradestation(folder: Path, variant: str):
    """Month-first dates, minute stamped at the bar's close, on the exchange clock (US Central)."""
    a = es_bars(seed=97)
    lines = ['"Date","Time","Open","High","Low","Close","Vol","OI"']
    for i, t in enumerate(a["ts"]):
        w = wall(int(t) + 60 * NS, "America/Chicago")
        lines.append(f'"{w:%m/%d/%Y}","{w:%H:%M}",' + ",".join(f'"{px(a[k][i])}"' for k in ("open", "high", "low", "close"))
                     + f',"{int(a["volume"][i])}","0"')
    return _write(folder / "ES.txt", "\n".join(lines) + "\n", variant), a, "ES"


# recipe name -> (maker, three variants, answers the file can't give). Read only from a file the user already has.
VENDORS = {
    "alpaca": (alpaca, ["plain", "offset", "gz"], {}),
    "polygon": (polygon, ["gz", "plain", "zip"], {}),
    "tiingo": (tiingo, ["plain", "stamped", "bom"], {}),
    "alphavantage": (alphavantage, ["plain", "bom", "zip"], {}),
    "dukascopy": (dukascopy, ["plain", "bom", "zip"], {}),
    "sierrachart": (sierrachart, ["plain", "bom", "utf16"], {}),
    "tradestation": (tradestation, ["plain", "bom", "zip"], {}),
}


# shape -> (maker, three variants, answers the file can't give)
SHAPES = {
    "mt5_bars": (mt5_bars, ["plain", "utf16", "zip"], {}),
    "ninjatrader_bars": (ninjatrader_bars, ["plain", "bom", "gz"], {}),
    "databento_csv": (databento_csv, ["plain", "pretty", "zip"], {}),
    "lean": (lean, ["zip", "plain", "gz"], {"symbol": "SIMEQ"}),
    "stooq": (stooq, ["plain", "semicolon", "bom"], {}),
    "yahoo": (yahoo, ["plain", "yf3", "zip"], {}),
    "generic": (generic, ["plain", "dayfirst", "semicolon"], {}),
    "parquet": (parquet, ["plain", "split", "zip"], {}),
}


def truth_contract(a: dict) -> dict:
    return {k: v for k, v in a.items()}


def tradingview_list(folder: Path, k: int) -> Path:
    head = ["Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD",
            "Trade #,Type,Date and time,Signal,Price USD,Position size (qty),Net P&L USD",
            "Trade #,Type,Signal,Date/Time,Price USD,Contracts,Profit USD,Run-up USD,Drawdown USD,Cum. Profit USD"][k]
    body = "1,Exit long,2025-01-02 11:00,Close,101,1,1" + (",2,0,1" if k == 2 else "")
    if k == 1:
        body = "1,Exit long,2025-01-02 11:00,Close,101,1,1"
    p = folder / f"tv{k}.csv"
    p.write_text(head + "\n" + body + "\n", encoding="utf-8")
    return p
