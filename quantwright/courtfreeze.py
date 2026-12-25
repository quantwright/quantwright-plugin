# SPDX-License-Identifier: MIT
"""`qwk rule-freeze` makes the server's court freeze.

A freeze needs our server's clock: the forward weeks are counted from the moment the server stamps it. So the kit
computes the court's frozen statistics on your machine (from your in-sample trades and your bars, with the
matched random entries), and sends them with the run's commitment to the API's `freeze_strategy`
(mode 3). Only after the server answers "frozen" does the kit log the rule's local record (its hashes, for
`qwk pine render --frozen` and `qwk verify-export`) with the server's freeze id, and print "Frozen". Offline, without a
key, or when the server refuses, nothing is logged as frozen.

What leaves the machine: the eight statistics and b, the commitment, the code hash (from the commitment record), the
SHA-256 of the trade list file, the symbol and timeframe you name, the rule's family ("own code" unless you name a known one)
and the parameters you give, and the kit's own
build fingerprint. Never a trade row, a price or a bar.

The statistics are the server's mode-2 construction (lib/core/courtFreeze.ts frozenFromRun) on your files: x in R when
every trade has a `risk` (x = net P&L / risk), else standard units; each trade's matched baseline from 100 random
entries on its own bars (seeded by the local freeze id); then court.freeze.
"""
from __future__ import annotations

import bisect
import datetime as _dt
import hashlib
import json
import secrets
from pathlib import Path

from . import __version__, court, kitroot
from .util import NOT_CHECKED, OK, Refused, canonical, file_sha256, lab_dir

NEEDS_SERVER = "A freeze needs our server's clock; nothing was frozen."
NOT_OFFERED = ("QuantWright's server doesn't take freezes yet; nothing was frozen. The run's fingerprint stays in .quant/commitments/, and "
               "docs/freeze-a-rule.md says when to try again.")
NEEDS_INPUTS = ("A freeze is made on our server from your run: give --study, --commitment, --trades, --bars, --symbol "
                "and --timeframe. Nothing was frozen.")
NO_COMMITMENT = ("No commitment record {run} in .quant/commitments/ (qwk commitment make writes it). "
                 "Nothing was frozen.")
NOT_THAT_RULE = ("These trades aren't {family} {params} on these bars: {other}. Leave --family out to freeze them as your own "
                 "code. Nothing was frozen.")
REFUSE_PIECES = ("Freeze refused: this run opens or closes positions in more than one piece, or enters more than once on the same bar, and a "
                 "freeze can't count those yet. The run and its figures are fine. Nothing was frozen.")  # the app's sentence
NS = 10**9
DAY_NS = 86400 * NS


def _code_rows() -> list[tuple[str, str]]:
    """(canonical path, SHA-256 of the text) for every Python file the kit runs: quantwright/**/*.py, and the four kit
    folders' .py files at their checkout paths (pine/lint.py, not quantwright/_kit/pine/lint.py). The same kit version gives
    the same rows from a checkout, the plugin folder and an installed wheel: paths are relative to the package or to
    the kit root, never to where it sits on disk, and a CRLF checkout hashes as LF."""
    pkg = Path(__file__).resolve().parent
    rows = []

    def add(base: Path, files, prefix: str = ""):
        for p in files:
            rel = p.relative_to(base)
            if "__pycache__" in rel.parts or "tests" in rel.parts:
                continue
            rows.append((prefix + rel.as_posix(), hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()))

    add(pkg, (p for p in pkg.rglob("*.py") if "_kit" not in p.relative_to(pkg).parts), "quantwright/")
    for folder in kitroot.FOLDERS:
        add(kitroot.KIT_ROOT, (kitroot.KIT_ROOT / folder).rglob("*.py"))
    return sorted(rows)


def kit_build() -> dict:
    """The engine field of a mode-3 freeze: `{kind: "kit", version, code_sha256}`. A run on your machine has no server engine or
    image, so it names the kit that computed the statistics: its version and the SHA-256 of the sorted (path, SHA-256) list of
    its Python files (`_code_rows`). The server shows it as "kit <version>, code <12 hex>"."""
    return {"kind": "kit", "version": __version__, "code_sha256": hashlib.sha256(canonical(_code_rows())).hexdigest()}


# ---------- the statistics, as lib/core/courtFreeze.ts frozenFromRun ----------

