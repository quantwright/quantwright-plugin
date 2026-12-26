# SPDX-License-Identifier: MIT
"""The forward court's kernel: "Does it hold up?" and "Trades still needed". The numbers 4.1 to 4.9 here
are the sections of the court's specification, which is not in this repository.

One e-value method everywhere: the one-sided normal-mixture e-value on weekly blocks with Delyon's weighted variance
(section 4.4). `lib/core/court.ts` in the app is the same maths, checked against `vectors/court/*.json` to 1e-9.

- 4.1 units: x is net R per trade (every trade has a stop) or standard units (net return / the backtest's per-trade sd).
  The caller converts; everything here is in that one unit.
- 4.2 blocks: a trade belongs to the ISO week of its exit session; Y = sum of x, K = trade count, non-empty weeks only.
  Weeks are summed into the freeze's b-week blocks (b = 1 on older freezes).
- 4.3 frozen statistics, 4.4 the three one-sided tests, 4.5 the matched baseline's deterministic parts, 4.6 the four
  states, 4.7 trades still needed and the /check calculator, 4.9 the served row.

Pure arithmetic (math and hashlib only), so another language can reproduce every value.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import math

from . import stats
from .util import Refused

LN40 = math.log(40.0)                       # Ville threshold: alpha 0.025 per test
LN20 = math.log(20.0)                       # rho is tuned with the alpha 0.05 constants, as simulated (4.3)
Z95 = 1.644853626951472                     # Phi^-1(0.95)
Z80 = 0.8416212335729143                    # Phi^-1(0.80)
RHO_DEN = 2 * LN20 + math.log(1 + 2 * LN20)
LN_SQRT_2PI = 0.5 * math.log(2 * math.pi)
MIN_TRADES = 30
MIN_WEEKS = 5
Z_END = {50: -0.25, 80: 0.50, 90: 0.90}
Z_MID = {50: -0.90, 80: -0.50, 90: -0.30}
TN_CAP = 10 ** 7
BASELINE_DRAWS = 100
BASELINE_MIN = 20
GENESIS = "0" * 64

STATES = ("cant_reach", "holding_up", "looks_like_luck", "too_early")
ROW_FIELDS = ("freeze_id", "settle_date", "state", "qualifier", "n", "n_more", "prev_hash", "row_hash")

REFUSE_NO_TRADES = "Freeze refused: the backtest has no trades."
REFUSE_SPREAD = "Freeze refused: the backtest has no spread, so there is nothing to test."
REFUSE_UNPRICED = "Freeze refused: a trade is unpriced."
REFUSE_BASELINE = "Freeze refused: no backtest trade has a matched baseline."

# "can't judge", with the reason as a machine code: the codes and lines of the app's
# lib/core/cannotJudge.ts (copied; tests/k4l/fixtures/app-cannot-judge.json holds the app's own outputs and its sha).
CANNOT_JUDGE_CODES = ("too_few_trades", "trial_count_incomplete", "leak_suspected", "spec_ambiguous", "period_memorised")
CANNOT_JUDGE_TEXT = {
    "too_few_trades": "Can't judge: too few trades to tell this result from luck.",
    "trial_count_incomplete": "Can't judge: the count of tries may have missed runs, so no grade is given.",
    "leak_suspected": "Can't judge: the code reads data from the future (look-ahead).",
    "spec_ambiguous": "Can't judge: the rules can be read more than one way, so we can't say which one ran.",
    "period_memorised": "Can't judge: the AI that wrote this code may already know how this period went.",
}
_FROM_WITHHELD = {"few_trades": "too_few_trades", "trial_count_incomplete": "trial_count_incomplete"}


def cannot_judge_of(grade_withheld: str | None = None, leak: bool = False, codes=()) -> list[dict]:
    """The app's cannotJudgeOf: every reason, each once, in the order of CANNOT_JUDGE_CODES; [] when it can be judged."""
    found = set()
    if grade_withheld:
        found.add(_FROM_WITHHELD[grade_withheld])
    if leak:
        found.add("leak_suspected")
    found |= {c for c in codes if isinstance(c, str) and c in CANNOT_JUDGE_CODES}
    return [{"code": c, "text": CANNOT_JUDGE_TEXT[c]} for c in CANNOT_JUDGE_CODES if c in found]


# ---------- kernel (4.4) ----------

def _cf_tail(x: float) -> float:
    """R(x) = Q(x) / phi(x) = 1/(x + 1/(x + 2/(x + 3/(x + ...)))), 100 terms from the bottom; used for |u| > 2."""
    t = x
    for k in range(100, 0, -1):
        t = x + k / t
    return 1.0 / t


