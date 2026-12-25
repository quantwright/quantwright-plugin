# SPDX-License-Identifier: MIT
"""`qwk import tv-csv`: your own TradingView "List of trades", read in place on your machine.

The five lines, enforced here: (1) local only, nothing is sent anywhere; (2) read in place: no copy, no archive, no
catalogue entry, nothing written under ~/.qwk or anywhere else; (3) never used to train, evaluate or benchmark a model;
(4) no forecast of passing and no ruin odds, and no futures symbol on any exchange is computed; prop replay only with
--prop, on non-futures files, as counts out of N; (5) personal
accounts only. The agent gets the card (aggregates), never the rows.

The same mode answers "same rule, two platforms": `--compare <your trade list>` counts where your own
backtest and the TradingView list differ, labelled "platform backtest", printed and never saved.
"""
from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path

from . import analysis, stats
from .costs import load_from as load_costs_from
from .util import Refused, lab_dir

SAFE_WORDING = (
    "Optional. If you download your own Strategy Tester 'List of trades' from TradingView (a feature of your "
    "TradingView plan, 'for further analysis'), `qwk` can read that file on your computer and show you more statistics "
    "from it. The file stays where it is; `qwk` keeps no copy, doesn't pass its rows to your AI assistant, and sends "
    "nothing from it to QuantWright or anyone else. Use your own exports, for your own personal research. TradingView's "
    "terms apply to the file; we can't change them. `qwk` runs prop-firm replays on it only when you ask with --prop (profit target and "
    "drawdown limit only), and only on non-futures files (a file it recognises as futures is refused): each risk level you type is shown as 'X of N simulated "
    "paths passed', a count, never a forecast. Ruin odds are not run on TradingView data.")
LABEL = "computed on your TradingView export, on your machine"
AS_LISTED = ("These figures take the trades as listed. They can't show whether the script looks into the future or repaints, so a high figure is "
             "no proof. If you have the script, `qwk lint <file>` looks for known look-ahead patterns in it.")
CME_TEXT = ("Futures: these statistics stay in Pine (TradingView's terms). Run the Lens on your chart instead. "
            "Nothing was computed.")
BUSINESS_TEXT = "TradingView exports are read only for personal accounts. Nothing was computed."
CHART_HELD = ("tv-chart isn't available: qwk doesn't read TradingView chart exports. Nothing was read. "
              "Use the List of trades with `qwk import tv-csv`.")
# Futures on any exchange are refused, by the symbol you type and by the exchange and symbol in the
# file name TradingView gives the export; never by the strategy's name or the export's date.
_FUT_ONLY = "CME|CBOT|NYMEX|COMEX|EUREX|ICEUS|ICEEUR|ICE|OSE|CFE|ASX24|NSE_FO|TFEX"  # exchanges that list futures and no stocks
_FUT_TYPED = re.compile(rf"(?:^|[^A-Z0-9_:])(?:{_FUT_ONLY})[_:\s]+\S")
_FUT_FILE = re.compile(rf"(?:^|_)(?:{_FUT_ONLY})(?:_MINI)?(?:_DLY?)?$")
# Here a bare CL or ES is a stock (Colgate, Eversource). NSE, HKEX, SGX, MOEX and the like list both, so they are not in it.
_STOCKS = re.compile(r"(?:^|_)(?:NYSE|NASDAQ|AMEX|NYSEARCA|NYSE_ARCA|ARCA|BATS|CBOE|IEX|OTC|TSX|TSXV|NEO|CSE|LSE|LSIN|XETR|FWB|SWB|GETTEX|"
                     r"TRADEGATE|SIX|MIL|BME|VIE|OMXSTO|OMXCOP|OMXHEX|ASX|TSE)(?:_DLY?)?$")
# The exchanges that list both, each with the roots of its own futures: a contract on one is refused; the bare name is the index or
# share there, and the answer says it was read as that.
_BOTH = {e: set(roots.split()) for e, roots in {
    "NSE": "NIFTY BANKNIFTY FINNIFTY MIDCPNIFTY NIFTYNXT50 USDINR EURINR GBPINR JPYINR", "BSE": "SENSEX BANKEX",
    "HKEX": "HSI MHI HHI MCH HTI CUS", "SGX": "CN NK NU TWN IN GIN FEF UC KU IU", "KRX": "K2I", "MOEX": "SI RI MX BR GD NG",
    "BMFBOVESPA": "WIN WDO IND DOL BGI CCM ICF DI1", "EURONEXT": "FCE MFC FTI EBM ECO EMA BXF"}.items()}
