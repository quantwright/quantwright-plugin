# SPDX-License-Identifier: MIT
"""One long, a winning short, a losing short and a short closed in parts, with what each command should say about them.

Every value here was worked out from the prices alone, before any command ran. Invented prices. NQ is 20 dollars a point.
A swapped sign can't hide: the right net is +4,800; with every short the wrong way round it is -800, with the long too -4,800.

  1  long  1 lot   20,000 -> 20,100   +100 points              +2,000
  2  short 1 lot   20,100 -> 19,900   +200 points              +4,000
  3  short 2 lots  20,000 -> 20,050    -50 points x 2          -2,000
  4  short 2 lots  20,200 -> 20,100 (1 lot), 20,260 (1 lot)    +2,000 and -1,200 = +800; left at 20,180 on average
"""
import datetime as dt

MULT = 20
CAPITAL = 100_000
# open, high, low, close of 16 weekdays from Monday 5 October 2026; every trade is filled at its day's close
OHLC = [(19990, 20030, 19950, 20000), (20010, 20060, 19980, 20040), (20030, 20070, 20000, 20050), (20060, 20120, 20030, 20100),
        (20090, 20140, 20060, 20100), (20080, 20150, 20040, 20060), (20050, 20070, 19960, 19980), (19970, 19990, 19880, 19900),
        (19920, 20010, 19910, 20000), (20010, 20060, 19970, 20030), (20020, 20080, 19990, 20040), (20030, 20070, 20000, 20050),
        (20060, 20210, 20050, 20200), (20190, 20230, 20120, 20150), (20140, 20160, 20080, 20100), (20110, 20290, 20090, 20260)]
# trade, side, lots, bar in, price in, bar out, price out, money risked, commission of the row (2 a side for each lot)
ROWS = [(1, "long", 1, 0, 20000, 3, 20100, 1000, 4), (2, "short", 1, 4, 20100, 7, 19900, 2000, 4),
        (3, "short", 2, 8, 20000, 11, 20050, 2000, 8), (4, "short", 1, 12, 20200, 14, 20100, 1000, 4), (4, "short", 1, 12, 20200, 15, 20260, 1000, 4)]
STOPS = {1: 19950, 2: 20200, 3: 20100, 4: 20250}


def weekdays(n):
    d, out = dt.date(2026, 10, 5), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def money(side, q, a, b):
    return (b - a if side == "long" else a - b) * q * MULT


def bars_csv(blocks=1):
    return "session_date,open,high,low,close,volume\n" + "".join(
        f"{d},{','.join(map(str, OHLC[i % 16]))},1000\n" for i, d in enumerate(weekdays(16 * blocks)))


def trades_csv(blocks=1, risk=True, symbol="NQZ6", whole=False):
    """`whole`: trade 4 leaves in one piece at 20,180, for a command that takes no parts."""
    day = weekdays(16 * blocks)
    rows = ROWS[:3] + [(4, "short", 2, 12, 20200, 15, 20180, 2000, 8)] if whole else ROWS
    return "entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol" + (",risk" if risk else "") + "\n" + "".join(
        f"{day[b * 16 + i]}T15:00:00Z,{day[b * 16 + j]}T15:00:00Z,{s},{q},{p},{x},{symbol}" + (f",{r}" if risk else "") + "\n"
        for b in range(blocks) for _, s, q, i, p, j, x, r, _ in rows)


# ---- the same trades as each broker writes them ----
def _us(i): return f"{weekdays(16)[i]:%m/%d/%Y} 15:00:00"
def _iso(i): return f"{weekdays(16)[i]} 15:00:00"


def ninjatrader():
    return ("Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission\n"
            + "".join(f"{k},NQ 12-26,Sim101,{s.title()},{q},{p},{x},{_us(i)},{_us(j)},{money(s, q, p, x)},{c}\n"
                      for k, (_, s, q, i, p, j, x, _, c) in enumerate(ROWS, 1)))


def tradovate_performance():
    out = "symbol,buyFillId,sellFillId,qty,buyPrice,sellPrice,pnl,boughtTimestamp,soldTimestamp,Commission\n"
    for k, (_, s, q, i, p, j, x, _, c) in enumerate(ROWS, 1):
        buy, sell = ((p, i), (x, j)) if s == "long" else ((x, j), (p, i))
        a, b = (2 * k, 2 * k + 1) if s == "long" else (2 * k + 1, 2 * k)
        out += f"NQZ6,{a},{b},{q},{buy[0]},{sell[0]},{money(s, q, p, x)},{_us(buy[1])},{_us(sell[1])},{c}\n"
    return out


def generic_closed():
    return ("open time,close time,symbol,side,qty,entry price,exit price,pnl,fees\n"
            + "".join(f"{_iso(i)},{_iso(j)},NQ,{'buy' if s == 'long' else 'sell'},{q},{p},{x},{money(s, q, p, x)},{c}\n"
                      for _, s, q, i, p, j, x, _, c in ROWS))


