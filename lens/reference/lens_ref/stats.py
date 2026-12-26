"""The Python reference of the Lens statistics: what lens-block.pine computes, line for line.

Input is one run as the Pine engine sees it: per-bar state and the closed-trade list. Kit CI compares
PineTS's table numbers with `lens_stats()` to 1e-9.
Each function names the Pine function it mirrors; keep the operation order identical.
"""
from __future__ import annotations

import datetime as _dt
import math
from zoneinfo import ZoneInfo

EULER = 0.5772156649015329
BAR = 0.8
DAY_MS = 86400000


# ── lens_ncdf / lens_ninv ───────────────────────────────────────────────────────────────────
def ncdf(x: float) -> float:
    ax = abs(x)
    if ax < 3.0:
        term = x
        s = x
        for k in range(1, 201):
            term = term * x * x / (2.0 * k + 1.0)
            s = s + term
            if abs(term) < 1e-17 * abs(s):
                break
        return 0.5 + s * math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)
    t = ax
    for k in range(80, 0, -1):
        t = ax + k / t
    q = math.exp(-0.5 * ax * ax) / math.sqrt(2.0 * math.pi) / t
    return 1.0 - q if x > 0 else q


def ninv(p: float) -> float:
    if not 0.0 < p < 1.0:
        return math.nan
    plow = 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        x = (((((-7.784894002430293e-03 * q - 3.223964580411365e-01) * q - 2.400758277161838e+00) * q - 2.549732539343734e+00) * q + 4.374664141464968e+00) * q + 2.938163982698783e+00) / ((((7.784695709041462e-03 * q + 3.224671290700398e-01) * q + 2.445134137142996e+00) * q + 3.754408661907416e+00) * q + 1.0)
    elif p > 1.0 - plow:
        q = math.sqrt(-2.0 * math.log(1.0 - p))
        x = -(((((-7.784894002430293e-03 * q - 3.223964580411365e-01) * q - 2.400758277161838e+00) * q - 2.549732539343734e+00) * q + 4.374664141464968e+00) * q + 2.938163982698783e+00) / ((((7.784695709041462e-03 * q + 3.224671290700398e-01) * q + 2.445134137142996e+00) * q + 3.754408661907416e+00) * q + 1.0)
    else:
        q = p - 0.5
        r = q * q
        x = (((((-3.969683028665376e+01 * r + 2.209460984245205e+02) * r - 2.759285104469687e+02) * r + 1.383577518672690e+02) * r - 3.066479806614716e+01) * r + 2.506628277459239e+00) * q / (((((-5.447609879822406e+01 * r + 1.615858368580409e+02) * r - 1.556989798598866e+02) * r + 6.680131188771972e+01) * r - 1.328068155288572e+01) * r + 1.0)
    for _ in range(2):
        e = ncdf(x) - p
        u = e * math.sqrt(2.0 * math.pi) * math.exp(0.5 * x * x)
        x = x - u / (1.0 + x * u / 2.0)
    return x


# ── lens_moments / lens_bench / lens_psr / lens_dsr ────────────────────────────────────────
def moments(a: list[float]):
    n = len(a)
    m, sd, sk, ku = 0.0, math.nan, 0.0, 0.0
    if n > 0:
        s = 0.0
        for v in a:
            s = s + v
        m = s / n
        m2 = m3 = m4 = 0.0
        for v in a:
            d = v - m
            m2 = m2 + d * d
            m3 = m3 + d * d * d
            m4 = m4 + d * d * d * d
        if n > 1:
            sd = math.sqrt(m2 / (n - 1))
        p2, p3, p4 = m2 / n, m3 / n, m4 / n
        if n >= 3 and p2 > 0:
            sk = p3 / math.pow(p2, 1.5)
        if n >= 4 and p2 > 0:
            ku = p4 / (p2 * p2) - 3.0
    return n, m, sd, sk, ku


def bench(nt: float, sr: float, n: int) -> float:
    b = 0.0
    if nt > 1:
        v = (1.0 + 0.5 * sr * sr) / n
        a1 = (1.0 - EULER) * ninv(1.0 - 1.0 / nt)
        a2 = EULER * ninv(1.0 - 1.0 / (nt * math.e))
        b = max(0.0, math.sqrt(v) * (a1 + a2))
    return b


def psr(sr: float, n: int, sk: float, ku: float, b: float) -> float:
    den = 1.0 - sk * sr + ((ku + 2.0) / 4.0) * sr * sr
    sd = max(den, 1e-9)
    return ncdf((sr - b) * math.sqrt((n - 1) / sd))


