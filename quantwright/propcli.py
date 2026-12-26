# SPDX-License-Identifier: MIT
"""The command line for the sizing and risk grid, the card's `prop_pass` series and
`qwk import tv-csv --prop`. The maths is in propreplay.py."""
from __future__ import annotations

import json
from pathlib import Path

from . import propreplay
from .tradelist import whole
from .util import OK, Refused

HELP_LEVELS = "risk multiples you type, e.g. 0.5,1,2: your trades' size times each; shown in the order typed"


def add_rule_args(p, with_levels: bool = True) -> None:
    p.add_argument("--prop", metavar="FIRM", help="the firm: its dated rules are read from a local file "
                   "(--prop-rules, default .quant/prop-rules.toml)")
    p.add_argument("--prop-account", help="which account of the firm, if it has more than one")
    p.add_argument("--prop-rules", help="a TOML file of [[preset]] rows: firm, account, rule_version, checked_on, "
                   "drawdown, target, trailing, lock")
    p.add_argument("--prop-drawdown", type=float, help="the firm's drawdown limit, in the firm's dollars")
    p.add_argument("--prop-target", type=float, help="the firm's profit target, in the firm's dollars")
    p.add_argument("--prop-trailing", choices=["trailing", "static"], help="does the limit follow your best equity?")
    p.add_argument("--prop-lock", type=float, help="the trailing level stops rising this far above the start")
    if with_levels:
        p.add_argument("--risk-levels", help=HELP_LEVELS)


def wanted(a) -> bool:
    return bool(getattr(a, "prop", None) or getattr(a, "prop_target", None) is not None
                or getattr(a, "prop_drawdown", None) is not None)


def rules_from_args(a) -> propreplay.Rules:
    return propreplay.rules_from(firm=a.prop, account=a.prop_account,
                                 rules_file=Path(a.prop_rules) if a.prop_rules else None,
                                 drawdown=a.prop_drawdown, target=a.prop_target, trailing=a.prop_trailing,
                                 lock=a.prop_lock, daily=getattr(a, "prop_daily", None), lab=getattr(a, "lab", None))


def run(a, deps) -> int:
    """Three commands: `risk-grid`, `card --json` with rules typed, `import tv-csv --prop`."""
    out = deps.out
    rules = rules_from_args(a)
    levels = propreplay.parse_levels(getattr(a, "risk_levels", None))
    if a.cmd == "risk-grid":
        from . import card
        from .costs import load_from as load_costs_from
        from .data import specs
        tr = card.read_trades(Path(a.trades))
        if len(tr["entry_ts"]) == 0:
            raise Refused("The trade list is empty. Nothing was computed.")
        fut = specs.future(tr["symbol"][0]) if tr["symbol"] else None
        mult = a.multiplier if a.multiplier else (fut[1] if fut else 1.0)
        costs = load_costs_from(a.costs, a.lab)  # a missing --costs file is refused
        net = card.net_pnl(tr, costs, card.read_bars(Path(a.bars)) if a.bars else None, mult)
        closed = whole(tr, net)
        days, tied = propreplay.by_day(tr, net) if rules.daily else (closed["parts"], False)
        print(json.dumps(propreplay.grid(days, rules, levels, len(closed["parts"]), tied), indent=1), file=out)
        return OK
    if a.cmd == "card":
        from . import card
        print(card.dumps(card.from_args(a, prop={"rules": rules, "levels": levels})), file=out)
        return OK
    from . import tvread
    res = tvread.tv_csv(Path(a.file), symbol=a.symbol, account=a.account, tries_declared=a.tries_declared,
                        costs_path=Path(a.costs) if a.costs else None, lab=a.lab,
                        compare=Path(a.compare) if a.compare else None, tolerance_minutes=a.tolerance_minutes,
                        prop=(rules, levels))
    print(json.dumps(res, indent=1), file=out)
    return OK
