# SPDX-License-Identifier: MIT
"""`qwk rule-freeze` makes the server's court freeze.

A freeze needs our server's clock: the forward weeks are counted from the moment the server stamps it. So the kit
computes the court's frozen statistics on your machine (from your in-sample trades and your bars, with the
matched random entries), and sends them with the run's commitment to the API's `freeze_strategy`
(mode 3). Only after the server answers "frozen" does the kit log the rule's local record (its hashes, for
`qwk pine render --frozen` and `qwk verify-export`) with the server's freeze id, and print "Frozen". Offline, without a
key, or when the server refuses, nothing is logged as frozen.

The server asks for the person's passkey first: it answers with a link, and wants the same freeze again with that link's
id. The kit keeps the id beside the local freeze id (.quant/pending-freezes/), so running the same command again finishes
the freeze; a link that expired or was used is replaced by a new one.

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
from .server import NoAnswer
from .util import NOT_CHECKED, OK, Refused, canonical, file_sha256, lab_dir

NEEDS_SERVER = "A freeze needs our server's clock; nothing was frozen."
NO_ANSWER = ("Our server's answer didn't arrive. It may have your freeze already: run the same command again. The same freeze is kept once, and "
             "you see its answer.")
NOT_OFFERED = ("QuantWright's server doesn't take freezes yet; nothing was frozen. The run's fingerprint stays in .quant/commitments/, and "
               "docs/freeze-a-rule.md says when to try again.")
NEEDS_INPUTS = ("A freeze is made on our server from your run: give --study, --commitment, --trades, --bars, --symbol "
                "and --timeframe. Nothing was frozen.")
NO_COMMITMENT = ("No commitment record {run} in .quant/commitments/ (qwk commitment make writes it). "
                 "Nothing was frozen.")
NOT_THAT_RULE = ("These trades aren't {family} {params} on these bars: {other}. Leave --family out to freeze them as your own "
                 "code. Nothing was frozen.")
WEEKS_STAY = ("The weeks after this freeze can't be sent to our server as a trade list on these prices: the licence on file for {files} keeps "
              "even weekly sums on your machine. So our server gives no verdict from them. After the freeze, `qwk forward-check run "
              "--freeze-id <id>` says here whether the new trades look normal for the rule.")
WEEKS_STATEMENT = " What you really traded can be sent: `qwk fills court --statement <broker statement>`."
WEEKS_SOURCE = (" 'unknown' means nobody has said where the prices come from. If they are FirstRate's, add your newest file again with "
                "`--licence firstrate`: then the weeks can be sent.")
CONFIRM = ("Nothing is frozen yet: confirm with your passkey at\n{url}\nthen run the same command again. "
           "The link works until {until}.")
WITHDRAWN = "This rule was frozen before and withdrawn on {on}. It stays on your record. Nothing was frozen."
NO_UNIT = "Freeze {id} was logged without its backtest's unit, so its weeks can't be counted. Freeze the rule again. Nothing was sent."
NEEDS_RISK = ("This rule was frozen in R (its trades had a risk column), and a trade in this list has none. Nothing was sent.")
LINK_GONE = ("human_key_not_found", "human_key_mismatch", "human_key_used")  # the kept link can't confirm this freeze any more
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


def _bar_of(at, bars: dict):
    """Each time as the bar it falls in (its day on daily bars); a time outside the bars stands for itself."""
    import numpy as np

    from . import card
    if "session_date" in bars:
        return at // DAY_NS * DAY_NS
    starts = np.asarray(card._bar_ts(bars))
    i = np.searchsorted(starts, at, "right") - 1
    gaps, times = np.unique(np.diff(starts), return_counts=True)  # a bar is as long as most gaps: one stray bar changes nothing
    inside = (i >= 0) & (at - starts[i] < (gaps[times.argmax()] if len(gaps) else 1))
    return np.where(inside, starts[i], at)


def positions(tr, bars: dict) -> list[list[int]]:
    """The rows of `tr` (tradelist.read_trades) that are one trade for the freeze: the same side and entry bar, as in the app
    (lib/core/positions.ts). A trade with a part still open, or one that can't be read, isn't whole and is left out (`tr.notes` says so)."""
    import numpy as np

    from . import card, tradelist
    every, row = tr.every, {int(k): i for i, k in enumerate(tr.kept)}
    told = np.flatnonzero(~np.isnan(every["side"]) & (np.asarray(every["entry_ts"]) < card.OPEN))
    names = [every["symbol"][k] for k in told] if every.get("symbol") else None
    of = tradelist.by_trade({"side": every["side"][told], "symbol": names}, _bar_of(np.asarray(every["entry_ts"])[told], bars))
    whole = [[int(told[i]) for i in ks] for ks in of]
    return [[row[k] for k in ks] for ks in whole if all(k in row for k in ks)]


def _freeze_trades(tr: dict, pnl, mult: float, of: list[list[int]] | None = None) -> list[dict]:
    """The trades as the freeze reads them: net return, risk and cost as fractions of the entry notional. A trade closed in pieces
    (`of`: the rows of each trade) is one, in the week of its last exit; its fractions are its pieces', weighted by notional."""
    rows = []
    for k in range(len(tr["entry_ts"])):
        notional = float(tr["entry_price"][k]) * float(tr["qty"][k]) * mult
        if not notional > 0:
            raise Refused(court.REFUSE_UNPRICED + " Nothing was frozen.")
        side = float(tr["side"][k])
        gross = side * (float(tr["exit_price"][k]) / float(tr["entry_price"][k]) - 1)
        ret = float(pnl[k]) / notional
        risk = float(tr["risk"][k]) / notional if "risk" in tr and float(tr["risk"][k]) > 0 else None
        rows.append({"entry": int(tr["entry_ts"][k]), "exit": int(tr["exit_ts"][k]), "side": side, "ret": ret,
                     "risk": risk, "cost": gross - ret, "notional": notional})
    out = []
    for ks in of if of is not None else [[k] for k in range(len(rows))]:
        legs = [rows[k] for k in ks]
        total = sum(t["notional"] for t in legs)

        def mean(key):
            if len(legs) == 1 or any(t[key] is None for t in legs):
                return legs[0][key] if len(legs) == 1 else None
            return sum(t["notional"] * t[key] for t in legs) / total
        t = {"entry": min(t["entry"] for t in legs), "exit": max(t["exit"] for t in legs), "side": legs[0]["side"],
             "ret": mean("ret"), "risk": mean("risk"), "cost": mean("cost")}
        if len(legs) > 1:  # its random entries are closed in the same shares after the same holds
            t["pieces"] = [(x["notional"] / total, x["exit"]) for x in legs]
        out.append(t)
    return sorted(out, key=lambda t: (t["exit"], t["entry"], "", t["side"]))  # the court's trade order (4.5)


