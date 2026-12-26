# SPDX-License-Identifier: MIT
"""A frozen rule on your machine, and its stamped code.

`qwk rule-freeze` makes the freeze on our server (courtfreeze.py) and, only once the server confirms it,
logs one `freeze` event in the lab's local log with the server's freeze id: the rule's family and parameters, a structure hash
(the family's logic) and a parameter hash (its typed values), the freeze date and the mode of the data it was
frozen on. `qwk pine render --frozen <id>` writes the rule as Pine (or NinjaScript, MQL5 or LEAN) with a header that
holds the freeze id, the two hashes and the date, and never a brand name, a link or a score. `qwk verify-export <file>`
reads the stamp back and says "matches freeze <id>" or "This file differs from freeze <id> (<which hash>)."

The parameter hash is recomputed from the defaults written in the code, so one changed default is named. The structure
hash is checked by rendering the family again from those defaults and comparing the code below the header.

A freeze is of the user's own code unless they say it is a rule the kit knows: then the structure hash is the hash of the
code, their file is the rule, and nothing is written out for them. One known rule exists so far, `ma_cross`: long while the `fast` average of the close is above the `slow` one, entered
and left at the bar's close, one position. 1R is `r_pct` percent of the entry price; it measures results and places
no stop. We place no order, and no model is in this path.
"""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from . import court
from .lab import graph
from .util import OK, PROBLEMS, Refused, canonical, iso, lab_dir, sha256_hex, utcnow

BY = "qwk rule-freeze"
NO_FREEZE = "Nothing to compare: freeze a rule first."
PROP_LINE = ("Many prop firms ban automated trading or require their approval. Check your firm's rules before "
             "running any exported rule on a prop account.")
NO_HOLDS_LINE = ("No holds given, so the forward check uses 1-week blocks. If trades are held longer than a week, "
                 "freeze again with --trades or --max-hold-days.")
ORDERS_LINE = "This code places real orders. Check your prop firm's rules. It has not been compiled or run."
FORMATS = ("pine", "ninjascript", "mql5", "lean")
EA_FORMATS = ("ninjascript", "mql5", "lean")  # the ones that place orders when run (the EA header line)
COMMENT = {"pine": "//", "ninjascript": "//", "mql5": "//", "lean": "#"}
EXT = {"pine": ".pine", "ninjascript": ".cs", "mql5": ".mq5", "lean": ".py"}

FAMILIES = {
    "ma_cross": {
        "rev": 1,
        "logic": ("long while SMA(close, fast) > SMA(close, slow); enter and exit at the bar's close; one position; "
                  "1R = r_pct percent of the entry price (measure only, no stop)"),
        "params": {"fast": (int, 10), "slow": (int, 30), "r_pct": (float, 1.0), "qty": (int, 1)},
    },
}
OWN = "own code"  # the default: any strategy; its structure hash is the code's own hash
OWN_NOT_WRITTEN = ("Freeze {id} is your own code, not a rule qwk knows how to write, so your file is the rule. Check a copy of it "
                   "against the freeze with `qwk verify-export <file>`. Nothing was written.")
OWN_NOT_REPLAYED = ("Freeze {id} is your own code; qwk can replay only the rules it knows ({known}). Nothing was compared. The "
                    "weeks of your own code come from a trade list: `qwk fills court --trades <file> --bars <file>`.")
_NUM = r"(?P<v>[-+0-9.eE]+)"


class Unreadable(Exception):
    pass


# ---- the freeze record (a `freeze` event in the lab's log) ----

def _root(lab) -> Path:
    return lab_dir(lab).parent