# bar, buy or sell, lots, price; 2 dollars a lot
FILLS = [(0, "Buy", 1, 20000), (3, "Sell", 1, 20100), (4, "Sell", 1, 20100), (7, "Buy", 1, 19900), (8, "Sell", 2, 20000), (11, "Buy", 2, 20050),
         (12, "Sell", 2, 20200), (14, "Buy", 1, 20100), (15, "Buy", 1, 20260)]


def tradovate_fills():
    return ("Contract,B/S,Filled Qty,Avg Fill Price,Fill Time,Status,Commission\n"
            + "".join(f"NQZ6,{s},{q},{p},{_us(i)},Filled,{2 * q}\n" for i, s, q, p in FILLS))


def generic_fills():
    return "Time,Symbol,Side,Quantity,Price,Commission\n" + "".join(f"{_iso(i)},NQ,{s},{q},{p},{2 * q}\n" for i, s, q, p in FILLS)


def flex():
    return ('<FlexQueryResponse><FlexStatements><FlexStatement accountId="U1"><Trades>'
            + "".join(f'<Trade accountId="U1" symbol="NQZ6" conid="1" multiplier="20" dateTime="{weekdays(16)[i]:%Y%m%d};150000" '
                      f'quantity="{q if s == "Buy" else -q}" tradePrice="{p}" ibCommission="{-2 * q}" buySell="{s.upper()}" levelOfDetail="EXECUTION" />'
                      for i, s, q, p in FILLS) + "</Trades></FlexStatement></FlexStatements></FlexQueryResponse>")


def metatrader():
    link = {3: "to #5", 4: "from #4"}
    return ("Ticket,Open Time,Type,Size,Symbol,Price,S / L,T / P,Close Time,Price,Commission,Taxes,Swap,Profit,Comment\n"
            + "".join(f"{k + 1},{_iso(i).replace('-', '.')},{'buy' if s == 'long' else 'sell'},{q},US100,{p},{STOPS[n]},0,{_iso(j).replace('-', '.')},"
                      f"{x},{-c},0,0,{money(s, q, p, x)},{link.get(k, '')}\n" for k, (n, s, q, i, p, j, x, _, c) in enumerate(ROWS)))


def tradingview():
    out = "Trade #,Type,Date/Time,Signal,Price USD,Contracts,Net P&L USD\n"
    for k, (_, s, q, i, p, j, x, _, _) in enumerate(ROWS, 1):
        for t, at, px in (("Exit", j, x), ("Entry", i, p)):
            out += f"{k},{t} {s},{weekdays(16)[at]} 15:00,s,{px},{q},{money(s, q, p, x) / MULT}\n"
    return out


READERS = {"ninjatrader": ninjatrader, "tradovate performance": tradovate_performance, "tradovate fills": tradovate_fills, "generic closed": generic_closed,
           "generic fills": generic_fills, "ibkr flex": flex, "metatrader": metatrader}

# ================= worked out by hand =================
NET = [2000, 4000, -2000, 800]
PARTS = [[2000], [4000], [-2000], [2000, -1200]]
TOTAL = 4800
AVERAGE_EXIT = [20100, 19900, 20050, 20180]
R = [2.0, 2.0, -1.0, 0.4]                                    # money over money risked: 2000/1000, 4000/2000, -2000/2000, 800/2000
RETURNS = [100 / 20000, 200 / 20100, -50 / 20000, 20 / 20200]  # points won over the entry price
# day-end money, open trades at the close. Day 6: short from 20,100 with the close at 19,980 = +2,400 on top of 102,000.
EQUITY = [100000, 100800, 101000, 102000, 102000, 102800, 104400, 106000, 106000, 104800, 104400, 104000, 104000, 106000, 108000, 104800]
DRAWDOWN = -3200 / 108000
MAE = [20000 - 19950, 20150 - 20100, 20080 - 20000, 20290 - 20200]  # 50, 50, 80, 90: a short is hurt by the high
MFE = [20120 - 20000, 20100 - 19880, 20000 - 19910, 20200 - 20050]  # 120, 220, 90, 150
MAE_R = (50 * 20 / 1000 + 50 * 20 / 2000 + 80 * 40 / 2000 + 90 * 40 / 2000) / 4   # 1.225
MFE_R = (120 * 20 / 1000 + 220 * 20 / 2000 + 90 * 40 / 2000 + 150 * 40 / 2000) / 4  # 2.35
# in a bar later: next open x (entry / entry bar's open), same exits
_LATE = [20010 * 20000 / 19990, 20080 * 20100 / 20090, 20010 * 20000 / 19920, 20190 * 20200 / 20060]
LATE = [20100 / _LATE[0] - 1, 1 - 19900 / _LATE[1], 1 - 20050 / _LATE[2], 1 - (20100 / _LATE[3] + 20260 / _LATE[3]) / 2]
KELLY = 0.85 / 1.5675                                        # mean R 0.85; (4 + 4 + 1 + 0.16)/4 - 0.85^2 = 1.5675; one try shrinks nothing
# borrow 3.65% a year on shorts, 7.3% a year of financing on longs: 1 and 2 hundredths of a percent a day
CARRY_LONG = 400_000 * 0.073 * 3 / 365                                        # 240: Mon to Thu
CARRY_SHORT = (402_000 * 5 + 800_000 * 5 + 404_000 * 2 + 404_000 * 5) * 0.0365 / 365  # 201 + 400 + 80.80 + 202 = 883.80
# statement: each exit less its commission
CLOSES = [1996, 3996, -2008, 1996, -1204]
STATEMENT = {"result": 4776, "worst": -2008, "drawdown": 2008}
# MetaTrader stops 50, 100, 100 and 50 points away: the money at risk
PLANNED = [1000, 2000, 4000, 2000]
# court, 1R = 1% of the entry: points / R, less commission in points / R
COURT = {"2026-W41": (100 - 4 / 20) / 200, "2026-W42": (200 - 4 / 20) / 201, "2026-W43": (-50 - 8 / 40) / 200, "2026-W44": (20 - 8 / 40) / 202}
# a random short from the open of bar 4 (20,090) to the open of bar 7 (19,970)
RANDOM_SHORT = 120 / 20090
# a random short from the open of bar 12 (20,060), risk 0.5%: stop 20,160.30, high of that bar 20,210: stopped, -1R
RANDOM_SHORT_STOPPED_R = -1.0