def stats_from_files(trades_path: Path, bars_path: Path, seed_id: str, n_eff: float, block_weeks: int) -> dict:
    """The statistics of the in-sample trades on their own bars. Raises Refused where the court refuses a freeze."""
    from . import card
    bars = card.read_bars(Path(bars_path))
    return stats_of(trades_of(card.read_trades(Path(trades_path)), bars), bars, seed_id, n_eff, block_weeks)


def trades_of(tr, bars: dict) -> list[dict]:
    """The list's whole trades as the freeze reads them, net of the costs in it."""
    from . import card
    from .data import specs
    mult = specs.multiplier(tr["symbol"][0]) if tr["symbol"] else 1.0  # as card.py reads it
    return _freeze_trades(tr, card.net_pnl(tr, None, None, mult), mult, positions(tr, bars))


class Matched:
    """A trade's matched random entries (4.5) on `bars`, in the freeze's unit: at the freeze for the backtest's trades, and every
    week for the trades since. `seed_id` is the local freeze id; the trades since go on counting where the backtest's stopped."""

    def __init__(self, bars: dict, seed_id: str, unit: str, s_ret: float | None):
        from . import card
        self.bars, self.seed_id, self.unit, self.s_ret = bars, seed_id, unit, s_ret
        self.daily = "session_date" in bars
        ts = [int(v) for v in card._bar_ts(bars)]
        self.days = [_iso_day(v) for v in ts]
        self.day_idx, d = [], -1
        for i, x in enumerate(self.days):
            d = d if i > 0 and x == self.days[i - 1] else d + 1
            self.day_idx.append(d)
        self.weeks = [court.iso_week(x) for x in self.days]
        self.keyed = [self._key(v) for v in ts]

    def _key(self, ns: int) -> int:
        return (ns // DAY_NS) * DAY_NS if self.daily else ns   # daily bars: compare on the day

    def _bar(self, ns: int) -> int:
        return bisect.bisect_left(self.keyed, self._key(ns))

    def of(self, i: int, t: dict, x: float) -> tuple[float, float] | None:
        """(b, z) of trade i, court.baseline_z; None when too few entries can be matched."""
        n = len(self.keyed)
        entry, exit_bar = self._bar(t["entry"]), self._bar(t["exit"])
        if entry >= n or exit_bar >= n:
            return None
        hold = exit_bar - entry
        last = bisect.bisect_right(self.weeks, court.iso_week(_iso_day(t["exit"]))) - 1
        if hold < 0 or last < 0:
            return None
        win = (court.window_daily(n, entry, hold, last, 1.0) if self.daily
               else court.window_intraday(self.day_idx, ["session"] * n, entry, hold, last))
        picks = court.draw_entries(court.baseline_seed(self.seed_id, i), len(win["candidates"])) if win else None
        if not picks:
            return None
        pieces = [(share, min(hold, max(0, self._bar(out) - entry))) for share, out in t.get("pieces") or ()] or [(1.0, hold)]

        def at(j: int) -> float:
            if len(pieces) == 1:
                return random_entry_x(self.bars, j, hold, t, self.unit, self.s_ret)
            return sum(share * random_entry_x(self.bars, j, h, t, self.unit, self.s_ret) for share, h in pieces)
        return court.baseline_z(x, [at(win["candidates"][k]) for k in picks])


def weekly_sums(rec: dict, trades: list[dict], bars: dict) -> dict[str, dict]:
    """The trades since the freeze as the court counts them, by the ISO week of their exit: {week: {net_sum, k, baseline_sum}}. A
    trade's x is in the freeze's own unit and its baseline part is x minus its matched random entries, exactly as the backtest's
    statistics were made and as the server does it for a freeze on its own data (lib/core/courtStates.ts). A trade with no matched
    entries adds nothing to baseline_sum."""
    unit = rec.get("unit_mode")
    if unit not in ("R", "SU") or not isinstance(rec.get("n_bt"), int):
        raise Refused(NO_UNIT.format(id=rec.get("freeze_id")))
    if unit == "R" and any(t["risk"] is None for t in trades):
        raise Refused(NEEDS_RISK)
    matched = Matched(bars, rec["freeze_id"], unit, rec.get("unit_ret"))
    out: dict[str, dict] = {}
    for j, t in enumerate(sorted(trades, key=lambda t: (t["exit"], t["entry"], "", t["side"]))):
        x = _x(t, unit, rec.get("unit_ret"))
        bz = matched.of(rec["n_bt"] + j, t, x)
        w = out.setdefault(court.iso_week(_iso_day(t["exit"])), {"net_sum": 0.0, "k": 0, "baseline_sum": 0.0})
        w["net_sum"] += x
        w["k"] += 1
        w["baseline_sum"] += bz[1] if bz else 0.0
    return out


def stats_of(trades: list[dict], bars: dict, seed_id: str, n_eff: float, block_weeks: int) -> dict:
    """stats_from_files on trades already read."""
    from . import card
    unit, s_ret = _units(trades)
    matched = Matched(bars, seed_id, unit, s_ret)
    trading_days = len(set(matched.days))
    xs = [_x(t, unit, s_ret) for t in trades]
    z: list[tuple[str, float, float]] = []
    for i, t in enumerate(trades):
        bz = matched.of(i, t, xs[i])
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
        raise Refused(e.text + " Nothing was frozen.")
    return {"unit_mode": unit, "unit_ret": s_ret, "stats": {"n_bt": f["n_bt"], "b_bt": f["B_bt"], "m_bt": f["m_bt"], "s2_bt": f["s2_bt"],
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


def weeks_note(rec: dict, family: str, home=None) -> str | None:
    """Said before the passkey: the weeks after this freeze can't be sent, because the licence row of a dataset the run was fingerprinted
    over keeps sums on this machine. The rows are read from the catalogue as it is today, so a source named since counts. None where
    the weeks may go, or where the catalogue no longer has a dataset."""
    from . import freeze
    from .courtintake import check_sources
    from .data import catalog
    leaves = (rec.get("manifest") or {}).get("leaves_used") or []
    rows = {}
    for ds in sorted({str(x).split(":", 1)[0] for x in leaves}):
        vs = catalog.versions(ds, home)
        if vs:
            rows[ds] = str(vs[-1].get("licence_row", "unknown"))
    kept = {}
    for ds, row in rows.items():
        try:
            check_sources([row])
        except Refused:
            kept[ds] = row
    if not kept:
        return None
    return (WEEKS_STAY.format(files=", ".join(f"{ds} ({row})" for ds, row in kept.items()))
            + (WEEKS_STATEMENT if family != freeze.OWN else "") + (WEEKS_SOURCE if set(kept.values()) == {"unknown"} else ""))


def normal_of(trades: list[dict], bars: dict, seed_sha: str) -> dict | None:
    """What normal looks like for the rule (normalrange.py), worked out and kept on this machine. The list doesn't say what a trade
    did to the account, so the range has no fall from a high."""
    from . import card, normalrange
    ts = card._bar_ts(bars)
    return normalrange.normal_range([{"exit": _iso_day(t["exit"]), "ret": t["ret"], "account": None} for t in trades],
                                    _iso_day(int(ts[0])), _iso_day(int(ts[-1])), int(seed_sha[:8], 16))


def _pending_file(a, asked: dict) -> Path:
    """Where the link of this one freeze is kept: the name is the hash of everything that was asked for."""
    return lab_dir(a.lab) / "pending-freezes" / (hashlib.sha256(canonical(asked)).hexdigest()[:24] + ".json")


def _pending(p: Path) -> dict:
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return rec if isinstance(rec, dict) and all(isinstance(rec.get(k), str) for k in ("local_id", "confirmation_id")) else {}


def _ask(server, args: dict, confirmation_id: str | None) -> dict:
    """freeze_strategy with the kept link, and once more without it when that link can't confirm any more."""
    ans = server.freeze_strategy({**args, "confirmation_id": confirmation_id} if confirmation_id else args)
    if confirmation_id and isinstance(ans, dict) and (ans.get("status") == "expired" or ans.get("reason") in LINK_GONE):
        ans = server.freeze_strategy(args)
    return ans if isinstance(ans, dict) else {}


def run(a, deps, params: dict) -> int:
    """`qwk rule-freeze`: b first, then the statistics, then the server; the local record only after it
    says "frozen"."""
    from . import card, freeze, normalrange
    p = freeze.norm_params(a.family, params)
    bars = card.read_bars(Path(a.bars)) if a.trades and a.bars else None
    listed = card.read_trades(Path(a.trades)) if bars else None
    trades = trades_of(listed, bars) if bars else []
    holds = [(t["exit"] - t["entry"]) / DAY_NS for t in trades]
    b = court.block_length(a.max_hold_days, list(holds or ()))
    if not all((a.study, a.commitment, a.trades, a.bars, a.symbol, a.timeframe)):
        raise Refused(NEEDS_INPUTS)
    if a.family != freeze.OWN:
        from . import rulevsyou
        other = rulevsyou.differs_from({"family": a.family, "params": p}, bars, listed)
        if other:
            raise Refused(NOT_THAT_RULE.format(family=a.family, params=json.dumps(p), other=other))
    basis = "max_hold" if a.max_hold_days is not None else ("p95_hold" if holds else "no holds given")
    commitment = read_commitment(a.commitment, a.lab)
    stay = weeks_note(commitment, a.family, deps.home)
    n_eff = max(1, int(a.versions or 1))
    waiting = _pending_file(a, {"study": a.study, "commitment": commitment["run_commitment"], "trades": file_sha256(Path(a.trades)),
                                "bars": file_sha256(Path(a.bars)), "symbol": a.symbol, "timeframe": a.timeframe, "family": a.family,
                                "params": p, "data_mode": a.data_mode, "block_weeks": b, "versions": n_eff, "decision": a.decision})
    kept = _pending(waiting)
    local_id = kept.get("local_id") or "fz-" + secrets.token_hex(6)  # it seeds the random entries: the same for the same freeze
    made = stats_of(trades, bars, local_id, n_eff, b)
    normal = normal_of(trades, bars, file_sha256(Path(a.trades)))
    args = payload(study=a.study, commitment=commitment, trades_path=Path(a.trades), symbol=a.symbol,
                   timeframe=a.timeframe, made=made, block_weeks=b, block_basis=basis, family=a.family, params=p,
                   data_mode=a.data_mode, local_id=local_id, n_eff=n_eff, decision=a.decision)
    server = deps.court_server
    try:
        if server is None:
            raise OSError("no server client")
        ans = _ask(server, args, kept.get("confirmation_id"))
    except OSError as e:
        print(NO_ANSWER if isinstance(e, NoAnswer) else NEEDS_SERVER, file=deps.out)
        return NOT_CHECKED
    except Refused as e:  # no key: nothing left the machine
        print(f"{NEEDS_SERVER} {e.text}", file=deps.out)
        return NOT_CHECKED
    if ans.get("status") in ("pending_confirmation", "pending") and isinstance(ans.get("confirmation_id"), str):
        waiting.parent.mkdir(parents=True, exist_ok=True)
        waiting.write_text(json.dumps({"local_id": local_id, "confirmation_id": ans["confirmation_id"]}) + "\n", encoding="utf-8")
        if a.json:
            print(json.dumps({**{k: ans.get(k) for k in ("status", "url", "expires_at", "verdict_estimate")}, "weeks_note": stay}, indent=1), file=deps.out)
            return NOT_CHECKED
        if ans.get("verdict_estimate"):
            print(ans["verdict_estimate"], file=deps.out)
        if stay:
            print(stay, file=deps.out)
        until = str(ans.get("expires_at") or "")[:16].replace("T", " ")
        print(CONFIRM.format(url=ans.get("url"), until=f"{until} UTC"), file=deps.out)
        return NOT_CHECKED
    if ans.get("status") != "frozen" or not isinstance(ans.get("freeze_id"), str):
        code = ans.get("reason") or ans.get("status") or "no_answer"
        if code == "freeze_off" or str(ans.get("message")).endswith("freeze_strategy not found"):  # the server's word where the tool isn't listed
            print(NOT_OFFERED, file=deps.out)
            return NOT_CHECKED
        print(f"{NEEDS_SERVER} The server said: {ans.get('message') or 'no answer'} ({code})", file=deps.out)
        return NOT_CHECKED
    if ans.get("withdrawn_at"):
        raise Refused(WITHDRAWN.format(on=str(ans["withdrawn_at"])[:10]))
    kept_here = [e for e in freeze.records(a.lab) if e.get("server_freeze_id") == ans["freeze_id"]]
    # the same freeze asked for again: the first record stays the one, for its id seeded what the server holds
    rec = kept_here[0] if kept_here else freeze.freeze_rule(a.family, p, a.data_mode, a.lab, holds_days=holds, max_hold_days=a.max_hold_days,
                             code_hash=commitment["code_hash"],
                             freeze_id=local_id, frozen_at=str(ans.get("frozen_at") or "")[:10] or None,
                             server={"server_freeze_id": ans["freeze_id"], "study_id": a.study, "normal_range": normal,
                                     "unit_mode": made["unit_mode"], "unit_ret": made["unit_ret"], "n_bt": made["stats"]["n_bt"]})
    normal = rec.get("normal_range") or normal
    waiting.unlink(missing_ok=True)
    note = freeze.NO_HOLDS_LINE if rec["block_basis"] == "no holds given" else None
    if a.json:
        print(json.dumps(dict(rec, block_note=note, weeks_note=stay, server_state=ans.get("state_text"), normal_text=normalrange.normal_text(normal)), indent=1), file=deps.out)
        return OK
    print(f"Frozen {ans['freeze_id']} on {rec['frozen_at']} on our server; the forward clock started there. "
          f"Your machine keeps its hashes as {rec['freeze_id']} "
          + ("(your own code: qwk verify-export)." if a.family == freeze.OWN else "(qwk pine render, qwk verify-export)."), file=deps.out)
    if ans.get("state_text"):
        print(f"State: {ans['state_text']}", file=deps.out)
    if stay:
        print(stay, file=deps.out)
    if note:
        print(note, file=deps.out)
    print(normalrange.normal_text(normal), file=deps.out)
    return OK
