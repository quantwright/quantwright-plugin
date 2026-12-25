# SPDX-License-Identifier: MIT
"""Method 2. Reads only the files a card would read (trades, bars, results, costs) and works every figure out another way:
a cash account valued at the close (not a sum of daily P&L), floats (not fractions), drawdown over all pairs of days
(not a running peak), the statistics module (not hand-written sums). Then checks every number in expected.json,
and fails if one of them has no second working. Shares no code with build.py. Standard library only."""
import csv, json, math, os, statistics as st, sys, tomllib
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rd = lambda p: list(csv.DictReader(open(p, newline="")))


def load(d):
    b = rd(d + "/bars.csv") if os.path.exists(d + "/bars.csv") else []
    for r in b:
        for k in ("open", "high", "low", "close"): r[k] = float(r[k])
        assert r["low"] <= min(r["open"], r["close"]) and r["high"] >= max(r["open"], r["close"]), (d, r)
    fee = tomllib.load(open(d + "/costs.toml", "rb"))["commission"]["value"] if os.path.exists(d + "/costs.toml") else 0.0
    t = rd(d + "/trades.csv"); by = {r["session_date"]: r for r in b}
    for x in t:
        x["d0"], x["d1"] = x["entry_ts"][:10], x["exit_ts"][:10] or "9999-12-31"
        x["pos"] = float(x["qty"]) * (1 if x["side"] == "long" else -1)
        x["p0"], x["p1"] = float(x["entry_price"]), float(x["exit_price"] or "nan")
        for dd, p in ((x["d0"], x["p0"]), (x["d1"], x["p1"])):      # every fill lies inside its day's bar
            if dd in by: assert by[dd]["low"] <= p <= by[dd]["high"], (d, dd, p)
        x["gross"] = x["pos"] * (x["p1"] - x["p0"])
        x["cost"] = x["gross"] - float(x["pnl"]) if x.get("pnl") else 2 * fee * float(x["qty"])
    return b, t, json.load(open(d + "/results.json"))


def account(b, t, cap, split=(0.5, 0.5), scale=1.0):
    out = []
    for r in b:
        day = r["session_date"]; cash, pos = float(cap), 0.0
        for x in t:
            if x["d0"] <= day: cash -= x["pos"] * x["p0"] + split[0] * scale * x["cost"]; pos += x["pos"]
            if x["d1"] <= day: cash += x["pos"] * x["p1"] - split[1] * scale * x["cost"]; pos -= x["pos"]
        out.append(cash + pos * r["close"])
    return out


booked = lambda days, t, cap, scale=1.0: [cap + sum(x["gross"] - scale * x["cost"] for x in t if x["d1"] <= d) for d in days]
steps = lambda e, cap: [b / a - 1 for a, b in zip([cap] + e[:-1], e)]
dd = lambda e: min([e[j] / e[i] - 1 for i in range(len(e)) for j in range(i, len(e))])
def sh(r, year=252, sd=st.stdev):
    return None if len(r) < 2 or sd(r) == 0 else st.fmean(r) / sd(r) * math.sqrt(year)