def ln_phi(u: float) -> float:
    """ln of the standard normal CDF, stable far into the left tail: for u < -2 the continued fraction (4.4)."""
    if u < -2.0:
        x = -u
        return -x * x / 2 - LN_SQRT_2PI + math.log(_cf_tail(x))
    if u <= 2.0:
        s = term = u                        # Marsaglia: Phi(u) = 1/2 + phi(u) * sum u^(2k+1) / (2k+1)!!
        k = 0
        while True:
            k += 1
            term = term * u * u / (2 * k + 1)
            nxt = s + term
            if nxt == s:
                break
            s = nxt
        return math.log(0.5 + math.exp(-u * u / 2 - LN_SQRT_2PI) * s)
    return math.log1p(-math.exp(-u * u / 2 - LN_SQRT_2PI) * _cf_tail(u))


def log_mix(s: float, v: float, rho: float) -> float:
    """logE = ln 2 + 1/2 ln(rho/(v+rho)) + s^2/(2(v+rho)) + ln Phi(s/sqrt(v+rho))."""
    vr = v + rho
    return math.log(2.0) + 0.5 * math.log(rho / vr) + s * s / (2 * vr) + ln_phi(s / math.sqrt(vr))


def rho_for(v_star: float) -> float:
    return v_star / RHO_DEN


def rho(delta: float, s2: float) -> float:
    """rho(Delta, s2) = v*/(2 ln 20 + ln(1 + 2 ln 20)), v* = (z.95 + z.80)^2 s2^2 / Delta^2."""
    return rho_for((Z95 + Z80) ** 2 * s2 * s2 / (delta * delta))


def e_n(n_eff: float) -> float:
    """E_N: the expected maximum of N_eff normals, `expectedMaxSharpe` with V = 1 (0 at N_eff <= 1)."""
    return 0.0 if n_eff <= 1 else stats.expected_max_sharpe(n_eff, 1.0)


# ---------- blocks (4.2) ----------

def iso_week(day: str) -> str:
    """The ISO week of an exit session date (YYYY-MM-DD) as YYYY-Www. 24/7 markets pass the UTC date."""
    y, w, _ = _dt.date.fromisoformat(day).isocalendar()
    return f"{y:04d}-W{w:02d}"


def blocks(trades) -> list[dict]:
    """[(exit session date, x), ...] -> [{week, y, k}] over non-empty weeks, oldest first."""
    acc: dict[str, list] = {}
    for day, x in trades:
        b = acc.setdefault(iso_week(day), [0.0, 0])
        b[0] += float(x)
        b[1] += 1
    return [{"week": w, "y": acc[w][0], "k": acc[w][1]} for w in sorted(acc)]


# ---------- block length ----------
# Weeks are dependent when trades are held across them, so the court's block is as long as the hold:
# b = max(1 week, the frozen rule's maximum hold, or else the 95th-percentile in-sample hold), rounded up to whole
# weeks, fixed at freeze. A freeze that carries no b reads as b = 1 week. Weekly rows are summed into b-week blocks
# (a trade counts in the block of the week it closed in), and every statistic downstream uses those blocks: the
# frozen spread, n, the five-week floor (now five blocks), the three tests and trades still needed.

HOLD_PCTL = 95
BLOCK_EPOCH = _dt.date(2000, 1, 3)          # Monday of ISO week 2000-W01: b-week blocks are counted from it
LONG_HOLD_SHARE = 20                        # more than 1 in 20 forward trades held longer than b: no "holding up"
BLOCK_TEXT = ("The forward check uses {b}-week blocks to match how long the trades are held. A longer block makes the "
              "verdict slower.")
LONG_HOLD_TEXT = ("{k} of {n} trades since the freeze were held longer than {b} week{s}; holding up needs "
                  "5% or fewer.")


def hold_pctl(holds) -> float | None:
    """The 95th-percentile hold by nearest rank: the smallest hold with at least 95% of holds at or below it."""
    h = sorted(float(x) for x in holds)
    return h[math.ceil(HOLD_PCTL * len(h) / 100) - 1] if h else None


def block_length(max_hold: float | None = None, holds=(), days_per_week: int = 7) -> int:
    """b in whole weeks. Holds are in days: calendar days with days_per_week = 7, sessions with 5. The frozen rule's
    maximum hold wins; else the in-sample 95th-percentile hold; with neither, 1 week. No upper end: a rule
    that holds for a year is judged in blocks of a year, so its verdict takes at least five of them."""
    h = max_hold if max_hold is not None else hold_pctl(holds)
    if h is None:
        return 1
    return max(1, math.ceil(h / days_per_week - 1e-9))


def block_weeks(f: dict) -> int:
    """The frozen b (absent on older freezes and on 1-week ones, which keeps their results byte-identical)."""
    return int(f.get("block_weeks", 1))


def week_ordinal(week: str) -> int:
    """Weeks since BLOCK_EPOCH for an ISO week label YYYY-Www."""
    monday = _dt.date.fromisocalendar(int(week[:4]), int(week[6:]), 1)
    return (monday - BLOCK_EPOCH).days // 7


