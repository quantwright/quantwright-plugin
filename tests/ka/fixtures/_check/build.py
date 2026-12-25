# SPDX-License-Identifier: MIT
"""Method 1. Writes every fixture. Exact fractions; equity built forward, one day's P&L at a time.
Standard library only. Imports nothing from the kit."""
import csv, json, math, os
from datetime import date, timedelta
from fractions import Fraction as F
from decimal import Decimal, getcontext
getcontext().prec = 40
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NO_BAR = {date(2024, 3, 29)}          # Good Friday: the file has no bar, as on XNYS
RT, ST = 1e-6, 1e-4                   # tolerance for ratios and correlations; for Sharpes


def sessions(start, n):
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5 and d not in NO_BAR:
            out.append(d.isoformat())
        d += timedelta(1)
    return out


def bars(days, closes, ohl=None):
    """open = the previous close; high/low = 1 beyond open and close, unless given."""
    rows, prev = [], F(str(closes[0]))
    for i, (d, c) in enumerate(zip(days, closes)):
        c = F(str(c)); o = prev
        h, l = max(o, c) + 1, min(o, c) - 1
        if ohl and i in ohl:
            o, h, l = [F(str(x)) for x in ohl[i]]
        rows.append((d, o, h, l, c)); prev = c
    return rows


def T(ed, et, xd, xt, side, qty, ep, xp, pnl=None):
    return dict(ed=ed, et=et, xd=xd, xt=xt, side=side, q=F(str(qty)), ep=F(str(ep)),
                xp=None if xp is None else F(str(xp)), pnl=None if pnl is None else F(str(pnl)))


def sgn(t): return 1 if t["side"] == "long" else -1


def day_pnl(rows, trades, com=F(0), cost_at="each side"):
    """P&L of each day, marked at that day's close. com = commission per share per side."""
    out, prev = [], None
    for d, o, h, l, c in rows:
        p = F(0)
        for t in trades:
            if t["ed"] > d or (t["xd"] and t["xd"] < d):
                continue
            a = t["ep"] if t["ed"] == d else prev
            b = t["xp"] if t["xd"] == d else c
            p += sgn(t) * t["q"] * (b - a)
            fee = com * t["q"]
            if cost_at == "each side":
                p -= fee * ((t["ed"] == d) + (t["xd"] == d))
            elif cost_at == "exit":
                p -= 2 * fee * (t["xd"] == d)
            elif cost_at == "entry":
                p -= 2 * fee * (t["ed"] == d)
        out.append(p); prev = c
    return out


def booked_pnl(days, trades, com=F(0)):
    """The old way: a trade's whole P&L on the day it closes."""
    return [sum((sgn(t) * t["q"] * (t["xp"] - t["ep"]) - 2 * com * t["q"]
                 for t in trades if t["xd"] == d), F(0)) for d in days]


def equity(pnl, cap):
    out, e = [], F(cap)
    for p in pnl:
        e += p; out.append(e)
    return out


def rets(eq, cap):
    prev, out = F(cap), []
    for e in eq:
        out.append(e / prev - 1); prev = e
    return out


def maxdd(eq, first):
    peak, worst = F(first), F(0)
    for e in eq:
        peak = max(peak, e); worst = min(worst, e / peak - 1)
    return worst


def sharpe(r, ddof=1, year=252):
    n = len(r)
    if n < 2: return None
    m = sum(r) / n
    var = sum((x - m) ** 2 for x in r) / (n - ddof)
    if var == 0: return None
    x = F(m * m * year) / F(var)
    v = (Decimal(x.numerator) / Decimal(x.denominator)).sqrt()
    return float(v if m >= 0 else -v)


def corr(a, b):
    n = len(a); ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    return float(cov) / math.sqrt(float(va * vb))