def figures(d, e):
    b, t, res = load(d); cap = e["capital"]; f = {}; s, z = res["start"], res["end"]
    w = [r for r in b if s <= r["session_date"] <= z]; days = [r["session_date"] for r in w]
    split = (0.0, 1.0) if "pnl" in t[0] else (0.5, 0.5)
    q = account(w, t, cap, split); r = steps(q, cap); C = [x["close"] for x in w]
    alld = [x["session_date"] for x in b]; oa, ot = booked(alld, t, cap), booked(days, t, cap)
    def put(k, v): f[k] = v
    for day, v in zip(days, q): put("daily_equity/" + day, v)
    put("max_dd/value", dd([cap] + q)); put("max_dd/old_wrong", dd([cap] + oa))
    put("max_dd/other_readings/peak_starts_at_first_close_not_at_capital", dd(q))
    # the position held into the day, at its worst price; exits are at closes in the fixtures that carry this figure
    low = []
    for i, x in enumerate(w):
        p = sum(y["pos"] for y in t if y["d0"] < x["session_date"] <= y["d1"])
        cash = q[i - 1] - p * w[i - 1]["close"] if i else cap
        low.append(cash + p * (x["low"] if p > 0 else x["high"]))
    put("max_dd/other_readings/trough_at_the_days_worst_price", min([dd([cap] + q)] + [low[i] / max([cap] + q[:i]) - 1 for i in range(len(w))]))
    alone = [dd([cap] + account(w, [x], cap)) for x in t]
    put("max_dd/wrong_methods/worst_single_trade_only", min(alone)); put("max_dd/wrong_methods/sum_of_the_two_trades_own_drawdowns", sum(alone))
    # each day: what had really been banked before today, plus today's trade marked at the close
    late = [cap + sum(y["gross"] for y in t if y["d1"] < x["session_date"]) + sum(y["pos"] * (x["close"] - y["p0"]) for y in t if y["d0"] == x["session_date"]) for x in w]
    put("max_dd/wrong_methods/day_marked_at_close_though_the_trade_had_closed", dd([cap] + late))
    S = "sharpe/"
    put(S + "value", sh(r)); put(S + "old_wrong", sh(steps(ot, cap))); put(S + "old_wrong_over_every_bar_in_the_file", sh(steps(oa, cap)))
    put(S + "other_readings/daily_pnl_over_starting_capital", sh([(y - x) / cap for x, y in zip([cap] + q[:-1], q)]))
    put(S + "other_readings/first_tested_day_gives_no_return", sh([y / x - 1 for x, y in zip(q, q[1:])]))
    put(S + "other_readings/log_returns", sh([math.log(y / x) for x, y in zip([cap] + q[:-1], q)]))
    put(S + "other_readings/weekdays_with_no_bar_count_as_zero_days", sh(r + [0.0]))
    put(S + "wrong_readings/population_deviation", sh(r, sd=st.pstdev)); put(S + "wrong_readings/root_365", sh(r, 365))
    put(S + "wrong_readings/flat_days_left_out", sh([x for x, y in zip(r, days) if any(a["d0"] <= y <= a["d1"] for a in t)]))
    a, zz = min(x["d0"] for x in t), max(x["d1"] for x in t)
    span = [i for i, y in enumerate(days) if a <= y <= zz]
    put(S + "wrong_methods/only_first_entry_to_last_exit", sh([r[i] for i in span]))
    put(S + "wrong_methods/exit_booked_first_entry_to_last_exit", sh([steps(ot, cap)[i] for i in span]))
    put("strategy_return/value", q[-1] / cap - 1); put("strategy_return/old_wrong", oa[-1] / cap - 1)
    gross = account(w, t, cap, scale=0.0)
    for k in ("strategy_return/wrong_methods/no_costs", "strategy_return/wrong_methods/pnl_column_ignored"): put(k, gross[-1] / cap - 1)
    put("strategy_return/wrong_methods/one_side_only", account(w, t, cap, (0.5, 0.0))[-1] / cap - 1)
    put("max_dd/wrong_methods/no_costs", dd([cap] + gross))
    for n, sp in (("all_costs_on_the_exit_day", (0, 1)), ("all_costs_on_the_entry_day", (1, 0)), ("all_on_the_entry_day", (1, 0)), ("half_on_entry_half_on_exit", (.5, .5))):
        v = account(w, t, cap, sp); put("max_dd/other_readings/" + n, dd([cap] + v)); put(S + "other_readings/" + n, sh(steps(v, cap)))
    for m in (0, 1, 1.5, 2):
        put(f"cost_ladder_sharpe/x{m}/value", sh(steps(account(w, t, cap, scale=m), cap))); put(f"cost_ladder_sharpe/x{m}/old_wrong", sh(steps(booked(days, t, cap, m), cap)))
    B = "buy_hold_return/"; A = [x["close"] for x in b]; i0 = alld.index(days[0])
    put(B + "value", C[-1] / C[0] - 1); put(B + "old_wrong", A[-1] / A[0] - 1)
    put(B + "wrong_methods/only_the_end_cut", C[-1] / A[0] - 1); put(B + "wrong_methods/only_the_start_cut", A[-1] / C[0] - 1)
    if i0: put(B + "other_readings/from_the_close_before_the_start", C[-1] / A[i0 - 1] - 1)
    put(B + "other_readings/from_the_first_tested_open", C[-1] / w[0]["open"] - 1)
    done = sum(x["d1"] <= z for x in t)
    put("trades/value", done); put("trades/old_wrong", len(t)); put("trades/other_readings/open_trade_counted", len(t))
    put("open_at_end/value", len(t) - done); put("open_at_end/unrealised_pnl", sum(x["pos"] * (C[-1] - x["p0"]) for x in t if x["d1"] > z))
    assert abs(res["net"] - f["strategy_return/value"]) < 1e-12 and abs(res["hold"] - f[B + "value"]) < 1e-12 and res["trades"] == done, d
    assert e["tested"]["sessions"] == len(days)
    return f, q, ot


