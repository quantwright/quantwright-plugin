# SPDX-License-Identifier: MIT
"""`qwk kelly`: the Kelly formula on the SHRUNK claim only, at the multiples the user types.
General maths on the user's own numbers: a formula, not a size we suggest. Never on the raw mean; never lots, contracts
or money; no default multiple; rows stay in the order typed and none is marked."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from . import court, propreplay
from .tradelist import whole
from .util import OK, Refused

MIN_TRADES = 2
MIN_S2 = 1e-6          # court.py's "no spread, nothing to test" floor, in R squared

WARNINGS = [
    "A backtest overbets: the highest result among many tries overstates how much is really there.",
    "Kelly ignores a trailing drawdown rule: a firm's limit can end an account long before the formula's long run.",
]
READ_ON = ("Per trade: m, s2 and c are all per trade in R. c is the claim shrunk for the tries "
           "(court.py: c = m - sqrt(s2/n) * E_N). The figure is the fraction of "
           "equity risked per 1R: your typed multiple times c / s2. A formula on the numbers typed; it does not say what to do.")


def claim_inputs(r, tries: int) -> dict:
    """c's inputs from the trades in R, one block per trade: n = number of trades, m = mean R (sum Y / sum K, K = 1),
    s2 = sum (R - m)^2 / n (population variance of R per trade), N_eff = the tries (logged or typed). c = court.claim."""
    r = np.asarray(r, dtype=float)
    n = len(r)
    m = float(r.sum() / n)
    s2 = float(((r - m) ** 2).sum() / n)
    return {"n": n, "m_bt": m, "s2": s2, "tries": int(tries), "E_N": court.e_n(tries),
            "c": court.claim(m, s2, n, tries)}


def kelly(r, tries: int, multiples: list[float]) -> dict:
    k = claim_inputs(r, tries)
    if k["s2"] < MIN_S2:
        raise Refused("The trades in R have no spread, so there is nothing to compute. Nothing was computed.")
    c = k["c"]
    if c <= 0:
        rows = [{"multiple": x, "fraction_of_equity_per_1R": 0.0} for x in multiples]
        why = (f"Kelly on the shrunk estimate is 0: after allowing for {k['tries']} tries the claim c is "
               f"{c:.6g} R per trade, not above 0.")
    else:
        rows = [{"multiple": x, "fraction_of_equity_per_1R": x * c / k["s2"]} for x in multiples]
        why = None
    return {"kind": "kelly_on_the_shrunk_claim", "trades": k["n"], "tries": k["tries"], "E_N": k["E_N"],
            "claim_c": c, "per_trade_variance_s2": k["s2"], "rows": rows, "kelly_is_0_because": why,
            "warnings": list(WARNINGS), "read_on": READ_ON}


def add_parsers(sub) -> None:
    kl = sub.add_parser("kelly", help="the Kelly formula on the shrunk claim, at the multiples you type")
    kl.add_argument("--trades", required=True, help="your trades; needs the `risk` column (money risked per trade, "
                    "so profit and loss can be put in R; on a trade closed in parts, each row has the risk of its own size)")
    kl.add_argument("--kelly", required=True, help="multiples of the formula you type, e.g. 0.25,0.5: shown in the "
                    "order typed")
    kl.add_argument("--study", default="default")
    kl.add_argument("--tries-declared", type=int, help="versions you tried (typed by you)")
    kl.add_argument("--bars")
    kl.add_argument("--costs")
    kl.add_argument("--multiplier", type=float, help="point value, if qwk's contract table doesn't know the symbol")
    kl.add_argument("--lab")


def run(a, deps) -> int:
    from . import card, records
    from .costs import load_from as load_costs_from
    from .data import specs
    mults = propreplay.parse_levels(a.kelly)
    tr = card.read_trades(Path(a.trades))
    if len(whole(tr, tr["qty"])["rows"]) < MIN_TRADES:
        raise Refused("Kelly needs at least 2 trades. Nothing was computed.")
    if "risk" not in tr or not (tr["risk"] > 0).all():
        raise Refused("The trade list needs a `risk` column above 0 on every trade, to put results in R. "
                      "Nothing was computed.")
    logged = records.logged_tries(a.study, a.lab)
    typed = max(a.tries_declared or 0, records.declared_tries(a.study, a.lab) or 0) or None
    n = card.tries_block(logged, typed)["n"]
    if not n:
        raise Refused("Tries not logged. Type them (--tries-declared) so the claim can be shrunk for them. "
                      "Nothing was computed.")
    fut = specs.future(tr["symbol"][0]) if tr["symbol"] else None
    mult = a.multiplier if a.multiplier else (fut[1] if fut else 1.0)
    costs = load_costs_from(a.costs, a.lab)  # a missing --costs file is refused
    tr = whole(tr, card.net_pnl(tr, costs, card.read_bars(Path(a.bars)) if a.bars else None, mult))
    res = kelly(tr["net"] / tr["risk"], n, mults)
    print(json.dumps(res, indent=1), file=deps.out)
    return OK