def sharpe_block(days, pnl, old, trades, cap):
    r = rets(equity(pnl, cap), cap)
    held = [any(t["ed"] <= d and (not t["xd"] or t["xd"] >= d) for t in trades) for d in days]
    logs = [math.log(1 + x) for x in r]; m = sum(logs) / len(logs)
    ls = math.sqrt(sum((x - m) ** 2 for x in logs) / (len(logs) - 1))
    return dict(value=sharpe(r), tolerance=ST, old_wrong=sharpe(rets(equity(old, cap), cap)),
        other_readings=dict(
            daily_pnl_over_starting_capital=sharpe([p / F(cap) for p in pnl]),
            first_tested_day_gives_no_return=sharpe(r[1:]),
            log_returns=m / ls * math.sqrt(252)),
        wrong_readings=dict(
            population_deviation=sharpe(r, ddof=0), root_365=sharpe(r, year=365),
            flat_days_left_out=sharpe([x for x, h in zip(r, held) if h])))


def fmt(x):
    f = float(x); return str(int(f)) if f == int(f) else repr(round(f, 10))


def write(fid, trades, rows, results, expected, costs=None, pnlcol=False):
    p = os.path.join(ROOT, fid); os.makedirs(p, exist_ok=True)
    with open(os.path.join(p, "trades.csv"), "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["entry_ts", "exit_ts", "side", "qty", "entry_price", "exit_price", "symbol"] + (["pnl"] if pnlcol else []))
        for t in trades:
            w.writerow([f"{t['ed']}T{t['et']}", f"{t['xd']}T{t['xt']}" if t["xd"] else "", t["side"], fmt(t["q"]),
                        fmt(t["ep"]), fmt(t["xp"]) if t["xp"] is not None else "", "SIM"] + ([fmt(t["pnl"])] if pnlcol else []))
    if rows:
        with open(os.path.join(p, "bars.csv"), "w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n"); w.writerow(["session_date", "open", "high", "low", "close", "volume"])
            for r in rows: w.writerow([r[0]] + [fmt(x) for x in r[1:]] + [1000])
    if costs: open(os.path.join(p, "costs.toml"), "w").write(costs)
    dump(os.path.join(p, "results.json"), results)
    dump(os.path.join(p, "results-dates-only.json"), {k: results[k] for k in ("start", "end")})
    dump(os.path.join(p, "expected.json"), expected)


def dump(path, o):
    with open(path, "w") as fh: json.dump(o, fh, indent=1); fh.write("\n")


def tested(rows, s, e): return [r for r in rows if s <= r[0] <= e]


def standard(fid, why, trades, rows, s, e, cap=10000, com=F(0), costs=None, extra=None, n_trades=None, pnlcol=False, cost_at="each side", oldtrades=None):
    allrows = rows; rows_t = tested(rows, s, e); days = [r[0] for r in rows_t]
    pnl = day_pnl(rows_t, trades, com, cost_at); eq = equity(pnl, cap)
    alldays = [r[0] for r in allrows]
    old = booked_pnl(alldays, trades, com); oldeq = equity(old, cap)
    old_t = booked_pnl(days, trades, com)
    bh = rows_t[-1][4] / rows_t[0][4] - 1; bhall = allrows[-1][4] / allrows[0][4] - 1
    n_closed = sum(1 for t in trades if t["xd"] and t["xd"] <= e)
    fig = dict(
        max_dd=dict(value=float(maxdd(eq, cap)), tolerance=RT, old_wrong=float(maxdd(oldeq, cap)),
                    other_readings=dict(peak_starts_at_first_close_not_at_capital=float(maxdd(eq, eq[0])))),
        sharpe=sharpe_block(days, pnl, old_t, trades, cap),
        strategy_return=dict(value=float(eq[-1] / cap - 1), tolerance=RT, old_wrong=float(oldeq[-1] / cap - 1)),
        buy_hold_return=dict(value=float(bh), tolerance=RT, old_wrong=float(bhall)),
        trades=dict(value=n_closed, tolerance=0, old_wrong=len(trades)))
    if len(alldays) != len(days):
        fig["sharpe"]["old_wrong_over_every_bar_in_the_file"] = sharpe(rets(oldeq, cap))
    exp = dict(id=fid, why=why, capital=cap, tested=dict(start=s, end=e, sessions=len(days)),
               card_args=["--capital", str(cap), "--trades", "trades.csv", "--bars", "bars.csv"] + (["--costs", "costs.toml"] if costs else []),
               daily_equity={d: float(x) for d, x in zip(days, eq)}, figures=fig)
    if extra: extra(exp, rows_t, days, trades, cap)
    for f in list(fig.values()) + list(fig.get("cost_ladder_sharpe", {}).values()):
        if isinstance(f, dict) and "old_wrong" in f and f.get("value") is not None:
            f["tells_old_from_new"] = f["old_wrong"] is None or abs(f["old_wrong"] - f["value"]) > 10 * f["tolerance"]
    res = dict(start=s, end=e, net=float(eq[-1] / cap - 1), hold=float(bh), trades=n_closed)
    write(fid, trades, allrows, res, exp, costs, pnlcol)
    return exp


O, C, C0 = "13:30:00", "20:00:00", "21:00:00"     # UTC: 09:30 and 16:00 New York in summer time; 16:00 in winter time
M = sessions("2024-03-11", 40)


def intraday_extreme(exp, rows, days, trades, cap):
    """Trough at the day's worst price for the position held into the day; peak on closes. Trades here enter and exit at closes."""
    eq = [F(cap)] + [F(str(v)) for v in exp["daily_equity"].values()]
    peak, worst, prevc = F(cap), F(0), None
    for i, (d, o, h, l, c) in enumerate(rows):
        for t in trades:
            if t["ed"] < d and t["xd"] >= d:
                x = l if sgn(t) > 0 else h
                worst = min(worst, (eq[i] + sgn(t) * t["q"] * (x - prevc)) / peak - 1)
        peak = max(peak, eq[i + 1]); worst = min(worst, eq[i + 1] / peak - 1); prevc = c
    exp["figures"]["max_dd"]["other_readings"]["trough_at_the_days_worst_price"] = float(worst)


def main():
    d = M
    dip = bars(d[:6], [100, 90, 80, 90, 100, 110])
    standard("01-long-deep-dip", "One long held through a deep dip and closed in profit: exit-day booking shows no drawdown at all.",
             [T(d[0], C, d[5], C, "long", 100, 100, 110)], dip, d[0], d[5], extra=intraday_extreme)
    standard("02a-short-same-bars", "The same dates, size and prices as 01, sold short: a gain given back, so the peak is not the capital.",
             [T(d[0], C, d[5], C, "short", 100, 100, 110)], dip, d[0], d[5], extra=intraday_extreme)
    standard("02b-short-mirrored", "The mirror of 01 (prices rise, then fall) as a short: the same -20% dip; a sign slip shows at once.",
             [T(d[0], C, d[5], C, "short", 100, 100, 90)], bars(d[:6], [100, 110, 120, 110, 100, 90]), d[0], d[5], extra=intraday_extreme)

    t3 = [T(d[0], C, d[4], C, "long", 100, 100, 115), T(d[2], C, d[6], C, "long", 100, 120, 125)]
    def x3(exp, rows, days, trades, cap):
        one = [maxdd(equity(day_pnl(rows, [t]), cap), cap) for t in trades]
        exp["figures"]["max_dd"]["wrong_methods"] = dict(worst_single_trade_only=float(min(one)), sum_of_the_two_trades_own_drawdowns=float(sum(one)))
    standard("03-overlapping", "Two trades open at once: their open losses must add up on the same day.", t3,
             bars(d[:7], [100, 110, 120, 105, 115, 110, 125]), d[0], d[6], extra=x3)

    t4 = [T(d[0], "13:45:00", d[0], "19:00:00", "long", 100, 100, 95), T(d[2], "14:00:00", d[2], "18:00:00", "short", 100, 104, 101),
          T(d[3], "14:00:00", d[3], "18:00:00", "long", 100, 106, 112)]
    b4 = bars(d[:4], [102, 103, 106, 105], {0: (100, 103, 94), 1: (102, 104, 101), 2: (103, 107, 100), 3: (106, 113, 104)})
    def x4(exp, rows, days, trades, cap):
        # wrong: the trade is marked at its day's close first and the real exit only shows the next day
        e, eqs, carry = F(cap), [], F(0)
        for r in rows:
            e += carry; carry = F(0); t = [t for t in trades if t["ed"] == r[0]]
            mark = sum((sgn(x) * x["q"] * (r[4] - x["ep"]) for x in t), F(0))
            real = sum((sgn(x) * x["q"] * (x["xp"] - x["ep"]) for x in t), F(0))
            eqs.append(e + mark); carry = real
        exp["figures"]["max_dd"]["wrong_methods"] = dict(day_marked_at_close_though_the_trade_had_closed=float(maxdd(eqs, cap)))
    standard("04-within-one-day", "Every trade opens and closes inside one day: daily marking must change nothing; the day's close must not be used. The first trade loses, so the peak must start at the capital.",
             t4, b4, d[0], d[3], extra=x4)

    b5 = bars(d[:9], [80, 90, 100, 105, 94, 115, 120, 140, 160])
    s5, e5 = d[2], d[6]
    def x5(exp, rows, days, trades, cap):
        exp["figures"]["buy_hold_return"]["wrong_methods"] = dict(only_the_end_cut=0.5, only_the_start_cut=0.6)
        exp["figures"]["buy_hold_return"]["other_readings"] = dict(from_the_close_before_the_start=float(F(120, 90) - 1), from_the_first_tested_open=float(F(120, 90) - 1))
    standard("05-bars-past-the-end", "Bars run before the tested start and past the tested end: buy-and-hold and the Sharpe use the tested dates only. The trade enters and leaves away from the close.",
             [T(d[3], "14:30:00", d[5], "15:00:00", "long", 100, 95, 112)], bars(d[:9], [80, 90, 100, 105, 94, 115, 120, 140, 160], {3: (100, 106, 94)}), s5, e5, extra=x5)

    px = [100] * 28
    seq = {0: 98, 1: 99, 2: 97, 3: 101, 4: 102, 5: 99, 6: 98, 7: 101, 8: 103, 9: 100, 10: 110, 11: 110, 12: 121, 13: 121, 14: 133.1, 15: 133.1,
           16: 130, 17: 128, 18: 131, 19: 129, 20: 127, 21: 125, 22: 128, 23: 130, 24: 126, 25: 124, 26: 127, 27: 125}
    px = [seq[i] for i in range(28)]
    t6 = [T(d[9], C, d[15], C, "long", 100, 100, 133.1)]
    def x6(exp, rows, days, trades, cap):
        r = rets([F(str(v)) for v in exp["daily_equity"].values()], cap); S = exp["figures"]["sharpe"]
        S["wrong_methods"] = dict(only_first_entry_to_last_exit=sharpe(r[9:16]), exit_booked_first_entry_to_last_exit=sharpe([F(0)] * 6 + [F(331, 1000)]))
        S["other_readings"]["weekdays_with_no_bar_count_as_zero_days"] = sharpe(r + [F(0)])
    standard("06-flat-days", "Tested dates start 9 sessions before the only trade and end 12 after it: flat days are zero returns in the Sharpe.", t6, bars(d[:28], px), d[0], d[27], extra=x6)

    b7 = bars(d[:5], [100, 95, 105, 110, 110]); com = F(1)
    toml = 'commission = { value = 1.0, unit = "per_share" }\n'
    def ladder(exp, rows, days, trades, cap):
        f = exp["figures"]; o = {}
        for k in ("exit", "entry"): o["all_costs_on_the_" + k + "_day"] = k
        for n, k in o.items():
            p = day_pnl(rows, trades, com, k)
            f["max_dd"]["other_readings"][n] = float(maxdd(equity(p, cap), cap)); f["sharpe"]["other_readings"][n] = sharpe(rets(equity(p, cap), cap))
        f["max_dd"]["wrong_methods"] = dict(no_costs=float(maxdd(equity(day_pnl(rows, trades), cap), cap)))
        f["strategy_return"]["wrong_methods"] = dict(no_costs=0.1, one_side_only=0.09)
        f["cost_ladder_sharpe"] = {f"x{m}": dict(value=sharpe(rets(equity(day_pnl(rows, trades, F(str(m)) * com), cap), cap)), tolerance=ST,
                                   old_wrong=sharpe(rets(equity(booked_pnl(days, trades, F(str(m)) * com), cap), cap))) for m in (0, 1, 1.5, 2)}
    standard("07a-costs-per-side", "A commission of 1 per share per side on 100 shares: 100 off on the entry day and 100 off on the exit day.",
             [T(d[0], C, d[4], C, "long", 100, 100, 110)], b7, d[0], d[4], com=com, costs=toml, extra=ladder)
    def x7(exp, rows, days, trades, cap):
        f = exp["figures"]
        for n, k in (("half_on_entry_half_on_exit", "each side"), ("all_on_the_entry_day", "entry")):
            p = day_pnl(rows, trades, com, k)
            f["max_dd"]["other_readings"][n] = float(maxdd(equity(p, cap), cap)); f["sharpe"]["other_readings"][n] = sharpe(rets(equity(p, cap), cap))
        f["strategy_return"]["wrong_methods"] = dict(pnl_column_ignored=0.1)
    standard("07b-net-pnl-column", "No costs file; the trade list's own pnl column is net of 200 in costs. The total must follow the column; which day bears the 200 is not documented.",
             [T(d[0], C, d[4], C, "long", 100, 100, 110, 800)], b7, d[0], d[4], com=com, cost_at="exit", extra=x7, pnlcol=True)

    c8 = [100, 110, 105, 115, 91]
    def x8(exp, rows, days, trades, cap):
        f = exp["figures"]; f["trades"]["other_readings"] = dict(open_trade_counted=2); f["trades"]["note"] = "1 round trip closed inside the tested dates; 1 open, and the card should say so"
        f["open_at_end"] = dict(value=1, tolerance=0, unrealised_pnl=-1400.0, note="105 to 91 on 100 shares, in the last day's equity")
    standard("08a-open-no-exit", "The second trade is still open on the last tested day; its exit cells are blank. Its open loss belongs in every figure.",
             [T(d[0], C, d[1], C, "long", 100, 100, 110), T(d[2], C, None, None, "long", 100, 105, None)], bars(d[:5], c8), d[0], d[4], extra=x8)
    standard("08b-open-exit-after-end", "As 08a, but the file goes on and the trade closes at a profit after the tested end: nothing after the end may be read.",
             [T(d[0], C, d[1], C, "long", 100, 100, 110), T(d[2], C, d[6], C, "long", 100, 105, 130)], bars(d[:7], c8 + [100, 130]), d[0], d[4], extra=x8)

    # 09: no bars
    t9 = [T(d[0], C, d[3], C, "long", 100, 100, 110), T(d[5], C, d[8], C, "long", 100, 110, 104.5)]
    days = d[:10]; eq = equity(booked_pnl(days, t9), 10000); r9 = sharpe(rets(eq, 10000))
    exp = dict(id="09-no-bars", why="No bars and trades held over a day: the drawdown between trades is all that can be known, so it is labelled, and there is no Sharpe.",
               capital=10000, tested=dict(start=d[0], end=d[9], sessions=None), card_args=["--capital", "10000", "--trades", "trades.csv"],
               figures=dict(max_dd=dict(value=float(maxdd(eq, 10000)), tolerance=RT, old_wrong=float(maxdd(eq, 10000)), label_must_contain="closed trades only",
                                        note="the number does not change; the old card's fault is the missing label", tells_old_from_new=False),
                            sharpe=dict(value=None, reason_must_be_given=True, old_wrong=r9, tells_old_from_new=True, note="any number here is wrong; old_wrong assumes zeros on the 10 weekdays tested"),
                            strategy_return=dict(value=float(eq[-1] / 10000 - 1), tolerance=RT, old_wrong=float(eq[-1] / 10000 - 1), tells_old_from_new=False),
                            buy_hold_return=dict(value=None, note="needs the bars (documented)"), trades=dict(value=2, tolerance=0, old_wrong=2, tells_old_from_new=False)))
    write("09-no-bars", t9, None, dict(start=d[0], end=d[9], net=float(eq[-1] / 10000 - 1), trades=2), exp)

    # 10: combine
    L = sessions("2024-02-20", 68); ser = {}; oldser = {}; legs = {}
    def leg(name, base, moves, exits):
        px, cur = [], F(base); up = dict(zip(moves, (F(11, 10), F(9, 10)) * 2)); resets = {x + 1 for x in exits}
        for i in range(68):
            if i in resets: cur = F(base)
            if i in up: cur = cur * up[i]
            px.append(cur)
        rows = bars(L, [float(p) for p in px]); trades, e = [], F(10000)
        for m, x in zip(moves, exits):
            q = e / base; en = m - 1
            trades.append(T(L[en], C if L[en] >= "2024-03-11" else C0, L[x], C if L[x] >= "2024-03-11" else C0, "long", float(q), base, float(px[x])))
            e = q * px[x]
        x = standard("10-combine/" + name, f"Leg {name} of the combine pair; its own Sharpe is exactly 0.", trades, rows, L[0], L[-1])
        ser[name] = day_pnl(rows, trades); oldser[name] = booked_pnl(L, trades)
        legs[name] = x
    leg("a", 100, [10, 20, 35, 50], [12, 23, 38, 52])
    leg("b", 50, [10, 20, 40, 55], [13, 22, 43, 57])
    R = {k: rets(equity(v, 10000), 10000) for k, v in ser.items()}; Ro = {k: rets(equity(v, 10000), 10000) for k, v in oldser.items()}
    cap_ = lambda s: [x / 10000 for x in s]
    def mix(x, y):
        e, out = F(1), []
        for a, b in zip(x, y): e *= 1 + (a + b) / 2; out.append(e)
        return float(maxdd(out, 1))
    held = lambda q: float(maxdd([(a + b) / 2 for a, b in zip(equity(q["a"], 10000), equity(q["b"], 10000))], 10000))
    exp = dict(id="10-combine", why="Both rules make money and lose it on the same two days, but close on different days: booked at the exits they look unrelated.",
               legs=["a", "b"], shared_sessions=68, figures=dict(
        correlation=dict(value=corr(R["a"], R["b"]), tolerance=RT, old_wrong=corr(Ro["a"], Ro["b"]), tells_old_from_new=True,
             other_readings=dict(daily_pnl_over_starting_capital=corr(cap_(ser["a"]), cap_(ser["b"]))),
             old_wrong_daily_pnl_over_starting_capital=corr(cap_(oldser["a"]), cap_(oldser["b"]))),
        inverse_volatility_weights=dict(value=[0.5, 0.5], tolerance=RT, old_wrong=[0.5, 0.5], tells_old_from_new=False),
        combined_max_dd=dict(value=mix(R["a"], R["b"]), tolerance=RT, old_wrong=mix(Ro["a"], Ro["b"]), tells_old_from_new=True,
             note="weights 0.5 and 0.5, set again every day", other_readings=dict(weights_set_once_at_the_start=held(ser)))))
    dump(os.path.join(ROOT, "10-combine", "expected.json"), exp)


main()