def week_label(ordinal: int) -> str:
    y, w, _ = (BLOCK_EPOCH + _dt.timedelta(weeks=ordinal)).isocalendar()
    return f"{y:04d}-W{w:02d}"


def block_index(week: str, b: int) -> int:
    return week_ordinal(week) // b


def closing_week(week: str, b: int) -> str:
    """The last ISO week of the b-week block that holds `week`: the block settles when that week does."""
    return week_label(block_index(week, b) * b + b - 1)


def aggregate(bl, b: int) -> list[dict]:
    """Weekly blocks ({week, y, k}, and z's b) summed into b-week blocks labelled by their closing week, oldest first.
    With b = 1 the weekly blocks are returned as they are."""
    if b <= 1:
        return list(bl)
    acc: dict[int, dict] = {}
    for w in bl:
        i = block_index(w["week"], b)
        if i not in acc:
            acc[i] = dict(w, week=closing_week(w["week"], b))
        else:
            for key in ("y", "k", "b"):
                if key in w:
                    acc[i][key] += w[key]
    return [acc[i] for i in sorted(acc)]


def long_holds_capped(n_long: int, n: int) -> bool:
    """More than 5% of the counted forward trades were held longer than b."""
    return n > 0 and n_long * LONG_HOLD_SHARE > n


def long_hold_text(n_long: int, n: int, b: int) -> str:
    return LONG_HOLD_TEXT.format(k=n_long, n=n, b=b, s="" if b == 1 else "s")


def empty_sums() -> dict:
    return {"sy": 0.0, "sk": 0, "syy": 0.0, "syk": 0.0, "skk": 0, "weeks": 0}


def add_week(s: dict, y: float, k: int) -> dict:
    """The six running sums; an empty week changes nothing."""
    if k <= 0:
        return dict(s)
    return {"sy": s["sy"] + y, "sk": s["sk"] + k, "syy": s["syy"] + y * y, "syk": s["syk"] + y * k,
            "skk": s["skk"] + k * k, "weeks": s["weeks"] + 1}


def sums_of(bl) -> dict:
    s = empty_sums()
    for b in bl:
        s = add_week(s, b["y"], b["k"])
    return s


def log_e(s: dict, m: float, side: int, rho_: float, s2f: float) -> dict:
    """One test at a week close: n, S, V, V~ and logE (4.4)."""
    n = s["sk"]
    S = side * (s["sy"] - m * n)
    V = s["syy"] - 2 * m * s["syk"] + m * m * s["skk"]
    Vt = V / 3 + (2 / 3) * max(V, n * s2f)
    return {"n": n, "S": S, "V": V, "Vt": Vt, "logE": log_mix(S, Vt, rho_)}


def crossed(s: dict, m: float, side: int, rho_: float, s2f: float) -> bool:
    return s["sk"] >= MIN_TRADES and s["weeks"] >= MIN_WEEKS and log_e(s, m, side, rho_, s2f)["logE"] >= LN40


# ---------- a freeze's e-value for the lifetime check (on the freeze's b-week blocks) ----------

def _stopped(series, rho_: float, s2f: float, bar: float) -> float:
    """One test's ln e on a series' running sums ([(y, k), ...], oldest first), stopped at the first block (30 trades,
    5 blocks) it reaches `bar`, else read after the latest block."""
    s = empty_sums()
    le = log_e(s, 0.0, 1, rho_, s2f)["logE"]
    for y, k in series:
        s = add_week(s, y, k)
        le = log_e(s, 0.0, 1, rho_, s2f)["logE"]
        if s["sk"] >= MIN_TRADES and s["weeks"] >= MIN_WEEKS and le >= bar:
            break
    return le


def freeze_log_e(f: dict, bl, bar: float = LN40) -> float | None:
    """A freeze's ln e for "edge above zero and above random entries": the smaller of ZERO's and BASE's ln e, each
    stopped at ln-bar `bar`. `bl` = [{x_y, x_k, z_y, z_k}, ...] are the freeze's counted blocks, oldest first: its
    b-week blocks (weekly rows when b = 1), the same blocks settle_week and state read, so every e-value on the court
    uses one set of blocks. None when it can't reach its claim on day one. The app's lib/core/lifetimeFdr.ts
    freezeLogE is the same function."""
    if f["day_one"]:
        return None
    zero = _stopped([(w["x_y"], w["x_k"]) for w in bl], f["rho_x"], f["s2_bt"], bar)
    base = _stopped([(w["z_y"], w["z_k"]) for w in bl], f["rho_z"], f["s2z_bt"], bar)
    return min(zero, base)


# ---------- trades still needed (4.7) ----------

