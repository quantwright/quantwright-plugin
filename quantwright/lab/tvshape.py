# SPDX-License-Identifier: MIT
"""What TradingView data looks like in a call or a file: the one check hooks h2 and h3 share.

Nothing is looked for until a TradingView call in the session has returned a series or a report. Then:
- three or more dated rows of a price series, as CSV, JSON or a table: in a call to our server and in a file (what makes a row one is
  in tvnames). Dates without values and sentences with dates pass, and so do rows that say they are something else;
- after a report (anything but plain bars), in a call also a report field with its value ("netProfit": 1234.5, `net_profit: 12`, Net
  Profit: 12%) and any dated rows, both only without a run id of ours: in the field's line or object, or in the row. The name alone,
  in a sentence or a comment, is no field, and neither is a zero (code starts a counter there). In a file only a report's trades stop,
  and its summary figures get a note;
- in a file, rows whose figures have a word of their own (slept, CPU), but no market's name, get that same note where bars would stop;
- dates in one list and figures in another of the same length are rows too;
- rows of an event calendar (dates and figures, the event named in the row, its column or what holds the table: FOMC, CPI, earnings)
  pass until the session has asked TradingView for economic data or its calendar. After that a call stops; a file gets a note.

TradingView's terms (27.3) limit storing what its connector returns and bar passing it on; the user's own words, code
and data are none of our business.
"""
from __future__ import annotations

import json
import re
from bisect import bisect_left

from . import tvnames

MIN_ROWS = 3
_FIELDS = ("net profit", "gross profit", "gross loss", "percent profitable", "total closed trades", "max strategy draw down",
           "max strategy drawdown")
_NAME = "|".join(sorted((f.replace(" ", r"[ _-]?") for f in _FIELDS), key=len, reverse=True))
_CODE = "|".join(f.replace(" ", "_") + "|" + re.sub(r" (\w)", lambda m: m[1].upper(), f) for f in _FIELDS)
_NUM = r"[-+\u2212]?[$€£]?\d[\d,\u202f\u00a0]*(?:\.\d+)?(?:[eE][-+]?\d+)?"
FIELD_VALUE = re.compile(rf"(?<![A-Za-z0-9_])(?:{_NAME})(?:[ _-]?(?:all|long|short|percent|pct|usd|%))?[\"'`]?\s*"
                         rf"(?:[:=|\t,]|\bis\b|\bof\b)\s*[\"'`]?({_NUM})(?!\s*[*/+(]|\s-\s|[\w.])", re.I)
# With only a space between, the value has to look like a report's: a percentage, money or decimals ("Net Profit 12%"), or
# the name like a field's (totalClosedTrades 40).
BARE_VALUE = re.compile(rf"(?<![A-Za-z0-9_])(?:(?:{_NAME})\s+(?=[-+\u2212]?[$€£]|\S*\d(?:%|\.\d))|"
                        rf"(?-i:(?=[a-z]+[_A-Z])(?:{_CODE}))\s+)({_NUM})(?!\s*[*/+(]|\s-\s|[\w.]|\s*(?:times|x)\b)", re.I)
FIELD_NAME = re.compile(rf"(?:{_NAME})(?:[ _-]?(?:all|long|short|percent|pct|usd|%))?", re.I)
_MON = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_CLOCK = r"(?:[T ,]+\d{1,2}:\d\d(?::\d\d(?:\.\d+)?)?(?:\s?[AP]M)?)?(?:\s?Z|\s?[+-]\d\d:?\d\d)?"
DATE = re.compile(rf"(?<![\w.-])(?:(?:19|20)\d\d[-/.]\d{{1,2}}[-/.]\d{{1,2}}{_CLOCK}|\d{{1,2}}[/.]\d{{1,2}}[/.](?:19|20)\d\d{_CLOCK}|"
                  rf"{_MON} \d{{1,2}},? (?:19|20)\d\d{_CLOCK}|\d{{1,2}} {_MON} (?:19|20)\d\d{_CLOCK}|"
                  r"1\d{9}(?:\d{3})?(?:\d{6})?)(?![\w.])", re.I)
