# SPDX-License-Identifier: MIT
"""What the figures in a dated row are called, and whether the row is one of a copied price series. Hooks h2 and h3 ask it, through tvshape, once TradingView returned data in the session.

A figure is named by its column's header, by its key, or by the words beside it; without any of those, by what holds the table: a
variable, a field, a title. Then:
- a price, a volume or an indicator's value is a price series, whatever else the row says;
- a return, an equity or anything cumulative is one too, unless the row holds a run id or a range of a month or more;
- a result, a fee, a deposit, a setting or a count is not;
- a figure with no name: in a call it counts as one; in a file only when the dates are spaced like bars;
- the name of a market (MARKETS, or a symbol the session asked TradingView for) names no figure. Any other word in every row, a variable or a
  column in capitals does: in a file that is a note, in a call it stops as before.
"""
from __future__ import annotations

import datetime as dt
import re

MONTH_DAYS = 28
_B, _E = r"(?<![A-Za-z])(?:", r")(?![A-Za-z])"
# Legal's list A. The words around an indicator's name may make it a setting ("RSI length", "stop 2.5 ATR").
_PRICE = re.compile(_B + r"opens?|highs?|lows?|closes?|closing|ohlcv?|prices?|px|bids?|asks?|last|mid|vwap|volumes?|open interest" + _E, re.I)
_INDICATOR = re.compile(_B + r"[sew]ma|rsi|atr|macd|volatility|yields?|spreads?|funding|cot|vix" + _E, re.I)
_SETTING = re.compile(_B + r"length|len|periods?|look ?backs?|windows?|fast|slow|mult|multiplier|thresholds?|limit|target|filter|cap|"
                      r"stops?|trail|settings?|params?|parameters?|factor" + _E, re.I)
# List B: day by day these give the price's path back.
_PATH = re.compile(_B + r"returns?|rets?|cagr|changes?|chg|growth|draw ?downs?|equity|balances?|nav|p ?& ?l|p ?/ ?l|pnl|profits?|gains?|cumulative|cum|"
                   r"cumsum|rebased|indexed|normali[sz]ed" + _E, re.I)
# Fine alone, taken out before the lists above are asked.
_RESULT = (r"sharpe|sortino|calmar|profit factor|win ?rates?|hit ?rates?|max(?:imum)? ?(?:draw ?downs?|dd)|mdd|expectancy|turnover|"
           r"fees?|commissions?|costs?|slippage|deposits?|withdrawals?|transfers?|rent|tax(?:es)?|subscriptions?|invoices?|budget|"
           r"look ?backs?|leverage|hours|tries|trials|folds?|psr|dsr|weights?|spent|spending")
_FINE = re.compile(_B + _RESULT + r"|(?:number of|total|closed|open|winning|losing) trades|open (?:positions?|questions?|tasks?|issues?)|"
                   r"last (?:run|update|check)" + _E, re.I)
_FINE_COLUMN = re.compile(_B + r"trades?|runs?|run ids?|versions?|ver|notes?|rows|bars|days|weeks|months|years|count|id|no|nr|n|size|"
                          r"window|settings?|param(?:eter)?s?|stops?|targets?|thresholds?|risk|exposure|length|period|seed|errors?|tests?|contracts|names|commits?|kept|dropped|"
                          r"rejected|passed|failed|added|removed|markets|symbols|p ?value|t ?stat|alpha|beta" + _E + r"|^#$", re.I)
# The one list of market names (legal, 22 Dec: short, and a name it misses only gets the note): companies, coins, metals, oil, indices,
# currencies. Digits don't count: NAS100 is nas. A word that means something else in a lab's notes (target, visa, bp) is left out.
MARKETS = frozenset("""aapl msft nvda tsla amzn googl goog meta brk jpm avgo nflx amd intc apple microsoft nvidia tesla amazon google alphabet facebook
berkshire jpmorgan netflix intel walmart coca cola disney boeing exxon
btc eth sol xrp bnb doge ada btcusd ethusd btcusdt ethusdt bitcoin ethereum ether solana ripple dogecoin cardano litecoin
gold silver copper platinum palladium xau xag xauusd xagusd oil crude brent wti usoil ukoil natgas
spy qqq iwm dia voo ivv spx ndx djia nas nasdaq dow jones russell dax ftse nikkei cac stoxx eurostoxx hang seng hsi nifty sensex
eurusd gbpusd usdjpy audusd usdcad usdchf nzdusd eurgbp eurjpy gbpjpy dxy euro sterling pound yen franc bund""".split())
# Words that say nothing of what a figure is: legal's list C, a table's layers, a chart's frame and a trade's side.
_NOTHING = frozenset("""value values level levels score scores result results data number numbers figure figures series signal signals index
rows row records items list table tables date dates day time datetime timestamp daily weekly hourly monthly intraday bars bar candles
candle chart ticker tickers symbol symbols name type side long short buy sell entry exit trade order qty quantity contracts usd eur gbp
jpy tradingview copied from the and for with of on in to at a an my our this that study test idea note notes null none nan true false
jan feb mar apr may jun
jul aug sep oct nov dec january february march april june july august september october november december mon tue wed thu fri sat sun
utc est gmt am pm open high low close adj us closed settled settlement traded quoted ended finished spot""".split()) | MARKETS
_DATED_COLUMN = re.compile(_B + r"date|time|datetime|timestamp|ts|day|week|month|when|start|end|from|to|until|since|window|as of|first|last|"
                           r"begin|session|bar|index|period|entry|exit|released?" + _E + r"|^$", re.I)