def trades_needed(delta: float, s2: float, q: float, rho_: float, p: int = 80, kind: str = "end") -> int | None:
    """TN: max(30, the smallest n at which logmix(n d - z sqrt(n s2), n (s2 + q d^2), rho) >= ln 40).
    None when it isn't reached by 10^7 trades (or delta, s2 <= 0)."""
    if delta <= 0 or s2 <= 0:
        return None
    z = (Z_END if kind == "end" else Z_MID)[p]
    d = delta if kind == "end" else delta / 2

    def ok(n: int) -> bool:
        return log_mix(n * d - z * math.sqrt(n * s2), n * (s2 + q * d * d), rho_) >= LN40
    if not ok(TN_CAP):
        return None
    lo, hi = 1, TN_CAP
    while lo < hi:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid + 1
    return max(lo, MIN_TRADES)


# ---------- frozen at freeze (4.3) ----------

def too_few(f: dict) -> bool:
    """Under 30 trades or 5 blocks the backtest is no claim to test: the freeze keeps its date and its rule, and can get no verdict."""
    return f["n_bt"] < MIN_TRADES or f["B_bt"] < MIN_WEEKS


def claim(m_bt: float, s2_bt: float, n_bt: int, n_eff: float) -> float:
    """c = m_bt - sqrt(s2_bt / n_bt) * E_N."""
    return m_bt - math.sqrt(s2_bt / n_bt) * e_n(n_eff)


def spread(bl) -> tuple[int, float, float, float]:
    """(n, m, s2, q) of weekly blocks: m = sum Y / sum K, s2 = sum (Y - m K)^2 / n, q = sum K^2 / n."""
    s = sums_of(bl)
    n = s["sk"]
    m = s["sy"] / n
    s2 = (s["syy"] - 2 * m * s["syk"] + m * m * s["skk"]) / n
    return n, m, s2, s["skk"] / n


def freeze(x_blocks, z_blocks, trading_days: int, n_eff: float, unpriced: bool = False, block_weeks: int = 1) -> dict:
    """The frozen statistics from the backtest's weekly blocks of x ({week, y, k}) and of z = x - b ({week, y = sum z,
    k, b = sum b}) (4.3), with the day-one reason
    (4.6 rule 1) and the schedule N0, N1 (4.7). Raises Refused where the spec refuses a freeze.
    block_weeks is b (block_length): the weekly blocks are summed into b-week blocks first; a b above 1 is stored."""
    if unpriced:
        raise Refused(REFUSE_UNPRICED)
    xb = aggregate([b for b in x_blocks if b["k"] > 0], block_weeks)
    n_bt = sum(b["k"] for b in xb)
    if n_bt < 1:
        raise Refused(REFUSE_NO_TRADES)
    _, m_bt, s2_bt, q_bt = spread(xb)
    if s2_bt < 1e-6:
        raise Refused(REFUSE_SPREAD)
    zb = aggregate([b for b in z_blocks if b["k"] > 0], block_weeks)
    # Nothing is tested on a rule with too few trades, so it needs no baseline (a short run often has none).
    unbased = not zb and too_few({"n_bt": n_bt, "B_bt": len(xb)})
    if not zb and not unbased:
        raise Refused(REFUSE_BASELINE)
    s2z_bt = 0.0 if unbased else spread(zb)[2]
    # beta_bt is the baseline's mean per trade (sum b / count over the z series), as exp 4 simulated it (c_z = c - drift).
    # It is not the mean of z, which would make c_z <= 0 for almost every rule.
    beta_bt = 0.0 if unbased else sum(b["b"] for b in zb) / sum(b["k"] for b in zb)
    r_bt = n_bt / trading_days
    c = claim(m_bt, s2_bt, n_bt, n_eff)
    c_z = c - beta_bt
    f = {"n_bt": n_bt, "B_bt": len(xb), "m_bt": m_bt, "s2_bt": s2_bt, "q_bt": q_bt, "r_bt": r_bt,
         "beta_bt": beta_bt, "s2z_bt": s2z_bt, "n_eff": n_eff, "E_N": e_n(n_eff), "c": c, "c_z": c_z,
         "rho_x": None, "rho_z": None, "N0": None, "N1": None, "day_one": None}
    if block_weeks > 1:
        f["block_weeks"] = block_weeks
    if too_few(f):
        f["day_one"] = "too_few"
        return f
    if c <= 0:
        f["day_one"] = "within_luck"
        return f
    if c_z <= 0:
        f["day_one"] = "random_entries"
        return f
    f["rho_x"], f["rho_z"] = rho(c, s2_bt), rho(c_z, s2z_bt)
    n0 = [trades_needed(c, s2_bt, q_bt, f["rho_x"], 80, "end"), trades_needed(c_z, s2z_bt, q_bt, f["rho_z"], 80, "end")]
    n1 = [trades_needed(c, s2_bt, q_bt, f["rho_x"], 80, "mid"), trades_needed(c_z, s2z_bt, q_bt, f["rho_z"], 80, "mid")]
    f["N0"] = None if None in n0 else max(n0)
    f["N1"] = None if None in n1 else max(n1)
    if f["N0"] is None:
        f["day_one"] = "too_slow"
    return f


