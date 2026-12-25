# SPDX-License-Identifier: MIT
"""Ordinary bar files as platforms and spreadsheets write them, each with the bars it holds (made-up prices). An import that
refuses one of them, or reads another number or time from it, is a defect (review of 22 Dec 2026)."""
from __future__ import annotations

import datetime as dt
import random

ET, ATHENS = "America/New_York", "Europe/Athens"
HEAD = "Date,Open,High,Low,Close,Volume\n"


def _days(n):
    d, out = dt.date(2024, 3, 1), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(dt.datetime.combine(d, dt.time()))
        d += dt.timedelta(1)
    return out


DAYS = _days(60)
RTH = [d + dt.timedelta(hours=9, minutes=30 * i + 30) for d in _days(12) for i in range(13)]
HOURS = [d + dt.timedelta(hours=i) for d in _days(12) for i in range(24)]


def _bars(times, start, places, step=0.002, seed=3):
    rnd, p, out = random.Random(seed), start, []
    for t in times:
        c = p * (1 + rnd.gauss(0, step))
        out.append((t, *(round(x, places) for x in (p, max(p, c) * (1 + step / 3), min(p, c) * (1 - step / 3), c)), rnd.randint(1000, 99999)))
        p = c
    return out


def _file(bars, when, price, volume=str, sep=",", head=HEAD, tail=""):
    return head.replace(",", sep) + "".join(sep.join([when(t), *map(price, px), volume(v)]) + tail + "\n" for t, *px, v in bars)


def _at(fmt):
    return lambda t: t.strftime(fmt)


def _places(n):
    return lambda x: f"{x:.{n}f}"


def _comma(n, group=False):
    return lambda x: f"{x:,.{n}f}".translate(str.maketrans(",.", ".," if group else "\0,")).replace("\0", "")


def _quoted(v):
    return f'"{v:,}"'


_SHARE, _INTRADAY = _bars(DAYS, 180, 2), _bars(RTH, 180, 2)
_YEN, _YEN_H, _EUR_H = _bars(DAYS, 151.2, 3), _bars(HOURS, 151.2, 3), _bars(HOURS, 1.09, 5)
_CHEAP = _bars(DAYS, 18, 3)
_BIG, _WHOLE, _COIN = _bars(DAYS, 17500, 2), _bars(DAYS, 180, 0, 0.02), _bars(DAYS, 65000, 0)
_MT5 = "<DATE>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
_MT5_TIME = _MT5.replace("<OPEN>", "<TIME>\t<OPEN>")
_TIME = "Date,Time,Open,High,Low,Close,Volume\n"
_ISO = "%Y-%m-%d %H:%M:%S"


def _epoch(t):
    return str(int(t.replace(tzinfo=dt.timezone.utc).timestamp()))