def norm_params(family: str, params: dict | None) -> dict:
    if family == OWN:
        return dict(params or {})  # the code's own settings, as the user wrote them
    fam = FAMILIES.get(family)
    if fam is None:
        raise Refused(f"No rule family {family!r} (known: {', '.join(FAMILIES)}). For your own strategy leave --family out. "
                      "Nothing was frozen.")
    given = dict(params or {})
    unknown = sorted(set(given) - set(fam["params"]))
    if unknown:
        raise Refused(f"{family} has no parameter {unknown[0]!r} (it has {', '.join(fam['params'])}). Nothing was frozen.")
    out = {}
    for name, (typ, default) in fam["params"].items():
        v = given.get(name, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or (typ is int and v != int(v)):
            raise Refused(f"{name} must be a {'whole ' if typ is int else ''}number. Nothing was frozen.")
        out[name] = typ(v)
    if out["fast"] < 1 or out["slow"] <= out["fast"] or out["r_pct"] <= 0 or out["qty"] < 1:
        raise Refused("Need 1 <= fast < slow, r_pct above 0 and qty of 1 or more. Nothing was frozen.")
    return out


def structure_hash(family: str, code_hash: str | None = None) -> str:
    if family == OWN:
        if not re.fullmatch(r"[0-9a-f]{64}", str(code_hash or "")):
            raise Refused("Your own code is frozen by its hash, from `qwk commitment make --code <file>`. Nothing was frozen.")
        return code_hash
    fam = FAMILIES[family]
    return sha256_hex(canonical({"family": family, "rev": fam["rev"], "logic": fam["logic"],
                                 "params": sorted(fam["params"])}))


def parameter_hash(params: dict) -> str:
    return sha256_hex(canonical(params))


def freeze_rule(family: str, params: dict | None = None, data_mode: int = 3, lab=None, now=None,
                holds_days=None, max_hold_days: float | None = None, freeze_id: str | None = None,
                frozen_at: str | None = None, server: dict | None = None, code_hash: str | None = None) -> dict:
    """Log one frozen rule and return its record. `data_mode` is the mode of the data it was frozen on (2: ours).

    The court's block length b is fixed here: the rule's maximum hold if it has one (`max_hold_days`),
    else the 95th-percentile of the in-sample holds (`holds_days`), in calendar days, rounded up to whole weeks and at
    least 1. `block_basis` says which was used; with neither, b is 1 week ("no holds given"), as for older freezes.
    b above 26 weeks is refused with the server's line, court.BLOCK_TOO_LONG, and nothing is frozen.
    `qwk rule-freeze` logs this only after the server's freeze_strategy said "frozen" (courtfreeze.py),
    with the server's freeze id and date in `server` and `frozen_at`, and its own id chosen before the call."""
    if data_mode not in (2, 3, 4):
        raise Refused("A rule is frozen on data of mode 2 (ours), 3 (yours) or 4 (Sim). Nothing was frozen.")
    p = norm_params(family, params)
    now = now or utcnow()
    holds = list(holds_days or ())
    basis = "max_hold" if max_hold_days is not None else ("p95_hold" if holds else "no holds given")
    b = court.block_length(max_hold_days, holds)
    if b > court.MAX_BLOCK_WEEKS:  # the server's cap and its exact line; nothing is logged
        raise Refused(court.BLOCK_TOO_LONG)
    body = {"by": BY, "freeze_id": freeze_id or "fz-" + secrets.token_hex(6), "rule": {"family": family, "params": p},
            "structure_hash": structure_hash(family, code_hash), "parameter_hash": parameter_hash(p),
            "frozen_at": frozen_at or iso(now)[:10], "data_mode": data_mode,
            "block_weeks": b, "block_basis": basis, **(server or {})}
    try:
        graph.append(_root(lab), "freeze", body)
    except graph.LogError as e:
        raise Refused(f"Couldn't log the freeze in the lab's graph ({e.text}). Nothing was frozen.")
    return body


def records(lab=None) -> list[dict]:
    return [e for e in graph.read(_root(lab)) if e.get("type") == "freeze" and e.get("by") == BY]


def find(freeze_id: str | None, lab=None) -> dict:
    """The freeze with this id (its local id or the server's), or the latest one. Raises Refused("Nothing to
    compare: freeze a rule first.")."""
    evs = records(lab)
    if freeze_id:
        evs = [e for e in evs if freeze_id in (e.get("freeze_id"), e.get("server_freeze_id"))]
    if not evs:
        raise Refused(NO_FREEZE)
    return evs[-1]


# ---- the code, in four formats ----
# Each parameter's default sits on one line of a fixed shape, so the stamp can be checked against the code.

_PARAM_LINE = {
    "pine": {"fast": 'fast = input.int({v}, "fast")', "slow": 'slow = input.int({v}, "slow")',
             "r_pct": 'rPct = input.float({v}, "rPct")', "qty": 'qty = input.int({v}, "qty")'},
    "ninjascript": {"fast": "Fast = {v};", "slow": "Slow = {v};", "r_pct": "RPct = {v};", "qty": "Qty = {v};"},
    "mql5": {"fast": "input int Fast = {v};", "slow": "input int Slow = {v};", "r_pct": "input double RPct = {v};",
             "qty": "input double Qty = {v};"},
    "lean": {"fast": "FAST = {v}", "slow": "SLOW = {v}", "r_pct": "R_PCT = {v}", "qty": "QTY = {v}"},
}

_BODY = {
    "pine": """//@version=6
strategy("Frozen rule", overlay=true, process_orders_on_close=true, commission_type=strategy.commission.cash_per_contract, commission_value=0, slippage=0)
// Costs: commission_value and slippage above are 0, so no costs are taken. A result with no costs overstates the rule:
// set your own commission (per contract or share) and slippage (in ticks) above, or in the Properties tab, before you read any figure.
// Fills: turn on Bar Magnifier (now Bar detalization) when a stop or a target can be hit inside one bar; this rule places
// neither and trades at the bar's close, so it changes nothing here.
// 1R is rPct percent of the entry price. It measures results; the rule places no stop.
{params}
// The test window as inputs: the in-sample years, then the held-out years. Look at the held-out years once.
fromDate = input.time(timestamp("1970-01-01T00:00:00"), "In-sample from", group = "Window")
heldOutFrom = input.time(timestamp("2100-01-01T00:00:00"), "Held-out (out-of-sample) from", group = "Window")
runHeldOut = input.bool(false, "Run the held-out years instead (one look)", group = "Window")
inWindow = runHeldOut ? time >= heldOutFrom : time >= fromDate and time < heldOutFrom
longOn = ta.sma(close, fast) > ta.sma(close, slow)
if inWindow and longOn and strategy.position_size == 0
    strategy.entry("L", strategy.long, qty=qty)
if strategy.position_size > 0 and (not longOn or not inWindow)
    strategy.close("L")
""",
    "ninjascript": """using NinjaTrader.Cbi;
using NinjaTrader.NinjaScript.Indicators;

namespace NinjaTrader.NinjaScript.Strategies
{
    public class FrozenRule : Strategy
    {
        // 1R is RPct percent of the entry price. It measures results; the rule places no stop.
        // Fills: decided at a bar's close, filled at the next bar's open. The frozen rule trades at the close itself.
        private int Fast; private int Slow; private double RPct; private int Qty;
        private SMA fastMa; private SMA slowMa;

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                {params}
                Name = "FrozenRule";
                Calculate = Calculate.OnBarClose;
                EntriesPerDirection = 1;
                IsExitOnSessionCloseStrategy = false; // true, NinjaTrader's default, closes every trade at the session's end
            }
            else if (State == State.DataLoaded)
            {
                fastMa = SMA(Fast);
                slowMa = SMA(Slow);
            }
        }

        protected override void OnBarUpdate()
        {
            if (CurrentBar < Slow) return;
            bool longOn = fastMa[0] > slowMa[0];
            if (longOn && Position.MarketPosition == MarketPosition.Flat) EnterLong(Qty, "L");
            if (!longOn && Position.MarketPosition == MarketPosition.Long) ExitLong("L");
        }
    }
}
""",
    "mql5": """#property strict
#include <Trade/Trade.mqh>
// 1R is RPct percent of the entry price. It measures results; the rule places no stop.
// Fills: decided at a bar's close, filled on the first tick of the next bar. The frozen rule trades at the close itself.
// Run it on a symbol nothing else trades: it takes any open position there for its own and closes it.
{params}
CTrade trade;
int fastH, slowH;
datetime lastBar = 0;

int OnInit()
{
   fastH = iMA(_Symbol, _Period, Fast, 0, MODE_SMA, PRICE_CLOSE);
   slowH = iMA(_Symbol, _Period, Slow, 0, MODE_SMA, PRICE_CLOSE);
   return(INIT_SUCCEEDED);
}

void OnTick()
{
   datetime t = iTime(_Symbol, _Period, 0);
   if(t == lastBar) return;
   lastBar = t;
   double f[1], s[1];
   if(CopyBuffer(fastH, 0, 1, 1, f) < 1 || CopyBuffer(slowH, 0, 1, 1, s) < 1) return;
   bool longOn = f[0] > s[0];
   bool flat = !PositionSelect(_Symbol);
   if(longOn && flat) trade.Buy(Qty, _Symbol);
   if(!longOn && !flat) trade.PositionClose(_Symbol);
}
""",
    "lean": """from AlgorithmImports import *

# 1R is R_PCT percent of the entry price. It measures results; the rule places no stop.
# Fills: decided at a bar's close, filled at the next open. The frozen rule trades at the close itself.
{params}


class FrozenRule(QCAlgorithm):
    def initialize(self):
        self.sym = self.add_equity("SPY", Resolution.DAILY).symbol
        self.fast_ma = self.sma(self.sym, FAST)
        self.slow_ma = self.sma(self.sym, SLOW)

    def on_data(self, data):
        if not self.slow_ma.is_ready:
            return
        long_on = self.fast_ma.current.value > self.slow_ma.current.value
        if long_on and not self.portfolio[self.sym].invested:
            self.market_order(self.sym, QTY)
        if not long_on and self.portfolio[self.sym].invested:
            self.liquidate(self.sym)
""",
}
_INDENT = {"pine": "", "ninjascript": " " * 16, "mql5": "", "lean": ""}


def _fmt(v) -> str:
    return repr(v)


def _body(fmt: str, params: dict) -> str:
    lines = [_PARAM_LINE[fmt][k].format(v=_fmt(params[k])) for k in ("fast", "slow", "r_pct", "qty")]
    joined = ("\n" + _INDENT[fmt]).join(lines)
    return _BODY[fmt].replace("{params}", joined)


def header(fmt: str, rec: dict) -> str:
    c = COMMENT[fmt]
    lines = [f"freeze {rec['freeze_id']}", f"structure {rec['structure_hash']}",
             f"parameters {rec['parameter_hash']}", f"frozen {rec['frozen_at']}", PROP_LINE]
    if fmt in EA_FORMATS:
        lines.append(ORDERS_LINE)
    return "".join(f"{c} {x}\n" for x in lines)


def render(rec: dict, fmt: str = "pine") -> str:
    """The frozen rule as code, header first. The header never names the maker, a link or a score."""
    if fmt not in FORMATS:
        raise Refused(f"No export format {fmt!r} (known: {', '.join(FORMATS)}). Nothing was written.")
    if rec["rule"]["family"] == OWN:
        raise Refused(OWN_NOT_WRITTEN.format(id=rec["freeze_id"]))
    return header(fmt, rec) + "\n" + _body(fmt, rec["rule"]["params"])


# ---- reading a stamp back ----

def sniff(text: str) -> str:
    if "//@version" in text:
        return "pine"
    if "NinjaTrader" in text:
        return "ninjascript"
    if "#property" in text or "OnTick" in text:
        return "mql5"
    if "QCAlgorithm" in text:
        return "lean"
    raise Unreadable


def read_stamp(text: str) -> tuple[str, dict, str]:
    """(format, the stamped fields, the code below the header). Raises Unreadable."""
    fmt = sniff(text)
    c = re.escape(COMMENT[fmt])
    head, _, body = text.partition("\n\n")
    got = {}
    for key, pat in (("freeze_id", r"fz-[0-9a-f]+"), ("structure_hash", r"[0-9a-f]{64}"),
                     ("parameter_hash", r"[0-9a-f]{64}"), ("frozen_at", r"\d{4}-\d\d-\d\d")):
        word = {"freeze_id": "freeze", "structure_hash": "structure", "parameter_hash": "parameters",
                "frozen_at": "frozen"}[key]
        m = re.search(rf"^{c} {word} ({pat})$", head, re.M)
        if not m:
            raise Unreadable
        got[key] = m.group(1)
    return fmt, got, body


def read_defaults(fmt: str, body: str) -> dict:
    out = {}
    for name, (typ, _) in FAMILIES["ma_cross"]["params"].items():
        pat = re.escape(_PARAM_LINE[fmt][name]).replace(re.escape("{v}"), _NUM)
        hits = re.findall(rf"^\s*{pat}$", body, re.M)
        if len(hits) != 1:
            raise Unreadable
        try:
            x = float(hits[0])
        except ValueError:
            raise Unreadable
        out[name] = int(x) if typ is int and x == int(x) else x  # a fractional default stays fractional: it differs
    return out


def verify_export(path: Path | list, lab=None) -> tuple[int, str]:
    """(exit code, the one line). Exit 0 matches, 1 differs, and Refused (2) when no stamp can be read. The files of a
    freeze of the user's own code carry no stamp: their hash is the freeze's."""
    paths = [Path(p) for p in (path if isinstance(path, list) else [path])]
    p = paths[0]
    own = {r["structure_hash"]: r["freeze_id"] for r in records(lab) if r["rule"]["family"] == OWN}
    if own and all(q.is_file() for q in paths):
        from . import commitment
        fid = own.get(commitment.code_hash(paths))
        if fid:
            return OK, f"matches freeze {fid} (your own code, unchanged)"
    try:
        text = p.read_text(encoding="utf-8")
        fmt, stamp, body = read_stamp(text)
        defaults = read_defaults(fmt, body)
    except (OSError, UnicodeDecodeError, Unreadable):
        raise Refused(f"Couldn't read a freeze stamp in {p.name}. " + (
            "It isn't the code of a freeze in this lab either (a freeze of several files is checked with all of them)."
            if own else "Nothing was compared."))
    fid = stamp["freeze_id"]
    named = []
    if parameter_hash(defaults) != stamp["parameter_hash"]:
        named.append("parameter hash")
    try:
        rec = find(fid, lab)
    except Refused:
        rec = None
    if rec:
        if rec["parameter_hash"] != stamp["parameter_hash"] and "parameter hash" not in named:
            named.append("parameter hash")
        if rec["structure_hash"] != stamp["structure_hash"]:
            named.append("structure hash")
    again = _body(fmt, defaults)
    if again != body and "structure hash" not in named:
        named.append("structure hash")
    if named:
        return PROBLEMS, f"This file differs from freeze {fid} ({' and '.join(named)})."
    if rec is None:
        return OK, f"matches freeze {fid} (the stamp and the code agree; this lab has no record of that freeze to check against)"
    return OK, f"matches freeze {fid}"