VALUE = re.compile(r"(?<![\w.])[-+\u2212]?[$€£]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?[%KMB]?(?![\w.])")
# The words a copied row may hold besides its numbers; two more are allowed (a symbol, a signal's name).
_ROW_WORDS = frozenset("""time date datetime timestamp open high low close volume ohlc price value adj symbol type signal entry exit
long short buy sell profit loss usd eur gbp jpy contracts qty quantity size cumulative run up drawdown null none nan true
false trade o h l c v t utc""".split())


# An event calendar (legal): the event is named in the row, in its column's header, or by the table, variable or
# field that holds it. Prices and trades are never one.
_NAMED = (r"fomc|fed|ecb|boe|boj|rate decision|interest rates?|cpi|ppi|pce|gdp|nfp|non[- ]?farm|payrolls?|unemployment|jobless|"
          r"inflation|ism|pmi|retail sales|consumer (?:sentiment|confidence)|earnings|eps|revenue|dividends?|halving|opex")
_EVENT_NAME = re.compile(rf"(?<![A-Za-z])(?:{_NAMED})(?![A-Za-z])", re.I)
_EVENT = re.compile(rf"(?<![A-Za-z])(?:{_NAMED}|event|minutes|claims|sentiment|confidence|splits?|expiry|expiration|election)"
                    r"(?![A-Za-z])", re.I)  # in a row; as the name of a table these are too common ("minutes", "splits")
_PRICE = re.compile(r"(?<![A-Za-z])(?:opens?|highs?|lows?|closes?|ohlcv?|prices?|volumes?|entry|exit|entries|exits|long|short|"
                    r"buys?|sells?|side|trades?|qty|quantity|contracts|profits?|loss|losses|pnl|drawdowns?)(?![A-Za-z])", re.I)
_INDEX = re.compile(r"(?:consumer|producer) price index|trade balance", re.I)
_NOT_PRICE = re.compile(r"(?:before|after|at) (?:the )?(?:market )?(?:open|close)|high impact|"
                        r"(?:importance|impact)[\"']?\s*[:=]\s*[\"']?(?:high|low)", re.I)
# Words that name a column or a layer of a table, not what the table is about.
_PLAIN = frozenset("""data rows values value records items list table tables series releases release dates date day time period
actual forecast previous prior consensus estimate estimates surprise history calendar events event rate rates change yoy mom qoq
us usa core annual monthly quarterly df id index importance impact revised""".split())
_DATE_COLUMN = re.compile(r"(?<![a-z])(?:date|time|datetime|day|period|month|when|released?)(?![a-z])", re.I)


def _number(text: str) -> float:
    try:
        return float(re.sub(r"[^\d.eE-]", "", text.replace("\u2212", "-")))
    except ValueError:
        return 0.0


def _is_row(rest: str) -> bool:
    """What follows (or surrounds) one date: values, and hardly any other words."""
    if not any("." in v or abs(_number(v)) >= 10 for v in VALUE.findall(rest)):
        return False
    words = [w for w in re.findall(r"[A-Za-z]{2,}", VALUE.sub(" ", rest)) if w.lower() not in _ROW_WORDS]
    return len(words) <= 2


def _words(name: str) -> str:
    """A name as words: `cpiYoY`, `CPI_YOY` and `cpi-yoy` are "cpi yo y" or "cpi yoy"."""
    name = re.sub(r"([a-z])([A-Z])|([A-Z])([A-Z][a-z])", lambda m: f"{m[1] or m[3]} {m[2] or m[4]}", name)
    return _NOT_PRICE.sub(" ", _INDEX.sub(" cpi ", re.sub(r"[_ ]+", " ", name)))


def _named_for_an_event(names: list[str]) -> bool:
    """Whether the nearest name that says what a table holds is an event's (`names`: the nearest first)."""
    for name in names:
        if _EVENT_NAME.search(name):
            return True
        if any(w.lower() not in _PLAIN and not w.isdigit() for w in re.findall(r"\w+", name)):
            return False
    return False


def _cells(line: str) -> list[str]:
    sep = next((c for c in "|\t;," if c in line), None)
    return [c.strip(" \"'") for c in line.strip().strip("|").split(sep)] if sep else []