# Futures roots by name, beside the contract-spec table's (data/specs.py), which has a multiplier for each and feeds the card. Left out:
# roots whose code reads like another symbol (ICE's cocoa C: CH20 is the Swiss 20 index).
_EUREX = set("FDAX FDXM FDXS FESX FSXE FSMI FTDX FGBL FGBM FGBS FGBX FBTP FBTS FOAT".split())
_ROOTS = _EUREX | set((
    "EMD NKD NIY ZT UB TN ZQ SR1 SR3 GE 6J 6A 6C 6S 6N 6M 6L M6E M6B M6A PL PA SIL MHG QO QI RB HO BZ QM QG MNG ZC ZS ZW ZL ZM ZO ZR KE "
    "XC XK XW MZC MZS MZW MZL MZM LE HE GF DC LBR BTC MBT ETH MET VX VXM "  # CME Group, Cboe
    "KC CC CT SB OJ DX MFS MME RS BRN WBS ULS TFM ECF SO3 RC Z R I W G "  # ICE
    "NK225 NK225M NK225MC TOPIX TOPIXM JGBL AP XT YT IR IB").split()).union(*_BOTH.values())  # OSE, ASX
# A contract: root, month letter, year. Two digits mean 1990 to 2039, so an index named by its size (ESX50, CN50) is none.
_CODE = re.compile(r"(?P<root>[A-Z0-9]+)[FGHJKMNQUVXZ](?P<year>20\d\d|[0-39]\d|\d)")
_TV_NAME = re.compile(r"^(?P<strategy>.+?)_(?P<exchange>[A-Z0-9_]+)_(?P<symbol>[A-Z0-9.!]+)_\d{4}-\d{2}-\d{2}", re.I)


# The columns read_list needs, as a refusal names them (TradingView's older name, then its December 2026 one).
COLUMN_NAMES = {"n": "Trade # (or Trade number)", "type": "Type", "signal": "Signal",
                "time": "Date/Time (or Date and time)", "pnl": "Net P&L (or Net PnL)"}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _num(s: str) -> float:
    t = s.strip().replace(",", "").replace("−", "-")
    try:
        return float(t)
    except ValueError:
        return math.nan


def _rows(path: Path) -> list[list[str]]:
    if path.suffix.lower() in (".xlsx", ".xls"):
        try:
            from python_calamine import CalamineWorkbook  # the kit list's Excel reader, read in memory only
        except ImportError:
            raise Refused("Reading the report XLSX needs python-calamine (pip install python-calamine), or export "
                          "the List of trades as CSV. Nothing was computed.")
        wb = CalamineWorkbook.from_path(str(path))
        name = next((n for n in wb.sheet_names if _norm(n) == "listoftrades"), None)
        if name is None:
            raise Refused("This doesn't look like a TradingView export (no 'List of trades' sheet). Try `qwk data add`.")
        return [[str(c) for c in r] for r in wb.get_sheet_by_name(name).to_python()]
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    first = text.split("\n", 1)[0]
    delim = max([",", ";", "\t"], key=first.count)
    return list(csv.reader(io.StringIO(text), delimiter=delim))


def _col(h: list[str], *names) -> int:
    hn = [_norm(x) for x in h]
    for n in names:
        for i, x in enumerate(hn):
            if x == n or (n.endswith("*") and x.startswith(n[:-1])):
                return i
    return -1


def read_list(path: Path) -> list[dict]:
    """The round trips in memory: entry/exit time, side, price, qty, net P&L. Never written anywhere."""
    rows = [r for r in _rows(Path(path)) if any(c.strip() for c in r)]
    if not rows:
        raise Refused("This doesn't look like a TradingView export (the file is empty). Try `qwk data add`.")
    h = rows[0]
    c = {"n": _col(h, "trade", "tradenumber"), "type": _col(h, "type"),
         "time": _col(h, "datetime", "dateandtime"), "price": _col(h, "price*"),
         "qty": _col(h, "positionsizeqty", "sizeqty", "contracts", "quantity", "qty"),
         "pnl": _col(h, "netpl*", "netpnl*", "profit*"), "signal": _col(h, "signal")}
    miss = [k for k in ("n", "type", "signal", "time", "pnl") if c[k] < 0]
    if {"n", "type", "signal"} <= set(miss):  # none of a trade list's own columns: likely market data
        raise Refused("This doesn't look like a TradingView export (no Trade #, Type or Signal column). "
                      "For market data, try `qwk data add`.")
    if miss:  # a trade list missing a column: name it (a fixed list of names sent the agent to the wrong one)
        raise Refused("This TradingView list of trades has " +
                      ", ".join(f"no {COLUMN_NAMES[k]} column" for k in miss) + ". Nothing was computed.")
    trips: dict = {}
    for r in rows[1:]:
        def g(k):
            return r[c[k]] if 0 <= c[k] < len(r) else ""
        typ = g("type").strip().lower()
        t = trips.setdefault(g("n").strip(), {})
        if typ.startswith("entry"):
            t.update(side="long" if "long" in typ else "short", entry_time=g("time").strip(),
                     entry_price=_num(g("price")), qty=_num(g("qty")) if c["qty"] >= 0 else 1.0)
        elif typ.startswith("exit"):
            t.update(exit_time=g("time").strip(), exit_price=_num(g("price")), pnl=_num(g("pnl")))
    out = [t for t in trips.values() if "entry_time" in t and "exit_time" in t and math.isfinite(t.get("pnl", math.nan))]
    out.sort(key=lambda t: (t["exit_time"], t["entry_time"]))
    if not out:
        raise Refused("This TradingView export has no closed trades. Nothing was computed.")
    return out