# ---------- states (4.6) and the served row (4.9) ----------

def new_acc() -> dict:
    """The only running state: six sums per series and the three crossing weeks (4.9's fallback accumulator)."""
    return {"x": empty_sums(), "z": empty_sums(), "zero": None, "base": None, "claim": None}


def capped_more(f: dict, n: int) -> int:
    """n_more for a record held back from "holding up" (gaps, long holds): it stays "too early"."""
    n1 = f["N1"]
    return f["N0"] - n if n < f["N0"] else (n1 - n if n1 is not None and n1 > n else 1)


def state(f: dict, acc: dict) -> tuple[str, bool, int | None]:
    """(state, qualifier, n_more) by 4.6's precedence. n_more depends only on n and the frozen schedule.
    With more than 5% of the counted trades held longer than b, "holding up" is capped at "too early"."""
    n = acc["x"]["sk"]
    if f["day_one"]:
        return "cant_reach", False, None
    if acc["zero"] and acc["base"]:
        if long_holds_capped(acc.get("long", 0), n):
            return "too_early", False, capped_more(f, n)
        return "holding_up", bool(acc["claim"]), None
    if acc["claim"]:
        return "looks_like_luck", False, None
    n1 = math.inf if f["N1"] is None else f["N1"]
    # No end by the calendar: the bar holds however many weeks are looked at (4.4), so a slow rule waits instead of being refused.
    if n >= n1:
        return "cant_reach", False, None
    return "too_early", False, (f["N0"] - n if n < f["N0"] else n1 - n)


def _flag(since: str | None, week: str, s: dict, m: float, side: int, rho_: float, s2f: float) -> str | None:
    """The week a test crossed (e-value 40), or None. It stands while its evidence does: once all results since the freeze together no
    longer speak for it (e-value below 1), it is taken back and has to be earned again. So "holding up so far" ends when what
    held up is lost, and it can't change to and fro on one good or bad week."""
    if since:
        return since if log_e(s, m, side, rho_, s2f)["logE"] >= 0 else None
    return week if crossed(s, m, side, rho_, s2f) else None


def settle_week(f: dict, acc: dict, week: str, x_y: float, x_k: int, z_y: float, z_k: int, long: int = 0) -> dict:
    """Close one week (one b-week block when b > 1): add its sums, then set or take back each flag (_flag).
    `long` counts the block's trades held longer than b."""
    a = dict(acc, x=add_week(acc["x"], x_y, x_k), z=add_week(acc["z"], z_y, z_k))
    if long:
        a["long"] = acc.get("long", 0) + long
    if f["day_one"]:
        return a
    if x_k > 0:
        a["zero"] = _flag(a["zero"], week, a["x"], 0.0, 1, f["rho_x"], f["s2_bt"])
        a["claim"] = _flag(a["claim"], week, a["x"], f["c"], -1, f["rho_x"], f["s2_bt"])
    if z_k > 0:
        a["base"] = _flag(a["base"], week, a["z"], 0.0, 1, f["rho_z"], f["s2z_bt"])
    return a


def row_hash(prev_hash: str, row: dict) -> str:
    body = {k: row[k] for k in ("freeze_id", "settle_date", "state", "qualifier", "n", "n_more")}
    return hashlib.sha256((prev_hash + json.dumps(body, sort_keys=True, separators=(",", ":"))).encode()).hexdigest()


def ledger(f: dict, freeze_id: str, weeks) -> list[dict]:
    """One served row per week close: weeks = [{settle_date, week, x_y, x_k, z_y, z_k}], oldest first (empty weeks
    included with k = 0); an optional x_long counts the week's trades held longer than b (it stays on this machine).
    With b > 1 the weeks are summed into b-week blocks and the state moves only when a block's closing week settles;
    a row inside an open block repeats the last state and n. Each row holds only 4.9's fields."""
    b = block_weeks(f)
    acc, prev, rows, pend = new_acc(), GENESIS, [], None
    for w in weeks:
        part = [w["x_y"], w["x_k"], w["z_y"], w["z_k"], w.get("x_long", 0)]
        if pend is not None and block_index(pend[0], b) == block_index(w["week"], b):
            pend = [w["week"]] + [p + q for p, q in zip(pend[1:], part)]
        else:
            if pend is not None:                # the block before closed without its closing week in the input
                acc = settle_week(f, acc, *pend[:5], long=pend[5])
            pend = [w["week"]] + part
        if b == 1 or w["week"] == closing_week(w["week"], b):
            acc = settle_week(f, acc, *pend[:5], long=pend[5])
            pend = None
        st, qual, more = state(f, acc)
        row = {"freeze_id": freeze_id, "settle_date": w["settle_date"], "state": st, "qualifier": qual,
               "n": acc["x"]["sk"], "n_more": more}
        row["prev_hash"] = prev
        row["row_hash"] = prev = row_hash(prev, row)
        rows.append(row)
    return rows