def _is_event(row: str, names: list[str] = (), head: str = "", near: str = "") -> bool:
    """Whether a row is one of an event calendar. `names`: what holds it, the nearest first; `head`: the line that names its
    columns; `near`: what stands before it on its own line. A price or a trade in any of them, and it is not."""
    names, (words, top) = [_words(n) for n in names], map(_words, (row, head))
    if re.search(r"importance|impact", top, re.I):
        words = re.sub(r"(?<![A-Za-z])(?:high|low)(?![A-Za-z])", " ", words, count=1, flags=re.I)
    if _PRICE.search(" | ".join([words, top, _words(near), *names])):
        return False
    if not _EVENT.search(words):
        columns, cells = _cells(top), _cells(row)
        if len(columns) == len(cells) and any(_DATE_COLUMN.search(c) for c in columns):
            figures = [c for c, v in zip(columns, cells) if VALUE.fullmatch(v) and not DATE.fullmatch(v)]
            if any(not _EVENT_NAME.search(c) and not set(c.lower().split()) <= _PLAIN for c in figures):
                return False  # a column of something else, such as a symbol's closes
            told = any(_EVENT_NAME.search(c) for c in columns) or "event" in top.lower() and re.search(r"[A-Za-z]{2,}", row)
        else:
            told = False
        if not told and not _named_for_an_event(names):
            return False
    return not _is_bar(row)


def _is_bar(row: str) -> bool:
    """Whether four figures in a row stand as open, high, low and close."""
    n = [_number(v) for v in VALUE.findall(DATE.sub(" ", row))]
    return any(low == min(q) > 0 and high == max(q) < 1.5 * low and high > low for q in zip(n, n[1:], n[2:], n[3:]) for _, high, low, _ in [q])


def _is_release(row: str, held: bool) -> bool:
    """An event's row with more words or smaller figures than a price row has, laid out as one: not a sentence. It counts only
    once the session has asked TradingView for its calendar. `held`: a name or a header stands over it."""
    words = len(re.findall(r"[A-Za-z]{2,}", row))
    return any(_number(v) for v in VALUE.findall(DATE.sub(" ", row))) and (
        held and words <= 6 or words <= 20 and bool(re.search(r"""["'][\w ]+["']\s*:|\||\t|,\S[^,]*,\S""", row)))


# What may stand before a bracket or a triple quote and name it: `CPI = pd.Series(`, `"CPI": [`, `events["CPI"] = {`.
_HOLDER = re.compile(r"""(?:["']([^"'\n]{1,40})["']\s*\]?|([A-Za-z_]\w*))(?:\s*:\s*[\w\[\], .]{1,40})?\s*[=:]\s*[\w.]*$""")
_TITLED = re.compile(r"""["'](?:name|title|table|series|indicator|event)["']\s*:\s*["']([^"'\n]{1,40})["']""")
_BLOCK = re.compile(r"^([ \t]*)([A-Za-z][\w -]{0,40}):[ \t]*$", re.M)  # YAML: what is indented under a name
_TITLE = re.compile(r"^\s*(?:#+|//|--|\*\*)\s*([^,;|]{1,60}?)\s*(?:\*\*|:)?\s*$")


def _spans(text: str) -> list[tuple[int, int, str | None]]:
    """(start, end, name or None) for every bracket pair, triple-quoted text and indented block, in the order they start."""
    out, stack = [], []
    for m in re.finditer(r"\"\"\"|\'\'\'|[\[\](){}]", text):
        c = m[0]
        if c in "([{" or len(c) == 3 and c not in [o for o, _ in stack]:
            stack.append((c, m.start()))
            continue
        opener = {")": "(", "]": "[", "}": "{"}.get(c, c)
        at = next((i for i in range(len(stack) - 1, -1, -1) if stack[i][0] == opener), None)
        if at is not None:
            start = stack[at][1]
            del stack[at:]
            held = _HOLDER.search(text[max(0, start - 90):start].rpartition("\n")[2])
            out.append((start, m.end(), (held[1] or held[2]) if held else None))
    pairs = sorted(out)
    titles = [(m.start(), m[1]) for m in _TITLED.finditer(text)]
    for held, (at, name) in zip(_holders(pairs, [at for at, _ in titles]), titles):
        if held:
            out.append((*held[0][:2], name))
    for m in _BLOCK.finditer(text):
        end = re.search(rf"^(?!{re.escape(m[1])}[ \t-]|\s*$)", text[m.end():], re.M)
        out.append((m.start(), m.end() + end.start() if end and end.start() else len(text), m[2]))
    return sorted(out, key=lambda s: (s[0], -s[1]))