def _future(exchange: str, symbol: str) -> str:
    """'contract', 'unsure' (a stock's ticker is written the same way), 'spot' (an index or share named like a future) or ''."""
    from .data import specs
    if re.search(r"\d!", symbol):
        return "contract"
    stem = symbol.split(".")[0]
    c = _CODE.fullmatch(stem)
    if c and (len(c["year"]) == 4 or (len(c["year"]) == 2 and (c["root"] in specs.FUTURES or c["root"] in _ROOTS))):
        return "contract"
    if _STOCKS.search(exchange):  # a bare root is the stock, and so is a one-digit year (XETR:SIX2 is Sixt)
        return ""
    roots = _BOTH.get(re.sub(r"_DLY?$", "", exchange).rsplit("_", 1)[-1])
    if roots is not None:
        return "contract" if c and c["root"] in roots else "spot" if stem in roots else ""
    return "unsure" if stem in specs.FUTURES or stem in _EUREX or (c and c["root"] in specs.FUTURES) else ""


def _refuse_futures(path: Path, symbol: str | None) -> tuple[str, str | None]:
    """The symbol, and a note when its name is also a future's."""
    m = _TV_NAME.match(Path(path).stem)
    if not (symbol or m):
        raise Refused("Not checked: qwk can't tell the symbol from the file name. Add --symbol <what the strategy "
                      "traded>. Nothing was computed.")
    file_exchange, file_symbol = (m["exchange"].upper(), m["symbol"].upper()) if m else ("", "")
    exchange, _, sym = (symbol or "").strip().upper().rpartition(":")
    if not exchange and sym in ("", file_symbol):  # nothing typed, or the file's own symbol: the file says the exchange
        exchange, sym = file_exchange, file_symbol
    kind = _future(exchange.strip(), sym.strip())
    if _FUT_TYPED.search((symbol or "").upper()) or _FUT_FILE.search(file_exchange) or _future(file_exchange, file_symbol) == "contract":
        kind = "contract"
    if kind == "unsure":
        raise Refused(f"{CME_TEXT} If {sym} is a stock here, name its exchange: --symbol NYSE:{sym}.")
    if kind == "contract":
        raise Refused(CME_TEXT)
    note = (f"{sym.strip()} was read as the index or share of that name, not as a futures contract: no contract size or futures costs are "
            "applied.") if kind == "spot" else None
    return symbol or m["symbol"], note


def _account(account: str | None, lab) -> None:
    if account is None:
        try:
            from .lab.common import read_lab
            account = (read_lab(lab_dir(lab).parent) or {}).get("tradingview_account")
        except Exception:  # noqa: BLE001 - an unreadable lab file means "not said"
            account = None
    if account is None:
        raise Refused("Say whether this TradingView account is personal: --account personal (or business). "
                      "Nothing was computed.")
    if str(account).lower() != "personal":
        raise Refused(BUSINESS_TEXT)