def leaves(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if k not in ("tolerance", "note", "tells_old_from_new", "label_must_contain", "reason_must_be_given"): yield from leaves(v, p + "/" + k if p else k)
    elif isinstance(o, list):
        for i, v in enumerate(o): yield from leaves(v, f"{p}/{i}")
    else: yield p, o


def compare(name, e, f):
    n = 0
    for k, v in list(leaves(e["figures"])) + [("daily_equity/" + k, v) for k, v in e.get("daily_equity", {}).items()]:
        if v is None and k in ("sharpe/value", "buy_hold_return/value") and "bars.csv" not in e["card_args"]: continue
        assert k in f, f"{name}: no second working for {k}"
        assert (v is None and f[k] is None) or abs(v - f[k]) <= 1e-9 * max(1, abs(v)), f"{name} {k}: {v} against {f[k]}"
        n += 1
    for k, g in e["figures"].items():            # old and new must be told apart wherever the file says so
        if g.get("tells_old_from_new") and not isinstance(g["value"], list) and g["value"] is not None and g["old_wrong"] is not None:
            assert abs(g["old_wrong"] - g["value"]) > 10 * g["tolerance"], (name, k)
    print(f"{name:26s} {n:4d} numbers agree"); return n


total = 0; keep = {}
for d in sorted(os.listdir(ROOT)):
    for sub in (["", "/a", "/b"] if d == "10-combine" else [""]):
        p = f"{ROOT}/{d}{sub}"
        if not os.path.exists(p + "/expected.json"): continue
        e = json.load(open(p + "/expected.json"))
        if d == "10-combine" and not sub: continue
        if d == "09-no-bars":
            t = rd(p + "/trades.csv"); cap = 10000; pl = [(float(x["exit_price"]) - float(x["entry_price"])) * float(x["qty"]) for x in t]
            q = [cap, cap + pl[0], cap + sum(pl)]; day = [0.0] * 8 + [q[1] / q[0] - 1, q[2] / q[1] - 1]
            f = {"max_dd/value": dd(q), "max_dd/old_wrong": dd(q), "sharpe/old_wrong": sh(day), "strategy_return/value": q[2] / cap - 1,
                 "strategy_return/old_wrong": q[2] / cap - 1, "trades/value": 2, "trades/old_wrong": 2}
        else:
            f, q, ot = figures(p, e); keep[d + sub] = (q, ot)
        total += compare(d + sub, e, f)
(qa, oa), (qb, ob) = keep["10-combine/a"], keep["10-combine/b"]; cap = 10000
pl = lambda q: [(y - x) / cap for x, y in zip([cap] + q[:-1], q)]
def mix(x, y):
    logs = [math.log1p((a + b) / 2) for a, b in zip(x, y)]
    return dd([1.0] + [math.exp(sum(logs[:i + 1])) for i in range(len(logs))])
ra, rb, sa, sb = steps(qa, cap), steps(qb, cap), steps(oa, cap), steps(ob, cap); ia, ib = 1 / st.stdev(ra), 1 / st.stdev(rb)
ja, jb = 1 / st.stdev(sa), 1 / st.stdev(sb)
f = {"correlation/value": st.correlation(ra, rb), "correlation/old_wrong": st.correlation(sa, sb),
     "correlation/other_readings/daily_pnl_over_starting_capital": st.correlation(pl(qa), pl(qb)),
     "correlation/old_wrong_daily_pnl_over_starting_capital": st.correlation(pl(oa), pl(ob)),
     "inverse_volatility_weights/value/0": ia / (ia + ib), "inverse_volatility_weights/value/1": ib / (ia + ib),
     "inverse_volatility_weights/old_wrong/0": ja / (ja + jb), "inverse_volatility_weights/old_wrong/1": jb / (ja + jb),
     "combined_max_dd/value": mix(ra, rb), "combined_max_dd/old_wrong": mix(sa, sb),
     "combined_max_dd/other_readings/weights_set_once_at_the_start": dd([cap] + [(a + b) / 2 for a, b in zip(qa, qb)])}
e = json.load(open(f"{ROOT}/10-combine/expected.json")); e["card_args"] = ["bars.csv"]; total += compare("10-combine", e, f)

# Closed forms and hand literals, typed in from FIXTURES.md, not computed from the files
g = lambda i, k: json.load(open(f"{ROOT}/{i}/expected.json"))["figures"][k]["value"]
one = lambda k, n: math.sqrt(252 * k * (n - 1) / (n * (n - k)))   # k equal gains in n days, the rest zero
hand = [("06-flat-days", "sharpe", 5.4), ("06-flat-days", "sharpe", one(3, 28)), ("01-long-deep-dip", "max_dd", 8000 / 10000 - 1),
        ("02a-short-same-bars", "max_dd", 9000 / 12000 - 1), ("02b-short-mirrored", "max_dd", -.2), ("03-overlapping", "max_dd", 9000 / 12000 - 1),
        ("04-within-one-day", "max_dd", -.05), ("05-bars-past-the-end", "max_dd", 9900 / 11000 - 1), ("05-bars-past-the-end", "buy_hold_return", .2),
        ("07a-costs-per-side", "max_dd", 9400 / 10000 - 1), ("07b-net-pnl-column", "max_dd", -.05), ("08a-open-no-exit", "max_dd", 9600 / 12000 - 1),
        ("08a-open-no-exit", "strategy_return", -.04), ("08b-open-exit-after-end", "max_dd", -.2), ("09-no-bars", "max_dd", 10450 / 11000 - 1),
        ("10-combine", "correlation", .5), ("10-combine", "combined_max_dd", .98505618750 / 1.1 - 1)]
for i, k, v in hand: assert abs(g(i, k) - v) < 1e-9, (i, k, g(i, k), v)
S1 = (1 / 8 / 6) / math.sqrt(((2 / 100 + 2 / 81 + 1 / 64) - (1 / 8) ** 2 / 6) / 5) * math.sqrt(252)
assert abs(g("01-long-deep-dip", "sharpe") - S1) < 1e-9
print(f"{total} numbers worked out twice and equal; {len(hand) + 1} also equal to a hand value")