def _holders(spans: list, places: list[int]):
    """For each place (in order), the spans that hold it, the nearest first."""
    i, held = 0, []
    for at in places:
        while i < len(spans) and spans[i][0] <= at:
            held.append(spans[i])
            i += 1
        held = [s for s in held if s[1] > at]
        yield sorted(held, key=lambda s: s[1] - s[0])


class Found:
    """A dated row: as it is shown, whether it is an event calendar's, whether it counts only as one (_is_release), what tvnames says of
    it, and the table it stands in."""

    def __init__(self, shown: str, event: bool, event_only: bool, row: tvnames.Row, table):
        self.shown, self.event, self.event_only, self.row, self.table = shown, event, event_only, row, table


_ITEM = re.compile(r"([ \t]*)-[ \t]+\w[\w ]*:.*\n(?:\1[ \t]+\w[\w ]*:.*(?:\n|$))+")
_KEY_VALUE = re.compile(r"""[:=]\s*[rbu]?["']?$""")


def _object(text: str, dates: list, holders: dict) -> tuple[int, int] | None:
    """The one object these dates are values in ({"start": ..., "end": ...}), or that one date is a value in, else None."""
    pair = next(((a, b) for a, b, _ in holders[dates[0].start()]), None)
    if pair and dates[-1].end() <= pair[1] and pair[1] - pair[0] <= 600 and len(DATE.findall(text[pair[0]:pair[1]])) == len(dates) and all(
            _KEY_VALUE.search(text[max(0, d.start() - 6):d.start()]) for d in dates):
        return pair
    start = text.rfind("\n", 0, dates[0].start()) + 1  # YAML: "- date: ..." and the indented keys under it
    m = _ITEM.match(text, start)
    return (start, m.end()) if m and dates[-1].end() <= m.end() and len(DATE.findall(m[0])) == len(dates) else None


_LIST = re.compile(r"[\[(]([^\[\](){}]*)[\])]")


def _lists(text: str, outer: tuple = ()) -> list[Found]:
    """Rows written as two lists of one length, dates in one and figures in the other: `dates = [...]` beside `closes = [...]`."""
    lists = [(m.start(), [c.strip(" \t\r\n\"'") for c in re.split(r",(?:\s|(?=[\"'\d.-]))", m[1].strip().rstrip(","))]) for m in _LIST.finditer(text) if m[1].count(",") >= 2]
    dated = [(at, cells) for at, cells in lists if len(cells) >= MIN_ROWS and all(map(DATE.fullmatch, cells))]
    figures = [(at, cells) for at, cells in lists if dated and len(cells) >= MIN_ROWS and all(map(VALUE.fullmatch, cells)) and not all(map(DATE.fullmatch, cells))]
    out = []
    for (at, cells), holders in zip(figures, _holders(_spans(text), [at for at, _ in figures]) if figures else ()):
        names = [n for _, _, n in holders if n]
        days = next((d for a, d in dated if len(d) == len(cells)), None)
        for day, figure in zip(days or (), cells):
            unit = f"{day}, {figure}"
            if _is_row(f" {figure}"):
                row = tvnames.Row(unit, "", [*names, *outer], DATE, VALUE, names)
                out.append(Found(f"{names[0] if names else ''} {unit}".strip(), _is_event(unit, [*names, *outer]), False, row, ("lists", at)))
    return out