def dsr(sr: float, n: int, sk: float, ku: float, nt: float) -> float:
    return psr(sr, n, sk, ku, bench(nt, sr, n))


# ── lens_daykey ─────────────────────────────────────────────────────────────────────────────
def daykey(t_ms: int, bmin: int, tz: str) -> int:
    loc = _dt.datetime.fromtimestamp(t_ms / 1000, tz=ZoneInfo(tz))
    lm = loc.hour * 60 + loc.minute
    d = math.floor(int(_dt.datetime(loc.year, loc.month, loc.day, tzinfo=_dt.timezone.utc).timestamp() * 1000) / 86400000.0)
    return d - 1 if lm < bmin else d


def parse_boundary(s: str) -> tuple[bool, int]:
    ok = len(s) == 5 and s[2] == ":" and s[:2].isdigit() and s[3:].isdigit()
    return ok, (int(s[:2]) * 60 + int(s[3:]) if ok else 0)


# ── erase row and noise tags ────────────────────────────────────────────────────────────────
def erase(rets: list[float], nused: float) -> dict:
    n, m, sd, sk, ku = moments(rets)
    sr = m / sd if n > 1 and sd > 0 else math.nan
    if n < 10 or math.isnan(sr):
        return {"state": "under_10"}
    if n < 30:
        return {"state": "too_few"}
    if dsr(sr, n, sk, ku, nused) < BAR:
        return {"state": "already_below"}
    if dsr(sr, n, sk, ku, 10000) >= BAR:
        tries = None
    else:
        lo, hi = 1, 10000
        while hi - lo > 1:
            mid = math.floor((lo + hi) / 2.0)
            if dsr(sr, n, sk, ku, mid) < BAR:
                hi = mid
            else:
                lo = mid
        tries = hi
    clo, chi = 0.0, m
    for _ in range(100):
        cm = (clo + chi) / 2.0
        if dsr((m - cm) / sd, n, sk, ku, nused) < BAR:
            chi = cm
        else:
            clo = cm
    cost = (clo + chi) / 2.0
    srt = sorted(rets, reverse=True)
    s1 = s2 = s3 = s4 = 0.0
    for v in srt:
        s1 += v
        s2 += v * v
        s3 += v * v * v
        s4 += v * v * v * v
    kfound, k = -1, 0
    while kfound < 0 and n - k - 1 >= 10:
        v = srt[k]
        s1 -= v
        s2 -= v * v
        s3 -= v * v * v
        s4 -= v * v * v * v
        k += 1
        nk = n - k
        mk = s1 / nk
        c2 = s2 / nk - mk * mk
        c3 = s3 / nk - 3.0 * mk * s2 / nk + 2.0 * mk * mk * mk
        c4 = s4 / nk - 4.0 * mk * s3 / nk + 6.0 * mk * mk * s2 / nk - 3.0 * mk * mk * mk * mk
        if c2 > 0:
            sdk = math.sqrt(c2 * nk / (nk - 1))
            skk = c3 / math.pow(c2, 1.5)
            kuk = c4 / (c2 * c2) - 3.0
            if dsr(mk / sdk, nk, skk, kuk, nused) < BAR:
                kfound = k
    return {"state": "ok", "tries": tries, "cost": cost, "cost_bp": cost * 10000.0,
            "trades": kfound if kfound > 0 else None}


def noise(rets: list[float]) -> dict | None:
    n = len(rets)
    if n < 10:
        return None
    bw, be, bp = [], [], []
    x = 20261109
    for _ in range(1000):
        wins, total, sw, nw, sl, nl = 0, 0.0, 0.0, 0, 0.0, 0
        for _ in range(n):
            x = (x * 48271) % 2147483647
            v = rets[math.floor((x - 1) / 2147483646.0 * n)]
            total += v
            if v > 0:
                wins += 1
                sw += v
                nw += 1
            elif v < 0:
                sl += v
                nl += 1
        bw.append(wins / (n * 1.0))
        be.append(total / n)
        if nw > 0 and nl > 0:
            bp.append((sw / nw) / (abs(sl) / nl))
    w0 = sum(1 for v in rets if v > 0)
    wins_v = [v for v in rets if v > 0]
    loss_v = [v for v in rets if v < 0]
    sw0 = 0.0
    for v in wins_v:
        sw0 += v
    sl0 = 0.0
    for v in loss_v:
        sl0 += v
    _, m, _, _, _ = moments(rets)
    vals = {"win_rate": w0 / n, "expectancy": m,
            "payoff": (sw0 / len(wins_v)) / (abs(sl0) / len(loss_v)) if wins_v and loss_v else math.nan}
    out = {}
    for name, arr in (("win_rate", bw), ("expectancy", be), ("payoff", bp)):
        val = vals[name]
        if not arr or math.isnan(val):
            continue
        arr = sorted(arr)
        mm = len(arr)
        lo, hi = arr[math.floor(0.05 * mm)], arr[math.ceil(0.95 * mm) - 1]
        out[name] = {"value": val, "lo": lo, "hi": hi, "noisy": (hi - lo) / 2.0 > 0.5 * abs(val)}
    return out