OURS = re.compile(r"(?<![\w-])(?:run-[0-9a-f]{12}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![\w-])", re.I)
_RUN = re.compile(r"(?<![A-Za-z])(?:run|version|ver)[ _-]?(?:id|no|nr)?[\"']?\s*[:=#-]?\s*[\"']?[\w-]*\d|(?<!\w)v\d+(?:\.\d+)*(?!\w)", re.I)
_RUN_COLUMN = re.compile(r"^\W*(?:run|version|ver)(?:[ _-]?(?:id|no|nr))?\W*$", re.I)
_TRADE = re.compile(_B + r"entry|exit|entries|exits|side|buy|sell|long|short" + _E, re.I)


def _plain(name: str) -> str:
    """A name as words: `maxDrawdown`, `max_drawdown` and `Max drawdown (%)` alike."""
    return " ".join(re.sub(r"[_()\[\]\"'`*:%$-]+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", name)).split())


def kind(name: str, column: bool = False, whole: bool = True) -> str:
    """'price', 'path', 'fine', 'other' (a name none of the lists has) or '' (says nothing of the figure). `column`: it stands over
    or beside the figure itself, where "trades" is a count; `whole`: the figure beside it is a whole number."""
    words = _FINE.sub(" ", _plain(name))
    if m := _SETTING.search(words):  # "EMA fast" is a setting when it says 12, not when it says 471.2
        if whole or m[0].lower() not in ("fast", "slow"):
            words = _INDICATOR.sub(" ", words)
    if _PRICE.search(words) or _INDICATOR.search(words):
        return "price"
    if _PATH.search(words):
        return "path"
    if _FINE.search(_plain(name)) or column and (m or _FINE_COLUMN.search(words)):
        return "fine"
    own = [w for w in re.findall(r"[^\W\d]{2,}", words) if w.lower() not in _NOTHING and not w.isupper()]
    return "other" if own else ""


def symbol_words(symbol: str) -> set[str]:
    """The words a symbol is known by in a row: NYSE:PLTR is pltr."""
    return {w.lower() for w in re.findall(r"[^\W\d]{2,}", symbol.rpartition(":")[2])}


def cells(line: str) -> list[str]:
    sep = next((c for c in "|\t;," if c in line), None)
    parts = line.strip().strip("|").split(sep) if sep else re.split(r"\s{2,}", line.strip())
    return [c.strip(" \"'`*") for c in (parts if len(parts) > 1 else line.split())]


def aligned(head: str, line: str) -> list[tuple[str, str]] | None:
    """(column, cell) for a row under the line that names its columns, or None when that line is none."""
    top, row = cells(head), cells(line)
    if re.search(r"[=\[{]|\(\W*$", head):  # code: a variable or a call opens there
        return None
    if len(top) < 2 or len(top) != len(row) or not any(_DATED_COLUMN.search(_plain(c)) for c in top) or any(len(c.split()) > 5 for c in top):
        return None
    return list(zip(top, row))