def _rows(text: str, outer: tuple = ()) -> list[Found]:
    """The dated rows in a text. `outer`: the names of the fields that hold the text, the nearest first."""
    dates = list(DATE.finditer(text))
    if not dates:
        return []
    places = [d.start() for d in dates]
    holders = dict(zip(places, _holders(_spans(text), places)))
    out, head, title, titled, begun, at = _lists(text, outer), "", "", 0, False, 0
    above, table = "", 0  # the line right over the rows, whatever it is, and how many tables there were
    for raw in text.splitlines(keepends=True):
        line, start, at = raw.rstrip("\r\n"), at, at + len(raw)
        found = dates[bisect_left(places, start):bisect_left(places, at)]
        if not found:
            if line.strip(" |:-+=") and not re.fullmatch(r"\W*", line):
                above, table = line.strip(), table + 1
            elif begun and not line.strip():
                above = ""
            if not line.strip():
                head, title = ("", "") if begun else (head, title)  # a table ends at the blank line after its rows
            elif line.strip(" |:-"):  # not a table's rule
                if m := _TITLE.match(line):
                    head, title, titled = "", m[1], start
                else:
                    head = line if re.search(r"[,;|\t]", line) and "(" not in line else ""
                    title = title if head else ""
            begun = False if line.strip(" |:-") or not line.strip() else begun
            continue
        begun = True
        bare = DATE.sub(" ", line)
        one = tvnames.aligned(above, line)
        whole = None if one or VALUE.search(bare) and len(found) == 1 else _object(text, found, holders)
        if whole:  # an object with its dates as values, on one line or several
            unit = text[whole[0]:whole[1]]
            outer_at = [(a, b) for a, b, _ in holders[found[0].start()][1:2]]
            rows = [(" ".join(unit.split()), unit, DATE.sub(" ", unit), "")]
        elif one or len(found) == 1 or _is_row(bare) and len(found) == 2:  # one row: a bar, or a trade with two dates
            rows = [(line, line, bare, "")]
        else:  # several rows on one line (JSON)
            rows = []
            for d, after in zip(found, [*found[1:], None]):
                end = after.start() if after else min(d.end() + 200, start + len(line))
                pair = next(((a, b) for a, b, _ in holders[d.start()]), (start, end))
                if start <= pair[0] and bisect_left(places, pair[1]) - bisect_left(places, pair[0]) == 1:
                    unit = text[pair[0]:pair[1]]  # an object of its own: the event may stand before its date
                else:
                    unit = text[d.start():min(end, pair[1] - 1) if pair[1] > d.end() else end]
                rows.append((text[d.start():end], unit, text[d.end():end], text[start:found[0].start()]))
        for d, (shown, unit, rest, near) in zip(found, rows):
            names = [(begin, n) for begin, _, n in holders[d.start()] if n]
            if _EVENT_NAME.search(_words(title)) or _PRICE.search(_words(title)):
                names.append((titled, title))
            names = [n for _, n in sorted(names, key=lambda s: -s[0])]
            event = _is_event(unit, [*names, *outer], head, "" if names else near)
            held = sorted([(begin, n) for begin, _, n in holders[d.start()] if n] + [(titled, title)] * bool(title), key=lambda s: -s[0])
            row = tvnames.Row(unit, above, [*(n for _, n in held), *outer], DATE, VALUE, [n for _, _, n in holders[d.start()] if n])
            is_row = _is_row(rest) or bool(one) and "price" in row.figures
            if is_row or event and _is_release(unit, bool(names or head)):
                out.append(Found(shown, event, not is_row, row, str(outer_at) if whole else table))
    return out