def tv_csv(path: Path, *, symbol: str | None = None, account: str | None = None, tries_declared: int | None = None,
           costs_path: Path | None = None, lab=None, compare: Path | None = None,
           tolerance_minutes: float = 1.0, prop=None) -> dict:
    """`prop` is (propreplay.Rules, risk multiples) for `--prop`: counts out of N, nothing saved or sent."""
    path = Path(path)
    _account(account, lab)
    sym, read_as = _refuse_futures(path, symbol)
    trips = read_list(path)
    costs = load_costs_from(costs_path, lab)  # a missing --costs file is refused
    pnl = []
    for t in trips:
        p = t["pnl"]
        if costs and not costs.costs_included and math.isfinite(t.get("entry_price", math.nan)):
            q = t["qty"] if math.isfinite(t["qty"]) else 1.0
            p -= costs.per_side(t["entry_price"], q, 1.0) + costs.per_side(t["exit_price"], q, 1.0)
        pnl.append(p)
    n_tries = tries_declared if tries_declared and tries_declared > 0 else None
    summ = stats.per_trade_summary(pnl, n_tries or 1)
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    eq = [0.0]
    for p in pnl:
        eq.append(eq[-1] + p)
    peak, mdd = 0.0, 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = min(mdd, v - peak)
    card = {
        "label": LABEL, "mode": 1, "saved": False, "symbol": sym, **({"read_as": read_as} if read_as else {}),
        "costs": costs.text() if costs else "Fills and costs as in your TradingView export; not checked.",
        "trades": len(pnl), "net": sum(pnl), "win_rate": len(wins) / len(pnl),
        "profit_factor": (sum(wins) / -sum(losses)) if losses else None, "average_trade": sum(pnl) / len(pnl),
        "max_drawdown": mdd, "max_losing_streak": analysis.max_losing_streak(pnl),
        "longest_underwater_trades": analysis.longest_underwater(pnl),
        "sharpe_per_trade": summ["sharpe_per_trade"] if summ else None, "psr": summ["psr"] if summ else None,
        "dsr": summ["dsr"] if (summ and n_tries) else None, **({"psr_dsr_note": AS_LISTED} if summ else {}),
        "tries": {"typed": n_tries, "text": f"{n_tries} typed by you" if n_tries else
                  "not logged: type your tries (--tries-declared) to see the deflated Sharpe"},
        "not_computed": "prop replay (a count of simulated paths that passed, never a forecast) and ruin odds (not run on TradingView data)",
        "note": SAFE_WORDING,
    }
    if prop:  # only reached for a non-futures personal export (the refusals above run first)
        from . import propreplay
        card["prop_replay"] = propreplay.grid(pnl, prop[0], prop[1], len(pnl))
        card["not_computed"] = "ruin odds (not computed on TradingView data); the prop replay is a count of simulated paths that passed, never a forecast"
    if compare is not None:
        card["platform_backtest"] = compare_lists(trips, Path(compare), tolerance_minutes)
    return card


def _ts(s: str) -> float:
    import datetime as dt
    s = s.strip().replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(s[:19], fmt).replace(tzinfo=dt.timezone.utc).timestamp() / 60
        except ValueError:
            pass
    raise Refused("A time in the file isn't year first (YYYY-MM-DD HH:MM). Nothing was computed.")


def compare_lists(tv: list[dict], yours: Path, tolerance_minutes: float = 1.0) -> dict:
    """Same rule, two platforms: counts and differences only, no row of either list."""
    from . import card as cardmod
    tr = cardmod.read_trades(Path(yours))
    mine = [{"entry": float(a) / 60e9, "exit": float(b) / 60e9, "side": "long" if s > 0 else "short",
             "pnl": float(p)} for a, b, s, p in zip(tr["entry_ts"], tr["exit_ts"], tr["side"],
                                                    cardmod.net_pnl(tr, None, None, 1.0))]
    theirs = [{"entry": _ts(t["entry_time"]), "exit": _ts(t["exit_time"]), "side": t["side"], "pnl": t["pnl"]}
              for t in tv]
    used, pairs = set(), []
    for t in theirs:
        best = None
        for j, m in enumerate(mine):
            if j in used or m["side"] != t["side"]:
                continue
            d = abs(m["entry"] - t["entry"])
            if d <= tolerance_minutes and (best is None or d < best[0]):
                best = (d, j)
        if best:
            used.add(best[1])
            pairs.append((t, mine[best[1]]))
    exit_diff = sorted(m["exit"] - t["exit"] for t, m in pairs)
    pnl_diff = [m["pnl"] - t["pnl"] for t, m in pairs]

    def med(xs):
        return None if not xs else (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2)
    return {
        "label": "platform backtest: your own backtest against the TradingView list of the same rule",
        "matched": len(pairs), "only_on_tradingview": len(theirs) - len(pairs), "only_in_yours": len(mine) - len(used),
        "exits_later_in_yours": sum(1 for x in exit_diff if x > tolerance_minutes),
        "exits_earlier_in_yours": sum(1 for x in exit_diff if x < -tolerance_minutes),
        "median_exit_difference_minutes": med(exit_diff),
        "pnl_difference_total": sum(pnl_diff) if pnl_diff else 0.0,
        "match_rule": f"same side, entries within {tolerance_minutes:g} minute(s)",
        "text": "Your record shows where the two platforms' trades differ; counts only, nothing saved.",
    }