def _iso_day(ns: int) -> str:
    return (_dt.datetime(1970, 1, 1) + _dt.timedelta(microseconds=int(ns) // 1000)).date().isoformat()


def _units(trades: list[dict]) -> tuple[str, float | None]:
    if trades and all(t["risk"] is not None for t in trades):
        return "R", None
    n = len(trades)
    mean = sum(t["ret"] for t in trades) / max(1, n)
    s = (sum((t["ret"] - mean) ** 2 for t in trades) / max(1, n)) ** 0.5
    return "SU", s


def _x(t: dict, unit: str, s_ret: float | None) -> float:
    return t["ret"] / t["risk"] if unit == "R" else t["ret"] / (s_ret if s_ret and s_ret > 0 else 1)


def random_entry_x(bars: dict, j: int, hold: int, t: dict, unit: str, s_ret: float | None) -> float:
    """One random entry at bar j: in at bar j's open, out at bar j + hold's open (bar j's close for a same-bar hold), on
    the trade's side, stopped at the same distance in R mode (a gap through the stop fills at the open), charged the
    trade's own cost fraction. Its x in the freeze's unit."""
    long = t["side"] > 0
    p0 = float(bars["open"][j])
    stop = (p0 * (1 - t["risk"]) if long else p0 * (1 + t["risk"])) if unit == "R" and t["risk"] is not None else None
    out = float(bars["close"][j]) if hold == 0 else float(bars["open"][j + hold])
    if stop is not None:
        for k in range(j, j + max(0, hold - 1) + 1):
            if (bars["low"][k] <= stop) if long else (bars["high"][k] >= stop):
                o = float(bars["open"][k])
                out = min(o, stop) if long else max(o, stop)
                break
    gross = out / p0 - 1 if long else 1 - out / p0
    net = gross - (t["cost"] or 0.0)
    return net / t["risk"] if unit == "R" else net / (s_ret if s_ret and s_ret > 0 else 1)


def _freeze_trades(tr: dict, pnl, mult: float) -> list[dict]:
    """The trade list as the freeze reads it: net return, risk and cost as fractions of the entry notional."""
    out = []
    for k in range(len(tr["entry_ts"])):
        notional = float(tr["entry_price"][k]) * float(tr["qty"][k]) * mult
        if not notional > 0:
            raise Refused(court.REFUSE_UNPRICED + " Nothing was frozen.")
        side = float(tr["side"][k])
        gross = side * (float(tr["exit_price"][k]) / float(tr["entry_price"][k]) - 1)
        ret = float(pnl[k]) / notional
        risk = float(tr["risk"][k]) / notional if "risk" in tr and float(tr["risk"][k]) > 0 else None
        out.append({"entry": int(tr["entry_ts"][k]), "exit": int(tr["exit_ts"][k]), "side": side, "ret": ret,
                    "risk": risk, "cost": gross - ret})
    return sorted(out, key=lambda t: (t["exit"], t["entry"], "", t["side"]))  # the court's trade order (4.5)


def in_pieces(every: dict, bars: dict) -> bool:
    """Whether two rows of the list have the same side and entry bar: the app's test (lib/core/sweepReRun.ts, reRunInPieces). `every`
    is each row as it was written (tradelist.read_trades), also those left out for a blank price: a piece that can't be read is one too.

    It goes away with section D, when the app and the kit get one rule for the week a trade in parts belongs to."""
    import numpy as np

    from . import card, tradelist
    told = np.flatnonzero(~np.isnan(every["side"]) & (np.asarray(every["entry_ts"]) < card.OPEN))
    side, at = every["side"][told], np.asarray(every["entry_ts"])[told]
    names = [every["symbol"][k] for k in told] if every.get("symbol") else None
    if "session_date" in bars:
        at = at // DAY_NS * DAY_NS
    else:  # the bar a time falls in; a time outside the bars stands for itself
        starts = np.asarray(card._bar_ts(bars))
        i = np.searchsorted(starts, at, "right") - 1
        gaps, times = np.unique(np.diff(starts), return_counts=True)  # a bar is as long as most gaps: one stray bar changes nothing
        inside = (i >= 0) & (at - starts[i] < (gaps[times.argmax()] if len(gaps) else 1))
        at = np.where(inside, starts[i], at)
    return len(tradelist.by_trade({"side": side, "symbol": names}, at)) < len(at)


def stats_from_files(trades_path: Path, bars_path: Path, seed_id: str, n_eff: float, block_weeks: int) -> dict:
    """The statistics of the in-sample trades on their own bars. Raises Refused where the court refuses a freeze."""
    from . import card
    from .data import specs
    tr = card.read_trades(Path(trades_path))
    bars = card.read_bars(Path(bars_path))
    mult = specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0  # as card.py reads it
    trades = _freeze_trades(tr, card.net_pnl(tr, None, None, mult), mult)
    unit, s_ret = _units(trades)
    daily = "session_date" in bars
    bar_ns = [int(v) for v in card._bar_ts(bars)]
    days = [_iso_day(v) for v in bar_ns]
    day_idx, d = [], -1
    for i, x in enumerate(days):
        d = d if i > 0 and x == days[i - 1] else d + 1
        day_idx.append(d)
    weeks = [court.iso_week(x) for x in days]
    trading_days = len(set(days))
    key = (lambda ns: (ns // DAY_NS) * DAY_NS) if daily else (lambda ns: ns)   # daily bars: compare on the day
    keyed = [key(v) for v in bar_ns]
    xs = [_x(t, unit, s_ret) for t in trades]
    z: list[tuple[str, float, float]] = []
    for i, t in enumerate(trades):
        entry = bisect.bisect_left(keyed, key(t["entry"]))
        exit_bar = bisect.bisect_left(keyed, key(t["exit"]))
        if entry >= len(keyed) or exit_bar >= len(keyed):
            continue
        hold = exit_bar - entry
        last = bisect.bisect_right(weeks, court.iso_week(_iso_day(t["exit"]))) - 1
        if hold < 0 or last < 0:
            continue
        win = (court.window_daily(len(keyed), entry, hold, last, 1.0) if daily
               else court.window_intraday(day_idx, ["session"] * len(keyed), entry, hold, last))
        if not win:
            continue
        picks = court.draw_entries(court.baseline_seed(seed_id, i), len(win["candidates"]))
        if not picks:
            continue
        bz = court.baseline_z(xs[i], [random_entry_x(bars, win["candidates"][p], hold, t, unit, s_ret) for p in picks])
        if bz:
            z.append((_iso_day(t["exit"]), bz[1], bz[0]))
    xb = court.blocks((_iso_day(t["exit"]), xs[i]) for i, t in enumerate(trades))
    zacc: dict[str, dict] = {}
    for day, zz, b in z:
        w = court.iso_week(day)
        a = zacc.setdefault(w, {"week": w, "y": 0.0, "k": 0, "b": 0.0})
        a["y"] += zz
        a["k"] += 1
        a["b"] += b
    try:
        f = court.freeze(xb, [zacc[w] for w in sorted(zacc)], trading_days, n_eff, False, block_weeks)
    except Refused as e:
        code = court.REFUSAL_CODES.get(e.text)  # the app's cannot_judge code, when the refusal has one
        raise Refused(e.text + " Nothing was frozen." + (f" cannot_judge: {code}" if code else ""))
    return {"unit_mode": unit, "stats": {"n_bt": f["n_bt"], "b_bt": f["B_bt"], "m_bt": f["m_bt"], "s2_bt": f["s2_bt"],
                                         "q_bt": f["q_bt"], "r_bt": f["r_bt"], "beta_bt": f["beta_bt"],
                                         "s2z_bt": f["s2z_bt"]}}


# ---------- the call ----------

def payload(*, study: str, commitment: dict, trades_path: Path, symbol: str, timeframe: str, made: dict,
            block_weeks: int, block_basis: str, family: str, params: dict, data_mode: int, local_id: str,
            n_eff: int, decision: str | None) -> dict:
    """freeze_strategy's mode-3 arguments: what the API takes with a run_commitment, and nothing else."""
    out = {"study_id": study, "run_commitment": commitment["run_commitment"], "symbol": symbol, "timeframe": timeframe,
           "code_sha256": commitment["code_hash"], "trades_sha256": file_sha256(Path(trades_path)),
           "unit_mode": made["unit_mode"],
           "stats": {**made["stats"], "block_weeks": block_weeks, "block_basis": block_basis},
           "unpriced_trades": 0, "n_eff": int(n_eff),
           "run_args": {"family": family, "params": params, "data_mode": data_mode, "kit_freeze_id": local_id},
           "data_source": "your own data (qwk, mode 3)", "adjustment": "as in your bars file",
           "cost_model": {"net": "the trade list's pnl column, else no costs"},
           "engine": kit_build()}
    if decision:
        out["decision_text"] = decision
    return out


def read_commitment(run: str, lab=None) -> dict:
    p = lab_dir(lab) / "commitments" / f"{run}.json"
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(NO_COMMITMENT.format(run=run))
    if not all(isinstance(rec.get(k), str) for k in ("run_commitment", "code_hash")):
        raise Refused(NO_COMMITMENT.format(run=run))
    return rec


def run(a, deps, params: dict, holds) -> int:
    """`qwk rule-freeze`: b first (the kit's cap), then the statistics, then the server; the local record only after it
    says "frozen"."""
    from . import freeze
    p = freeze.norm_params(a.family, params)
    b = court.block_length(a.max_hold_days, list(holds or ()))
    if b > court.MAX_BLOCK_WEEKS:  # the server's cap and its exact line; nothing is logged
        raise Refused(court.BLOCK_TOO_LONG)
    if not all((a.study, a.commitment, a.trades, a.bars, a.symbol, a.timeframe)):
        raise Refused(NEEDS_INPUTS)
    from . import card
    listed = card.read_trades(Path(a.trades), open_ok=True)
    if in_pieces(listed.every, card.read_bars(Path(a.bars))):
        raise Refused(REFUSE_PIECES)
    if a.family != freeze.OWN:
        from . import rulevsyou
        other = rulevsyou.differs_from({"family": a.family, "params": p}, card.read_bars(Path(a.bars)),
                                       card.read_trades(Path(a.trades)))
        if other:
            raise Refused(NOT_THAT_RULE.format(family=a.family, params=json.dumps(p), other=other))
    basis = "max_hold" if a.max_hold_days is not None else ("p95_hold" if holds else "no holds given")
    commitment = read_commitment(a.commitment, a.lab)
    local_id = "fz-" + secrets.token_hex(6)
    n_eff = max(1, int(a.versions or 1))
    made = stats_from_files(Path(a.trades), Path(a.bars), local_id, n_eff, b)
    args = payload(study=a.study, commitment=commitment, trades_path=Path(a.trades), symbol=a.symbol,
                   timeframe=a.timeframe, made=made, block_weeks=b, block_basis=basis, family=a.family, params=p,
                   data_mode=a.data_mode, local_id=local_id, n_eff=n_eff, decision=a.decision)
    server = deps.court_server
    try:
        if server is None:
            raise OSError("no server client")
        ans = server.freeze_strategy(args)
    except OSError:
        print(NEEDS_SERVER, file=deps.out)
        return NOT_CHECKED
    except Refused as e:  # no key: nothing left the machine
        print(f"{NEEDS_SERVER} {e.text}", file=deps.out)
        return NOT_CHECKED
    if not isinstance(ans, dict) or ans.get("status") != "frozen" or not isinstance(ans.get("freeze_id"), str):
        a_ = ans if isinstance(ans, dict) else {}
        code = a_.get("reason") or a_.get("status") or "no_answer"
        if code == "freeze_off" or str(a_.get("message")).endswith("freeze_strategy not found"):  # the server's word where the tool isn't listed
            print(NOT_OFFERED, file=deps.out)
            return NOT_CHECKED
        print(f"{NEEDS_SERVER} The server said: {a_.get('message') or 'no answer'} ({code})", file=deps.out)
        return NOT_CHECKED
    rec = freeze.freeze_rule(a.family, p, a.data_mode, a.lab, holds_days=holds, max_hold_days=a.max_hold_days,
                             code_hash=commitment["code_hash"],
                             freeze_id=local_id, frozen_at=str(ans.get("frozen_at") or "")[:10] or None,
                             server={"server_freeze_id": ans["freeze_id"], "study_id": a.study})
    note = freeze.NO_HOLDS_LINE if rec["block_basis"] == "no holds given" else None
    if a.json:
        print(json.dumps(dict(rec, block_note=note, server_state=ans.get("state_text")), indent=1), file=deps.out)
        return OK
    print(f"Frozen {ans['freeze_id']} on {rec['frozen_at']} on our server; the forward clock started there. "
          f"Your machine keeps its hashes as {local_id} "
          + ("(your own code: qwk verify-export)." if a.family == freeze.OWN else "(qwk pine render, qwk verify-export)."), file=deps.out)
    if ans.get("state_text"):
        print(f"State: {ans['state_text']}", file=deps.out)
    if note:
        print(note, file=deps.out)
    return OK