# ---- one short alone, in an account of 50,000 with a daily limit of 5% (2,500), a target of 5% (2,500) and a loss limit of 10% (5,000) ----
# Each would come out the other way with the sign swapped.
#   breaks the day   short 1 NQ 20,100 -> 20,250   -150 points x 20 = -3,000, less 4 = -3,004   past -2,500 by 504   (swapped: +2,996, passed)
#   makes the target short 1 NQ 20,250 -> 20,100   +150 points x 20 = +3,000, less 4 = +2,996   2,500 or more        (swapped: -3,004, failed)
ACCOUNT = {"accountSize": 50000, "profitTargetPct": 0.05, "maxDailyLossPct": 0.05, "maxTrailingLossPct": 0.10, "minTradingDays": 1, "drawdownType": "static"}
ALONE = {"breaks the day": (20100, 20250, -3004, "daily-loss"), "makes the target": (20250, 20100, 2996, "target-hit")}


def alone(p, x):
    return ("Trade number,Instrument,Account,Market pos.,Qty,Entry price,Exit price,Entry time,Exit time,Profit,Commission\n"
            f"1,NQ 12-26,Sim101,Short,1,{p},{x},10/05/2026 10:00:00,10/05/2026 11:00:00,{(p - x) * MULT},4\n")


def alone_list(p, x, n=4):
    """The same short on n days."""
    return "entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol,pnl\n" + "".join(
        f"{d}T10:00:00Z,{d}T11:00:00Z,short,1,{p},{x},NQZ6,{(p - x) * MULT - 4}\n" for d in weekdays(n))


# ---- two versions for `qwk validate`: 44 shorts, each held for a day, +100 and +200 points in turn, and the same with the prices the other way ----
# In every window the first has made money on each day and the second has lost on each, so the first is chosen and goes on winning.
def shorts(win, n=44):
    day = weekdays(n + 1)
    return "entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol\n" + "".join(
        f"{day[k]},{day[k + 1]},short,1,20000,{20000 - (1 if win else -1) * (100 + 100 * (k % 2))},NQZ6\n" for k in range(n))


# ---- stops that move, on a short: sold at the open of bar 1 after a close of 1,000, the first stop 50 above that close = 1,050 ----
# open, high, low, close
TRAIL = [(1000, 1005, 995, 1000),
         (998, 1004, 980, 985),    # in at 998. Close 985 + 20 = 1,005, under 1,050: the stop moves to 1,005
         (984, 990, 955, 960),     # high 990 is under 1,005. 960 + 20 = 980
         (962, 975, 950, 958),     # 975 is under 980. 958 + 20 = 978
         (958, 970, 957, 969),     # 970 is under 978. 969 + 20 = 989 is higher: the stop stays at 978
         (970, 981, 966, 975),     # opens under 978 and trades to 981: bought back at 978. At 989 it would still be open
         (974, 976, 970, 972)]
TRAIL_OUT = (998, 978, 5)          # in, out, bar out: +20 points
BREAK_EVEN = [(1000, 1005, 995, 1000),
              (998, 1004, 988, 990),   # in at 998. 998 - 990 = 8 points, under 15: the stop stays at 1,050
              (989, 992, 978, 980),    # 998 - 980 = 18 points, 15 or more: the stop moves to 998
              (985, 999, 984, 995),    # opens under 998 and trades to 999: bought back at 998. At 1,050 it would still be open
              (994, 996, 990, 992)]
BREAK_EVEN_OUT = (998, 998, 3)     # 0 points