# ── the whole table ─────────────────────────────────────────────────────────────────────────
def lens_stats(run: dict) -> dict:
    """run: {initial_capital, pointvalue, first_index, trimmed_profit, trimmed_before_seal, bars: [{time, high, low, close, equity,
    position_size, levels: [[stop, target], ...]?, conds: {name: bool}?}], trades: [{entry_time, exit_time,
    entry_price, size, profit, commission, exit_bar}], settings: {seal_date, seal_to, seal_open, tries_declared,
    prop: {dd, trailing, lock, boundary, tz, min_days}?}}"""
    st = run.get("settings", {})
    seal, seal_to, seal_open = st.get("seal_date", 0), st.get("seal_to", 0), st.get("seal_open", False)
    seal_on = seal > 0 and not seal_open
    ic, pv = run["initial_capital"], run.get("pointvalue", 1.0)
    prop = st.get("prop") or {}
    p_dd = prop.get("dd", 0.0)
    b_typed, bmin = parse_boundary(prop.get("boundary", ""))
    tz = prop.get("tz", "UTC") if b_typed else "UTC"
    nbars = inpos = rn = bn = 0
    rmean = rm2 = bmean = bm2 = 0.0
    dd = ddp = bh_ddp = 0.0
    peak = c0 = cpeak = ppeak = eq_prev = c_prev = eq_last = math.nan
    t0 = t1 = 0
    breached, breach_time, breach_level = False, 0, math.nan
    prev_day = days = last_trade_day = 0
    amb = 0
    fires = {}
    settled = False
    exits_by_bar: dict[int, list[dict]] = {}
    for tr in run["trades"]:
        exits_by_bar.setdefault(tr["exit_bar"], []).append(tr)
    bars = run["bars"]
    for i, b in enumerate(bars):
        in_window = not (seal_on and b["time"] >= seal)
        new_closed = len(exits_by_bar.get(i, []))
        hit = False
        if i > 0:
            for s, t in bars[i - 1].get("levels") or []:
                if s is not None and t is not None and b["low"] <= min(s, t) and b["high"] >= max(s, t):
                    hit = True
        if in_window and hit and new_closed > 0:
            amb += new_closed
        for name, val in (b.get("conds") or {}).items():
            fires.setdefault(name, 0)
            if in_window and val:
                fires[name] += 1
        if not in_window:
            if nbars and not settled:  # the seal's closing order fills, and pays its commission, after the window's last bar was read
                eq_last, settled = b["equity"], b["position_size"] == 0
                for tr in run["trades"]:  # an order that still filled on or after the seal belongs to the hold-out
                    if tr["exit_bar"] <= i and tr["entry_time"] >= seal:
                        eq_last -= tr["profit"]
            continue
        eq, sz = b["equity"], b["position_size"]
        eq_lo = eq + sz * (b["low"] - b["close"] if sz > 0 else b["high"] - b["close"]) * pv
        eq_hi = eq + sz * (b["high"] - b["close"] if sz > 0 else b["low"] - b["close"]) * pv
        nbars += 1
        if sz != 0:
            inpos += 1
        if nbars == 1:
            t0, peak, c0, cpeak, ppeak = b["time"], ic, b["close"], b["close"], ic
            prev_day = daykey(b["time"], bmin, tz)
        else:
            r = eq / eq_prev - 1.0
            rn += 1
            dr = r - rmean
            rmean += dr / rn
            rm2 += dr * (r - rmean)
            br = b["close"] / c_prev - 1.0
            bn += 1
            db = br - bmean
            bmean += db / bn
            bm2 += db * (br - bmean)
        t1 = b["time"]
        dd = max(dd, peak - eq_lo)
        ddp = max(ddp, (peak - eq_lo) / peak)
        peak = max(peak, eq)
        bh_ddp = max(bh_ddp, (cpeak - b["low"]) / cpeak)
        cpeak = max(cpeak, b["close"])
        if p_dd > 0:
            dk = daykey(b["time"], bmin, tz)
            if dk != prev_day:
                if prop.get("trailing", "eod") == "eod" and not math.isnan(eq_prev):
                    ppeak = max(ppeak, eq_prev)
                prev_day = dk
            thr = ppeak - p_dd
            if prop.get("lock", 0.0) > 0:
                thr = min(thr, prop["lock"])
            if not breached and eq_lo < thr:
                breached, breach_time, breach_level = True, b["time"], thr
            if prop.get("trailing", "eod") == "intraday":
                ppeak = max(ppeak, eq_hi)
            if new_closed > 0:
                tk = daykey(exits_by_bar[i][-1]["exit_time"], bmin, tz)
                if days == 0 or tk != last_trade_day:
                    days += 1
                    last_trade_day = tk
        eq_prev, c_prev, eq_last = eq, b["close"], eq
    # closed trades, in exit order
    rets, oos = [], []
    comm = is_net = oos_net = cdd = cddp = 0.0
    first_index = run.get("first_index", 0)  # trades TradingView trimmed: counted, their details gone
    ntr = (run.get("trimmed_before_seal", first_index) if seal_on else first_index) + len(run["trades"])
    cpk = ceq = ic + run.get("trimmed_profit", 0.0)
    for tr in run["trades"]:
        et, pr = tr["entry_time"], tr["profit"]
        rr = pr / (tr["entry_price"] * abs(tr["size"]) * pv)
        if not (seal > 0 and et >= seal):
            rets.append(rr)
            is_net += pr
        elif not seal_open:
            ntr -= 1
        if not (seal > 0 and et >= seal) or seal_open:
            comm += tr.get("commission", 0.0)
            ceq += pr
            cdd = max(cdd, cpk - ceq)
            cddp = max(cddp, (cpk - ceq) / cpk)
            cpk = max(cpk, ceq)
        if seal > 0 and et >= seal and (seal_to == 0 or et < seal_to) and seal_open:
            oos.append(rr)
            oos_net += pr
    n, m, sd, sk, ku = moments(rets)
    sr = m / sd if n > 1 and sd > 0 else math.nan
    years = (t1 - t0) / (365.25 * 86400000.0)
    bpy = rn / years if years > 0 else math.nan
    tries = st.get("tries_declared", 0)
    nused = tries if tries >= 1 else 1
    out = {
        "trades": ntr, "net": eq_last - ic, "commission": comm, "commission_zero": comm == 0,
        "dd_bar": dd, "dd_bar_pct": ddp, "dd_closed": cdd, "dd_closed_pct": cddp, "dd_lead": "bar" if dd >= cdd else "closed",
        "cagr": math.pow(eq_last / ic, 1.0 / years) - 1.0 if years > 0 else math.nan,
        "exposure": inpos / (nbars * 1.0) if nbars else math.nan,
        "sharpe": rmean / math.sqrt(rm2 / (rn - 1)) * math.sqrt(bpy) if rn > 1 and rm2 > 0 else math.nan,
        "bh_dd_pct": bh_ddp,
        "bh_sharpe": bmean / math.sqrt(bm2 / (bn - 1)) * math.sqrt(bpy) if bn > 1 and bm2 > 0 else math.nan,
        "trimmed": first_index > 0,
        "refuse_split": first_index > 0 and seal > 0,
        "is_net": is_net, "is_trades": len(rets), "oos_net": oos_net if seal_open else None,
        "oos_trades": len(oos) if seal_open else None,
        "dsr": None if n < 30 or math.isnan(sr) else {
            1: dsr(sr, n, sk, ku, 1), 10: dsr(sr, n, sk, ku, 10), 100: dsr(sr, n, sk, ku, 100),
            **({tries: dsr(sr, n, sk, ku, tries)} if tries >= 1 else {})},
        "erase": erase(rets, nused),
        "noise": noise(rets),
        "amb": amb, "amb_share": amb / (ntr * 1.0) if ntr else math.nan,
        "fires": fires,
        "prop": None if p_dd <= 0 else {
            "breached": breached, "breach_time": breach_time if breached else None,
            "breach_level": breach_level if breached else None, "days": days,
            "eligible": days >= prop.get("min_days", 0),
            "boundary_text": f"day boundary: {prop['boundary']} {tz}" if b_typed else "day boundary: 00:00 UTC (not typed)"},
    }
    return out


# ── fill sensitivity (mirrors the Pine row) ─────────────────────────────────────────
def fill_sensitivity(plan_premium: bool, first_net: float, first_dd: float, net: float, dd: float) -> dict:
    if not plan_premium:
        return {"state": "not_checked", "text": "fill sensitivity: needs Premium (Bar detalization)"}
    if first_net == 0 and first_dd == 0:
        return {"state": "run_1_of_2"}
    return {"state": "both_runs", "net": (first_net, net, net - first_net), "dd": (first_dd, dd, dd - first_dd)}