# name: (text, answers, the bars it holds, the clock its times are on: None for days). A decimal_mark answer stands only where
# nothing in the file settles it.
FILES = {
    "USDJPY_H1_mt5.csv": (_file(_YEN_H, _at("%Y.%m.%d\t%H:%M:%S"), _places(3), sep="\t", head=_MT5_TIME, tail="\t0\t2"),
                          {"tz": ATHENS, "venue": "FX"}, _YEN_H, ATHENS),
    "USDJPY_D1_mt5.csv": (_file(_YEN, _at("%Y.%m.%d"), _places(3), sep="\t", head=_MT5, tail="\t0\t2"), {"venue": "FX"}, _YEN, None),
    "USDJPY_mt5_exceleu.csv": (_file(_YEN, _at("%d.%m.%Y"), _comma(3), sep=";", head=_MT5.replace("\t", ";"), tail=";0;2"),
                               {"venue": "FX", "decimal_mark": "comma"}, _YEN, None),
    "EURUSD60_mt4.csv": (_file(_EUR_H, _at("%Y.%m.%d,%H:%M"), _places(5), head=""), {"tz": ATHENS, "venue": "FX"}, _EUR_H, ATHENS),
    "USDJPY60_mt4.csv": (_file(_YEN_H, _at("%Y.%m.%d,%H:%M"), _places(3), head=""), {"tz": ATHENS, "venue": "FX"}, _YEN_H, ATHENS),
    "AAPL_iso.csv": (_file(_INTRADAY[:65], _at("%Y-%m-%dT%H:%M:%S-05:00"), str, head="Datetime" + HEAD[4:]), {"venue": "XNYS"}, _INTRADAY[:65], ET),
    "USDJPY_unix.csv": (_file(_YEN_H, _epoch, _places(3), head="Timestamp" + HEAD[4:]), {"venue": "FX"}, _YEN_H, "UTC"),
    "AAPL_daily.csv": (_file(_SHARE, _at("%Y-%m-%d"), str), {"venue": "XNYS"}, _SHARE, None),
    "SAP_eu_excel.csv": (_file(_SHARE, _at("%d.%m.%Y"), _comma(2), sep=";"), {"venue": "XETR"}, _SHARE, None),
    "DAX_eu_thousands.csv": (_file(_BIG, _at("%d.%m.%Y"), _comma(2, True), _comma(0, True), ";"), {"venue": "XETR"}, _BIG, None),
    "USDJPY_eu3.csv": (_file(_YEN, _at("%d.%m.%Y"), _comma(3), sep=";"), {"venue": "FX", "decimal_mark": "comma"}, _YEN, None),
    "EURUSD_eu5.csv": (_file(_EUR_H[::24], _at("%d.%m.%Y"), _comma(5), sep=";"), {"venue": "FX"}, _EUR_H[::24], None),
    "USDJPY_semi_dot3.csv": (_file(_YEN, _at("%d.%m.%Y"), _places(3), sep=";"), {"venue": "FX", "decimal_mark": "point"}, _YEN, None),
    "USDJPY_pandas_semi.csv": (_file(_YEN, _at("%Y-%m-%d"), repr, sep=";"), {"venue": "FX"}, _YEN, None),
    "AAPL_us_quoted_volume.csv": (_file(_SHARE, _at("%m/%d/%Y"), _places(2), _quoted), {"venue": "XNYS"}, _SHARE, None),
    "X_us_three_places.csv": (_file(_CHEAP, _at("%m/%d/%Y"), _places(3), _quoted), {"venue": "XNYS"}, _CHEAP, None),
    "BRK_us_whole.csv": (_file(_WHOLE, _at("%m/%d/%Y"), _places(0), _quoted), {"venue": "XNYS"}, _WHOLE, None),
    "BTC_us_quoted_price.csv": (_file(_COIN, _at("%Y-%m-%d"), lambda x: f'"{x:,.0f}"'), {"venue": "24x7", "decimal_mark": "point"}, _COIN, None),
    "AAPL_ampm.csv": (_file(_INTRADAY, _at("%m/%d/%Y %I:%M:%S %p"), _places(2)), {"venue": "XNYS"}, _INTRADAY, ET),
    "AAPL_est.csv": (_file(_INTRADAY, _at(_ISO + " EST"), _places(2)), {"venue": "XNYS"}, _INTRADAY, ET),
    "AAPL_zone_name.csv": (_file(_INTRADAY, _at(_ISO + " America/New_York"), _places(2)), {"venue": "XNYS"}, _INTRADAY, ET),
    "AAPL_zone_eastern.csv": (_file(_INTRADAY, _at(_ISO + " US/Eastern"), _places(2)), {"venue": "XNYS"}, _INTRADAY, ET),
    "TM_zone_tokyo.csv": (_file(_INTRADAY, _at(_ISO + " Asia/Tokyo"), _places(2)), {}, _INTRADAY, "Asia/Tokyo"),
    "EURUSD_duka.csv": (_file(_EUR_H, _at("%d.%m.%Y %H:%M:%S.000"), _places(5), head="Gmt time" + HEAD[4:]), {"venue": "FX"}, _EUR_H, "UTC"),
    "USDJPY_duka_local.csv": (_file(_YEN_H, _at("%d.%m.%Y %H:%M:%S.000 GMT+0200"), _places(3), lambda v: f"{v}.0", head="Local time" + HEAD[4:]),
                              {"venue": "FX"}, _YEN_H, "Etc/GMT-2"),
    "EURUSD_gmt2.csv": (_file(_EUR_H, _at(_ISO + " GMT+2"), _places(5)), {"venue": "FX"}, _EUR_H, "Etc/GMT-2"),
    "AAPL_yf_hourly.csv": (_file(_INTRADAY[:65], _at(_ISO + "-05:00"), _places(2), head="Datetime" + HEAD[4:]), {"venue": "XNYS"}, _INTRADAY[:65], ET),
    "AAPL_hhmm.csv": (_file(_INTRADAY, _at("%Y%m%d,%H%M"), _places(2), head=_TIME), {"venue": "XNYS"}, _INTRADAY, ET),
    "AAPL_hmm.csv": (_file(_INTRADAY, lambda t: f"{t:%Y%m%d},{int(f'{t:%H%M}')}", _places(2), head=_TIME), {"venue": "XNYS"}, _INTRADAY, ET),
    "AAPL_hmmss.csv": (_file(_INTRADAY, lambda t: f"{t:%Y%m%d},{int(f'{t:%H%M%S}')}", _places(2), head=_TIME), {"venue": "XNYS"}, _INTRADAY, ET),
    "EURUSD_midnight_0.csv": (_file(_EUR_H, lambda t: f"{t:%Y%m%d},{int(f'{t:%H%M}')}", _places(5), head=_TIME), {"venue": "FX", "tz": "UTC"}, _EUR_H, "UTC"),
    "EURUSD_midnight_0s.csv": (_file(_EUR_H, lambda t: f"{t:%Y%m%d},{int(f'{t:%H%M%S}')}", _places(5), head=_TIME), {"venue": "FX", "tz": "UTC"}, _EUR_H, "UTC"),
    "NG_semi_grouped_volume.csv": (_file(_YEN, _at("%d.%m.%Y"), _places(3), lambda v: f"{v:,}", ";"), {"venue": "XNYM", "decimal_mark": "point"}, _YEN, None),
    "ETH_eu_volume_with_point.csv": (_file([(*b[:5], b[5] + 0.57142857) for b in _BIG], _at("%d.%m.%Y"), _comma(2, True), _places(8), ";"),
                                     {"venue": "24x7"}, [(*b[:5], b[5] + 0.57142857) for b in _BIG], None),
    "UJ_no_header.txt": (_file(_YEN, _at("%Y.%m.%d"), _places(3), sep="\t", head=""), {"venue": "FX", "decimal_mark": "point"}, _YEN, None),
    "X_midnight_offset.csv": (_file(_SHARE, _at("%Y-%m-%d 00:00:00+00:00"), _places(2)), {"venue": "XNYS"}, _SHARE, None),
}