DAY_ONE_TEXT = {"within_luck": "Can't reach its claim: with the {n:g} version{s} counted for this freeze, the backtest isn't shown to be better than luck.",
                "random_entries": "Can't reach its claim: no better than random entries with the same side and holding.",
                "too_slow": "Too slow to judge: what it makes per trade is so small beside how much its trades swing that no number of trades "
                            "it could make would show it."}


def _count(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def about_time(weeks: int) -> str:
    """A wait in words: weeks up to two years, then whole years, and past 20 years only that."""
    if weeks <= 104:
        return f"about {_count(weeks, 'week')}"
    return f"about {math.floor(weeks / 52 + 0.5)} years" if weeks <= 20 * 52 else "more than 20 years"


def wait_text(more: int, per_week: float) -> str:
    """The wait for the trades still needed at the backtest's pace; past a year it says that it can be shorter."""
    weeks = math.ceil(more / per_week)
    return about_time(weeks) + (" at its backtest pace; it can come earlier" if weeks > 52 else "")


def day_one_text(f: dict) -> str:
    """Why this freeze can get no verdict, known the day it is made."""
    if f["day_one"] != "too_few":
        return DAY_ONE_TEXT[f["day_one"]].format(n=f["n_eff"], s="" if f["n_eff"] == 1 else "s")
    b = block_weeks(f)
    had, needs = ((f"{_count(f['B_bt'], 'block')} of {b} weeks", f"{MIN_WEEKS} blocks") if b > 1
                  else (_count(f["B_bt"], "week"), f"{MIN_WEEKS} weeks"))
    return (f"Can't be judged yet: the backtest has {_count(f['n_bt'], 'trade')} in {had}, and a verdict needs at least {MIN_TRADES} trades "
            f"in {needs}. The rule and its date are kept; when you have a longer run of it, freeze that one.")


FUTILITY_TEXT = "Can't reach its claim in the trades we planned for. The check keeps running."
NO_TRADES_TEXT = "No trades counted since the freeze."


def no_trades(f: dict, n: int, days: int | None) -> bool:
    """4.8: n = 0 and r_bt x D >= 3, D = settled trading days since the freeze (as r_bt counts them)."""
    return days is not None and n == 0 and f["r_bt"] * days >= 3


def line(f: dict, row: dict, since: str, days: int | None = None, long_holds: int = 0) -> str:
    """The card's line for a served row, in the spec's words only. No verdict before 4.6's conditions hold.
    `days` (settled trading days since the freeze) adds 4.8's "No trades counted since the freeze." note, which is not a verdict.
    `long_holds` (counted trades held longer than b) adds the caveat when they are more than 5%; a b above 1 week
    adds the block sentence where a verdict can come."""
    out = _state_line(f, row, since, days)
    b = block_weeks(f)
    if long_holds_capped(long_holds, row["n"]):
        out += " " + long_hold_text(long_holds, row["n"], b)
    if b > 1 and not f["day_one"]:
        out += " " + BLOCK_TEXT.format(b=b)
    return out


def _state_line(f: dict, row: dict, since: str, days: int | None) -> str:
    st = row["state"]
    note = " " + NO_TRADES_TEXT if no_trades(f, row["n"], days) else ""
    if st == "too_early":
        trades, weeks = _count(row["n_more"], "more trade"), f"({wait_text(row['n_more'], 5 * f['r_bt'])})"
        out = f"Clock running since {since}, no verdict yet.{note} "
        if row["n"] >= f["N0"]:  # past the likely verdict: why it is still out, and how far the plan goes
            return out + (f"Most rules that keep their claimed edge, or have none, get a verdict before this point, so the edge is probably in between. The check is planned for up to "
                          f"{trades} {weeks}.")
        return out + f"Likely decided within {trades} {weeks}."
    if st == "holding_up":
        return "Holding up so far" + (", smaller than its claim." if row["qualifier"] else ".")
    if st == "looks_like_luck":
        return "Not shown to be better than luck."
    if f["day_one"]:
        return day_one_text(f) + note
    return FUTILITY_TEXT


# ---------- matched baseline: the deterministic parts (4.5) ----------

def trade_order(trades) -> list[dict]:
    """Trades sorted by (exit time, entry time, symbol, side): the order that fixes each trade's index i (4.5).
    i is 0-based, backtest trades first, then forward trades from n_bt on; times compare as ISO strings or numbers."""
    return sorted(trades, key=lambda t: (t["exit"], t["entry"], t["symbol"], t["side"]))


def trade_indices(backtest, forward) -> list[tuple[int, dict]]:
    bt = trade_order(backtest)
    return list(enumerate(bt)) + [(len(bt) + j, t) for j, t in enumerate(trade_order(forward))]


WINDOW_CAP = 60


def window_daily(n_bars: int, entry: int, hold: int, last: int, bars_per_day: float) -> dict | None:
    """Daily and longer bars (4.5): candidates are the bars within +-k of trade i's entry bar whose
    same-length hold exits by `last` (the index of the last bar on or before the settle of trade i's exit week).
    k is the smallest value >= the bar count of 2 trading days that gives C >= 20, capped at 60. None: C < 20 at 60."""
    k = max(1, math.ceil(2 * bars_per_day - 1e-9))
    while k <= WINDOW_CAP:
        c = [j for j in range(max(0, entry - k), min(n_bars - 1, entry + k) + 1) if j + hold <= last]
        if len(c) >= BASELINE_MIN:
            return {"k": k, "candidates": c}
        k += 1
    return None


def window_intraday(days, sessions, entry: int, hold: int, last: int) -> dict | None:
    """Intraday bars: the bars of the same session within +-2 trading days of trade i's entry whose same-length hold
    exits by `last`. days[j] = bar j's trading-day ordinal, sessions[j] its session name. None: C < 20."""
    c = [j for j in range(len(days)) if sessions[j] == sessions[entry] and abs(days[j] - days[entry]) <= 2
         and j + hold <= last]
    return {"k": None, "candidates": c} if len(c) >= BASELINE_MIN else None


def baseline_seed(freeze_id: str, i: int) -> bytes:
    """H(freeze_id || i): SHA-256 of the freeze id, a 0x00 separator and the trade's index in decimal."""
    return hashlib.sha256(f"{freeze_id}\x00{i}".encode()).digest()


def draw_entries(seed: bytes, candidates: int, draws: int = BASELINE_DRAWS) -> list[int] | None:
    """min(draws, candidates) distinct candidate indices, uniform, from SHA-256(seed || counter) by a partial
    Fisher-Yates shuffle. None when fewer than 20 draws are possible (the trade leaves the z series only)."""
    if candidates < BASELINE_MIN:
        return None
    idx = list(range(candidates))
    for j in range(min(draws, candidates)):
        span = candidates - j
        limit = (1 << 64) - (1 << 64) % span
        ctr = 0
        while True:
            r = int.from_bytes(hashlib.sha256(seed + j.to_bytes(4, "big") + ctr.to_bytes(4, "big")).digest()[:8], "big")
            if r < limit:
                break
            ctr += 1
        k = j + r % span
        idx[j], idx[k] = idx[k], idx[j]
    return idx[:min(draws, candidates)]


def baseline_z(x: float, random_xs) -> tuple[float, float] | None:
    """(b, z): b = the mean of the random entries' x, z = x - b; None under 20 draws."""
    if len(random_xs) < BASELINE_MIN:
        return None
    b = sum(random_xs) / len(random_xs)
    return b, x - b


# ---------- (B) the /check calculator on the user's own history (4.7) ----------

def lower_bound(s: dict, rho_: float, s2f: float) -> float | None:
    """The anytime-valid lower bound: the smallest m with logE(ZERO at m) < ln 40, by bisection on m.
    None when no m crosses (too few weeks for any bound)."""
    n = s["sk"]
    hi = s["sy"] / n                                    # at m = the mean, S = 0 and logE < 0
    step, lo = 1.0, None
    for _ in range(64):
        if log_e(s, hi - step, 1, rho_, s2f)["logE"] >= LN40:
            lo = hi - step
            break
        step *= 2
    if lo is None:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if mid <= lo or mid >= hi:
            break
        if log_e(s, mid, 1, rho_, s2f)["logE"] >= LN40:
            lo = mid
        else:
            hi = mid
    return hi


def check(bl, unit: float = 1.0, n_versions: float = 1) -> dict:
    """4.7 (B): ZERO on the user's own weekly blocks with s2f = s2 and rho = rho(max(m, 0.1u), s2)."""
    bl = [b for b in bl if b["k"] > 0]
    n, m, s2, q = spread(bl)
    if s2 <= 0:
        return {"n": n, "shown": False, "m": m, "s2": s2, "q": q, "reason": "no_spread"}
    r = rho(max(m, 0.1 * unit), s2)
    s, shown = empty_sums(), False
    for b in bl:
        s = add_week(s, b["y"], b["k"])
        shown = shown or crossed(s, 0.0, 1, r, s2)
    out = {"n": n, "shown": shown, "m": m, "s2": s2, "q": q, "rho": r, "lower_bound": lower_bound(s, r, s2)}
    if not shown:
        if m > 0:
            ms = m - math.sqrt(s2 / n) * e_n(n_versions)
            out["edge"] = ms
            out["tn_p80"] = trades_needed(ms, s2, q, r, 80, "end")
            out["tn_p50"] = trades_needed(ms, s2, q, r, 50, "end")
        else:
            out["edge"] = 0.1 * unit
            out["tn_p80"] = trades_needed(0.1 * unit, s2, q, r, 80, "end")
    return out


# ---------- the e-value path (replaces validate's sign-test e-process: one e-value method) ----------

def evalue_path(trades) -> dict | None:
    """ZERO's logE at each week close of your own history, as 4.7 (B) runs it: s2f = s2 and rho = rho(max(m, 0.1), s2).
    trades = [(exit session date, x), ...]. None under 5 weeks or with no spread."""
    bl = blocks(trades)
    if len(bl) < MIN_WEEKS:
        return None
    n, m, s2, _ = spread(bl)
    if s2 <= 0:
        return None
    r = rho(max(m, 0.1), s2)
    s, weeks, path = empty_sums(), [], []
    for b in bl:
        s = add_week(s, b["y"], b["k"])
        weeks.append(b["week"])
        path.append(log_e(s, 0.0, 1, r, s2)["logE"])
    return {"x_unit": "Week", "y_unit": "log e-value", "week": weeks, "log_e": path, "threshold": LN40,
            "method": "the court's one-sided normal-mixture e-value on weekly blocks"}


# ---------- conformance vectors: what each court vector computes ----------

def vector(statistic: str, inp: dict) -> dict:
    if statistic == "court_kernel":
        return {"ln_phi": [ln_phi(u) for u in inp["u"]],
                "log_mix": [log_mix(*a) for a in inp["log_mix"]],
                "rho": [rho(*a) for a in inp["rho"]],
                "rho_for": [rho_for(v) for v in inp["rho_for"]],
                "ln40": LN40}
    if statistic == "court_log_e":
        s = sums_of(inp["blocks"])
        return {t["name"]: log_e(s, t["m"], t["side"], t["rho"], t["s2f"]) for t in inp["tests"]}
    if statistic == "court_claim":
        return {"E_N": [e_n(n) for n in inp["n_eff"]],
                "c": [claim(inp["m_bt"], inp["s2_bt"], inp["n_bt"], n) for n in inp["n_eff"]]}
    if statistic == "court_trades_needed":
        return {"tn": [trades_needed(a["delta"], a["s2"], a["q"], rho(a["delta"], a["s2"]), a["p"], a["kind"])
                       for a in inp["cases"]]}
    if statistic == "court_ledger":
        try:
            f = freeze(inp["x_blocks"], inp["z_blocks"], inp["trading_days"], inp["n_eff"], inp.get("unpriced", False))
        except Refused as e:
            return {"refused": e.text}
        rows = ledger(f, inp["freeze_id"], inp["weeks"])
        return {"frozen": f, "rows": rows,
                "lines": [line(f, r, inp["since"], w.get("days")) for r, w in zip(rows, inp["weeks"])]}
    if statistic == "court_freeze_blocks":
        try:
            f = freeze(inp["x_blocks"], inp["z_blocks"], inp["trading_days"], inp["n_eff"],
                       block_weeks=inp["block_weeks"])
        except Refused as e:
            f = {"refused": e.text}
        return {"frozen": f, "block_length": [block_length(c.get("max_hold"), c.get("holds", ()))
                                              for c in inp["block_length"]]}
    if statistic == "court_check":
        return check(inp["blocks"], inp.get("unit", 1.0), inp.get("n_versions", 1))
    if statistic == "court_baseline":
        return {"seeds": [baseline_seed(inp["freeze_id"], i).hex() for i in inp["i"]],
                "draws": [draw_entries(baseline_seed(inp["freeze_id"], i), c) for i in inp["i"] for c in inp["candidates"]],
                "z": [baseline_z(x, xs) for x, xs in inp["z"]]}
    if statistic == "court_order":
        return {"order": [[i, t["id"]] for i, t in trade_indices(inp["backtest"], inp["forward"])]}
    if statistic == "court_window":
        out = []
        for c in inp["cases"]:
            if inp["kind"] == "intraday":
                w = window_intraday(inp["days"], inp["sessions"], c["entry"], c["hold"], c["last"])
            else:
                w = window_daily(inp["n_bars"], c["entry"], c["hold"], c["last"], inp["bars_per_day"])
            draws = None if w is None else [w["candidates"][j] for j in
                                            draw_entries(baseline_seed(inp["freeze_id"], c["i"]), len(w["candidates"]))]
            out.append({"k": None if w is None else w["k"], "c": None if w is None else len(w["candidates"]),
                        "draws": draws})
        return {"windows": out}
    if statistic == "court_normal_range":
        from . import normalrange as nr
        g = nr.normal_range(inp["trades"], inp["first"], inp["last"], inp["seed"])
        checks = [nr.normal_check(g, x["trades"], tuple(x["weeks"]) if x["weeks"] else None) if g else None for x in inp["since"]]
        return {"range": g, "text": nr.normal_text(g), "checks": checks, "check_texts": [nr.normal_check_text(g, c) if c else None for c in checks]}
    if statistic == "court_iso_week":
        return {"weeks": [iso_week(d) for d in inp["days"]]}
    raise ValueError(f"unknown statistic {statistic}")