def _parts(obj, name: str = ""):
    """(field name, value) for every value in a call, however deep."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _parts(v, str(k))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _parts(v, name)
    else:
        yield name, obj


def _is_time(name: str, v) -> bool:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return 1e9 <= v < 2e9 or 1e12 <= v < 2e12
    return isinstance(v, str) and bool(DATE.fullmatch(v.strip()))


def _is_value(v) -> bool:
    if isinstance(v, str):
        return bool(VALUE.fullmatch(v.strip())) and _is_row(v)
    return isinstance(v, (int, float)) and not isinstance(v, bool) and (v != int(v) or abs(v) >= 10)


def _walk(obj, names: tuple = ()):
    """(each list, object and value in a call, the names of what holds it, the nearest first)."""
    yield obj, names
    if isinstance(obj, dict):
        titled = [v for k, v in obj.items() if str(k).lower() in ("name", "title", "table", "series", "indicator", "event")
                  and isinstance(v, str) and len(v) <= 40]
        for k, v in obj.items():
            yield from _walk(v, (str(k), *titled, *names) if str(k) not in titled else names)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk(v, names)


def _object_rows(obj) -> list:
    """Rows held as structure, in this list or object itself: a time and a value of its own, and columns of them."""
    if isinstance(obj, dict):
        own = [(k, v) for k, v in obj.items() if not isinstance(v, (dict, list, tuple))]
        times = [k for k, v in own if _is_time(k, v)]
        out = [dict(own)] if times and any(_is_value(v) for k, v in own if k not in times) else []
        out += [{k: v} for k, v in obj.items() if DATE.fullmatch(str(k).strip()) and _holds_value(v)]
        cols = [v for v in obj.values() if isinstance(v, (list, tuple)) and len(v) >= MIN_ROWS]
        if any(all(_is_time("", x) for x in c) for c in cols):
            most = max((sum(map(_is_value, c)) for c in cols if not all(_is_time("", x) for x in c)), default=0)
            out += [{k: v[i] for k, v in obj.items() if isinstance(v, (list, tuple)) and i < len(v)} for i in range(most)]
        return out
    if isinstance(obj, (list, tuple)):
        flat = [v for v in obj if not isinstance(v, (dict, list, tuple))]
        times = [v for v in flat if _is_time("", v)]
        return [flat] if 0 < len(times) <= 2 and any(_is_value(v) for v in flat if not _is_time("", v)) else []
    return []


def _holds_value(v) -> bool:
    return any(_is_value(x) for _, x in _parts(v))


def _found(obj) -> list[Found]:
    """Every dated row in a call or a text."""
    out = []
    for v, names in _walk(obj):
        if isinstance(v, str):
            rows = _rows(v, names)
            if len(rows) < MIN_ROWS and v.lstrip()[:1] in ("{", "["):  # JSON whose rows stand in columns
                try:
                    rows = _found(json.loads(v)) or rows
                except (ValueError, RecursionError):
                    pass
            out += rows
        elif isinstance(v, (dict, list, tuple)):
            for r in _object_rows(v):
                text = json.dumps(r, default=str, ensure_ascii=False)
                out.append(Found(text, _is_event(text, list(names)), False, tvnames.Row(text, "", list(names), DATE, VALUE, names), names))
            if isinstance(v, dict):  # a row can hide in a field's own name
                out += [r for k in v for r in _rows(str(k), names)]
    return out


def _enough(rows: list[Found]) -> str | None:
    return _shown(rows[0].shown) if len(rows) >= MIN_ROWS else None


def _unnamed(rows: list[Found], like_bars: bool, asked: frozenset) -> list[Found]:
    """The rows of tables that don't say what their figures are, whose dates are spaced like bars, or aren't. Words of its own in each
    row, or a range of a month or more, say enough; the same word in all of them (a company's name) doesn't."""
    tables: dict = {}
    for r in rows:
        if not r.row.range and (r.row.stops() == "unnamed" or r.row.other and (not r.row.columns or asked and not r.row.named(asked))):
            tables.setdefault(r.table, []).append(r)
    return [r for t in tables.values() if len({r.row.own_words for r in t}) == 1 and
            tvnames.spaced_like_bars([r.row.dates[0] for r in t if r.row.dates]) == like_bars for r in t]


def in_call(obj, report: bool, bars: bool, economic: bool) -> tuple[str, str] | None:
    """What a call to our server may not carry: ('result' | 'series' | 'events', the line), or None. `report`: TradingView returned
    something other than plain bars in this session; `bars`: plain bars; `economic`: economic releases."""
    if report and (field := _field(obj)):
        return "result", field
    rows = _found(obj) if report or bars or economic else []
    plain = [r for r in rows if not r.event and not r.event_only]
    if report and (line := _enough([r for r in plain if r.row.trade])):
        return "result", line
    if (report or bars) and (line := _enough([r for r in plain if r.row.stops() or r.row.other])):
        return "series", line
    if report and (line := _enough([r for r in plain if not tvnames.OURS.search(r.row.text)])):
        return "result", line
    if economic and (line := _enough([r for r in rows if r.event])):
        return "events", line
    return None


def in_file(texts: list[str], report: bool, bars: bool, economic: bool, asked: frozenset = frozenset()) -> tuple[str, str] | None:
    """What a write into the lab's notes carries: ('trades' | 'series', the line) stops; ('releases' | 'summary' | 'unnamed', the line)
    gets a note; None. `asked`: the words of the symbols the session asked TradingView for."""
    rows = _found(texts) if report or bars or economic else []
    plain = [r for r in rows if not r.event and not r.event_only]
    if report and (line := _enough([r for r in plain if r.row.trade])):
        return "trades", line
    like_bars = _unnamed(plain, True, asked) if report or bars else []
    if (report or bars) and (line := _enough([r for r in plain if r.row.stops() == "series"] + [r for r in like_bars if _is_bar(r.row.text) or not r.row.named(asked)])):
        return "series", line
    if economic and (line := _enough([r for r in rows if r.event])):
        return "releases", line
    if report and (line := _field(texts) or _enough([r for r in plain if not tvnames.OURS.search(r.row.text)])):
        return "summary", line
    if line := _enough(like_bars):  # figures with a word of their own, on dates spaced like bars
        return "summary", line
    if (report or bars) and (line := _enough([r for r in _unnamed(plain, False, asked) if not r.row.named(asked)])):
        return "unnamed", line
    return None


def _field(obj) -> str | None:
    """A report field with its value, unless its line or its object holds a run id of ours."""
    for name, v, ours in _leaves(obj):
        if not ours and FIELD_NAME.fullmatch(name) and not isinstance(v, bool) and (
                isinstance(v, (int, float)) and v or isinstance(v, str) and VALUE.search(v) and _number(VALUE.search(v)[0])):
            return _shown(f"{name}: {v}")
        if isinstance(v, str) and not (ours and "\n" not in v):
            found = [m for m in (*FIELD_VALUE.finditer(v), *BARE_VALUE.finditer(v)) if _number(m[1])]
            if m := next(iter(_not_ours(v, found) if tvnames.OURS.search(v) else found), None):
                return _shown(v, m)
    if isinstance(obj, dict):  # a value can hide in a field's own name
        for name in _names(obj):
            m = FIELD_VALUE.search(name)
            if m and _number(m[1]) and not tvnames.OURS.search(name):
                return _shown(name)
    return None


def _leaves(obj, name: str = "", ours: bool = False):
    """(field name, value, whether its own object holds a run id of ours or is named by one) for every value, however deep."""
    if isinstance(obj, dict):
        ours = ours or any(isinstance(v, str) and tvnames.OURS.fullmatch(v.strip()) for v in obj.values())
        for k, v in obj.items():
            yield from _leaves(v, str(k), bool(tvnames.OURS.search(str(k))) if isinstance(v, (dict, list, tuple)) else ours)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _leaves(v, name, ours)
    else:
        yield name, obj, ours


def _not_ours(text: str, found: list):
    """The matches whose line and object hold no run id of ours. On a line with several objects each has only its own id."""
    found = sorted(found, key=lambda m: m.start())
    items = [m.span() for m in _ITEM.finditer(text)]
    braces = sorted({s[:2] for s in _spans(text) if text[s[0]] == "{"})
    own: dict = {}  # each object's text without the objects in it
    for m, holders in zip(found, _holders(braces, [m.start() for m in found])):
        start, end = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
        unit = next((text[a:b] for a, b in items if a <= m.start() < b), text[start:end if end >= 0 else len(text)])
        if holders:
            a, b = span = holders[0]
            if span not in own:
                bits, at = [], a
                for i, j in braces[bisect_left(braces, (a + 1, 0)):bisect_left(braces, (b, 0))]:
                    bits.append(text[at:max(at, i)])
                    at = max(at, j)
                before = text[max(text.rfind(c, 0, a) for c in "\n}") + 1:a]  # on its first line: a name, or an id in front of it
                own[span] = "".join([before, *bits, text[at:b], re.split(r"[\n{]", text[b:b + 200])[0]])
            unit = own[span]
        if not tvnames.OURS.search(unit):
            yield m


def _shown(text: str, m: re.Match | None = None) -> str:
    """The line the match stands on, or the part of it around the match."""
    if m:
        start, end = text.rfind("\n", 0, m.start()) + 1, text.find("\n", m.end())
        start, end = max(start, m.start() - 20), end if end >= 0 else len(text)
        text = text[start:end]
    text = " ".join(text.replace("`", "'").split())
    return text if len(text) <= 80 else text[:79] + "…"


def _names(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _names(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _names(v)