class Row:
    """One dated row: `text` as it stands there, `head` the line above its table, `held` the names of what holds it, nearest first."""

    def __init__(self, text: str, head: str, held: list[str], date: re.Pattern, value: re.Pattern, variables: tuple | list = ()):
        self.dates = [m[0] for m in date.finditer(text)]
        self.variables = variables  # of `held`, the variables, keys and fields: a heading over the rows names no figure
        self.text, self.columns = text, aligned(head, text)
        caption = [head] if head and not self.columns else []
        self.held = [*held, *caption]
        self.figures = self._figures(date, value)
        self.run = bool(OURS.search(text) or _RUN.search(date.sub(" ", text)) or any(
            _RUN_COLUMN.match(c) and v.strip("- ") for c, v in self.columns or ()))
        days = sorted(d for t in self.dates if (d := when(t)) is not None)
        self.range = len(days) > 1 and days[-1] - days[0] >= MONTH_DAYS

    def _figures(self, date, value) -> list[str]:
        """The kind of name each figure in the row has."""
        if self.columns:
            return [kind(c, True, "." not in v) for c, v in self.columns if value.fullmatch(v) and not date.fullmatch(v)]
        rest, out = re.sub(r"[#>*]", " ", date.sub(" ", self.text)), []
        for part in re.split(r"[,;|\t{}\[\]()]", rest):
            if found := value.findall(part):
                out.append(kind(value.sub(" ", part), True, not any("." in v for v in found)))
        if not any(out):  # the words stand apart from the figures: `472.65, close`
            out = [kind(value.sub(" ", rest), True)]
        return out

    def stops(self) -> str:
        """'series' (part of a price series), 'unnamed' (nothing says what it is), or ''."""
        kinds = set(self.figures)
        if "" in kinds and (self.columns or kinds == {""}):
            holder = ""
            for name in self.held:  # the nearest that says anything: a symbol's own table is not named by the heading above it
                holder = kind(name)
                if holder or any(w.isupper() or w.lower() in MARKETS for w in re.findall(r"[^\W\d]{2,}", _plain(name))):
                    break
            holder = holder if holder != "other" else ""
            kinds = kinds - {""} | {holder}
        if "price" in kinds:
            return "series"
        if "path" in kinds and not (self.run or self.range):
            return "series"
        return "unnamed" if "" in kinds and (self.columns or kinds == {""}) and not self.run else ""

    @property
    def other(self) -> bool:
        """Some figure has a name none of the lists has."""
        return "other" in self.figures

    @property
    def own_words(self) -> str:
        return " ".join(w.lower() for w in re.findall(r"[^\W\d]{3,}", _plain(self.text)) if w.lower() not in _NOTHING and not w.isupper())

    def named(self, asked: frozenset = frozenset()) -> bool:
        """Whether a word of its own says what the figures are, in the row, over its column or as the variable that holds it, and none of
        them is a market's. `asked`: the words of the symbols the session asked TradingView for."""
        own = " ".join(c for c, v in self.columns if kind(c, True) in ("", "other") and re.search(r"\d", v)) if self.columns else self.text
        for name in (own, *self.variables):
            words = {w.lower() for w in re.findall(r"[^\W\d]{2,}", _plain(name))}
            if words & (MARKETS | asked):
                return False
            if words - _NOTHING:
                return True
        return False

    @property
    def trade(self) -> bool:
        """A trade, as a report lists it: a side, an entry or an exit, and no run id of our server's or the kit's."""
        names = " ".join([_plain(self.text), *(c for c, _ in self.columns or ())])
        return bool(_TRADE.search(_SETTING.sub(" ", names))) and not OURS.search(self.text)


def when(text: str, day_first: bool = False) -> float | None:
    """A date as TradingView or anyone writes it, in days."""
    t = text.strip()
    if re.fullmatch(r"\d{10,19}", t):
        return int(t[:10]) / 86400 + 719163  # the ordinal of 1970-01-01
    clock = re.search(r"(\d{1,2}):(\d\d)(?::(\d\d))?[\d.]*\s?([AP]M)?", t, re.I)
    at = 0.0
    if clock:
        h = int(clock[1]) % 12 + 12 * (clock[4].upper() == "PM") if clock[4] else int(clock[1])
        at, t = (h * 3600 + int(clock[2]) * 60 + int(clock[3] or 0)) / 86400, t[:clock.start()]
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    m = re.search(r"[A-Za-z]{3}", t)
    n = [int(x) for x in re.findall(r"\d+", t)][:3]
    try:
        if m and m[0].lower() in months:
            y, d = max(n), min(n)
            return dt.date(y, months.index(m[0].lower()) + 1, d).toordinal() + at
        y, a, b = n if n[0] > 31 else (n[2], *(n[1::-1] if day_first else n[:2]))
        return dt.date(y, a, b).toordinal() + at
    except (ValueError, IndexError):
        return None


def spaced_like_bars(dates: list[str]) -> bool:
    """Whether most of these dates follow each other as bars do: every trading day, week or month, or a fixed step of time."""
    for day_first in (False, True):
        days = sorted({d for t in dates if (d := when(t, day_first)) is not None})
        gaps = [round(b - a, 5) for a, b in zip(days, days[1:])]
        if len(gaps) < 2:
            continue

        def most(test) -> bool:
            return sum(map(test, zip(days, gaps))) >= 0.7 * len(gaps)
        step = max(set(gaps), key=gaps.count)
        if (most(lambda p: p[1] == 1 or p[1] in (2, 3, 4) and int(p[0]) % 7 in (5, 4)) or most(lambda p: 28 <= p[1] <= 31) or  # Friday: 5
                most(lambda p: p[1] == 7) or step < 1 and gaps.count(step) >= 0.6 * len(gaps)):
            return True
    return False
