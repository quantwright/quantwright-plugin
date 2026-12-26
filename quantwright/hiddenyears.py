# SPDX-License-Identifier: MIT
"""Hidden years on your own data: the one record the card, the count band, `qwk run` and the log all read.

The date is the study's seal (`qwk data add --seal <date> --study <id>`, or a download sealed by `qwk data fetch`), else
the lab's own `seal_date` (`qwk lab seal`). A seal covers its study, its lab on its symbol, and its own bars file, whatever
name the run gives its study. A symbol counts without its exchange and separators (`_name`). Where none is named, or another one, only
prices that are the sealed bars' own make it the same market (`_told`), and the look says it was matched by price. Where they can't tell,
that is said and no look is logged, because a look can't be taken back; two names with nothing in common are then two markets. A look is a result that read a day on or after the date: the stated end, or the last exit when
that is later. Each such result is one `holdout_look` line in the lab's log, which can't be erased, and one beside the seal.
Nothing is blocked: the run goes ahead, and what it saw is said and kept. Seals and looks are read from ~/.qwk and from the project's
.qwk (util.qwk_homes); of two seals for one study the earlier date holds.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from . import records
from .data import specs
from .lab import graph
from .lab.common import find_lab, read_lab
from .util import LOOKS, Refused, file_sha256, iso, one_line, qwk_home, qwk_homes, say_once, unknown_folders, utcnow

UNDATED = ("hidden years start on {date}; this run didn't state its dates (start and end in the results file), so qwk can't tell whether it "
           "read them")
STRAY = ("trade {row} of the list, which was left out, has a date in the hidden years (from {date}): {day}. The stated end or the bars stop before "
         "them, so no look was logged; check that row")
TWO_SEALS = "qwk: study '{study}' has two seals, from {a} and from {b}. The earlier date holds."


def _seals(root: Path | None = None) -> list[dict]:
    """Every seal, each with the folder it lies in (`home`); a study's earliest date first, and one opened before one that wasn't."""
    out = []
    for h in qwk_homes(lab=root):
        for f in (h / "seals").glob("*.json"):
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(r, dict) and r.get("seal_date"):
                out.append((f.name, r["seal_date"], not r.get("opened_on"), {**r, "home": h}))
    return [x[3] for x in sorted(out, key=lambda x: x[:3])]


def _bars_of(rec: dict, root: Path | None) -> Path:
    """The sealed dataset's bars, by their content. An older record has the dataset's number only: then by the file it was made from, and
    in the seal's own folder first."""
    from .data import catalog
    homes = qwk_homes(lab=root)
    return catalog.bars_path(rec["ds_id"], rec["version"], [rec["home"], *homes] if rec.get("home") else homes, rec.get("data_root"), rec.get("file_sha256"))


def _lab_date(root: Path) -> str | None:
    try:
        d = str(read_lab(root).get("seal_date") or "")[:10]
    except Exception:  # no lab here, or a lab.toml that can't be read
        return None
    return d if re.fullmatch(r"\d{4}-\d\d-\d\d", d) else None


def _looks(study: str | None, lab) -> list[dict]:
    return [e for e in records.read(lab) if e.get("kind") == "holdout_look" and study in (None, e.get("study"))]


def _home_looks(study: str | None, lab=None) -> list[dict]:
    """The looks at a study's sealed years kept beside the seals, so the same study in another folder goes on counting."""
    lines = []
    for h in qwk_homes(lab=lab):
        try:
            lines += (h / "seals" / LOOKS).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict) and study in (None, e.get("study")):
            out.append(e)
    return out


def logged(lab=None) -> int:
    """How many lines on looks there are, in the lab's log and beside the seals. More after a run than before: it was a new look."""
    return len(_looks(None, lab)) + len(_home_looks(None, records._root(lab)))


def _what(params: dict) -> str | None:
    """What a look looked at: the trades, else the run. The same result shown again is the same look."""
    return params.get("trades") or params.get("run")


def _seen(study: str | None, lab, sealed: bool) -> list[str]:
    seen = [_what(e.get("params") or {}) or e.get("run_id") for e in _looks(study, lab)]
    return list(dict.fromkeys(seen + ([_what(e) for e in _home_looks(study, records._root(lab))] if sealed else [])))


def _name(symbol: str | None) -> str:
    """A symbol without its exchange, its separators and a future's contract: NASDAQ:AAPL is AAPL, BTC-USD is BTCUSD, ESZ4 is ES."""
    s = str(symbol or "").strip().upper()
    tail = re.sub(r"\d*!$", "", s.rpartition(":")[2])
    return next((r for r in map(specs.root_of, (s, tail)) if r in specs.FUTURES), re.sub(r"[\W_]+", "", tail))


def _covers(rec: dict, study: str, root: Path, symbol: str | None, bars: Path | None, fills: tuple | None = None) -> bool | str | None:
    """Whether a run falls under this seal ("price" when only its prices say so); None when it is a run in its lab on a market that can't
    be told."""
    if rec.get("study") == study:
        return True
    if bars is not None and rec.get("file_sha256") and _is_file(bars, rec, root):
        return True
    if rec.get("lab") != str(root.resolve()):
        return False
    fills = fills or (_fills_of_bars(bars) if bars else None)
    same = _same_market(rec, *fills, root) if fills else None
    mine, its = _name(symbol), _name(rec.get("symbol"))
    if mine and mine == its:  # one ticker on two exchanges can be two markets (NYSE:ES, CME:ES): then the prices say another one
        return None if same is False and str(symbol).strip().upper() != str(rec["symbol"]).strip().upper() else True
    if same is True:
        return "price"
    if same is None and mine and its and mine not in its and its not in mine:
        return False  # two names with nothing in common: said each time, this would show on one unrelated run in ten
    return None if same == "near" else same


def _fills_of_bars(bars: Path) -> tuple | None:
    """(days, prices) of a bars file: its closes."""
    from . import card
    try:
        b = card.read_bars(bars)
        return card._day_of(card._bar_ts(b)), b["close"]
    except (Refused, OSError, ValueError, KeyError):
        return None


# Prices prove a market only when they fix its level this closely. Measured on made-up series (tests/ka/test_ka24_same_market.py): the
# sealed bars' own fills are known from 6 at open or close, and inside the bar from about 60 (a currency), 100 (a stock) or 200 (a
# coin); other markets, dollar pegs and trackers 0.2% or 0.5% away never were.
OWN = 0.0001  # a fill this near the day's open or close is that price, and one this far outside the day's range is not the market's
WIDTH = 0.001  # how far all the fills could move together and still lie inside their days
STEP = 0.0005  # the sealed prices' own step, as a share of the price: written coarser (cents under 20 dollars), two markets close by agree
MOVED = 0.01  # how far the sealed closes moved over those days (the middle four fifths), so that a pegged price proves nothing


def _same_market(rec: dict, days: np.ndarray, px: np.ndarray, root: Path | None = None) -> bool | str | None:
    """Whether these prices are the sealed bars' own on those days: see _told. None when the sealed bars can't be read."""
    from . import card
    try:
        b = card.read_bars(_bars_of(rec, root))
    except (Refused, OSError, ValueError, KeyError):
        return None
    at, first = np.unique(card._day_of(card._bar_ts(b)), return_index=True)
    return _told(at, b["open"][first], np.minimum.reduceat(b["low"], first), np.maximum.reduceat(b["high"], first),
                 b["close"][np.append(first[1:], len(b["close"])) - 1], days, px)


def _step(prices: np.ndarray) -> float:
    """The step these prices are written in: a cent when nine in ten are whole cents, more when they never stand that close."""
    p = np.unique(np.round(prices, 8))
    decimal = next((10.0 ** -d for d in range(8) if np.mean(np.abs(p - np.round(p, d)) < 1e-9) >= 0.9), 0.0)
    return max(decimal, float(np.min(np.diff(p)))) if len(p) > 1 else decimal


def _told(at, first, low, high, close, days, px) -> bool | str | None:
    """True: the fills are these daily bars' own prices. "near": at least half lie inside the day's range (of one or two
    fills, all), which a tracker or a peg does too. None, can't tell: fewer than three fills to compare, or another level that keeps step
    with the closes (adjusted prices, other units). False: another market."""
    order = np.argsort(days, kind="stable")
    days, px = days[order], px[order]
    i = np.minimum(np.searchsorted(at, days), len(at) - 1)
    ok = (at[i] == days) & (px > 0) & (low[i] > 0)
    i, px = i[ok], px[ok]
    up, down, level = np.log(high[i] / px), np.log(low[i] / px), np.log(px / close[i])
    inside = float(np.mean((up >= -0.002) & (down <= 0.002))) if len(px) else 0.0
    if len(px) < 3:
        return "near" if inside == 1 else None
    if _step(np.concatenate([first, low, high, close])) <= STEP * np.median(close[i]) and up.min() >= -OWN and down.max() <= OWN and len(np.unique(i)) >= 5 and np.subtract(*np.quantile(np.log(close[i]), (0.9, 0.1))) >= MOVED:
        exact = int(np.sum((np.abs(level) <= OWN) | (np.abs(np.log(px / first[i])) <= OWN)))
        if exact >= max(5, len(px) / 5) or len(px) >= 40 and up.min() - down.max() <= WIDTH:
            return True
    if inside >= 0.5:
        return "near"
    half = len(px) // 2
    drift = float(np.median(np.abs(level[half:] - level[:-half])))
    return None if drift <= 4 * float(np.median(np.log(high[i] / low[i]))) else False


def _is_file(bars: Path, rec: dict, root: Path | None = None) -> bool:
    """The bars are the file that was sealed, or a copy the catalogue made of it."""
    try:
        if file_sha256(bars) == rec["file_sha256"]:
            return True
        its = _bars_of(rec, root)
        return bars.resolve() == its.resolve() or bars.name == its.name and _root_beside(bars) == _root_beside(its)
    except (OSError, ValueError, KeyError, Refused):
        return False


def _root_beside(bars: Path) -> str:
    return json.loads((bars.resolve().parent / "manifest.json").read_text(encoding="utf-8"))["data_root"]


def of(study: str, lab=None, symbol: str | None = None, bars: str | Path | None = None, fills: tuple | None = None) -> dict | None:
    """{date, looks, text, study} for the hidden years a study or a run falls under, or None when none are set: the study's own
    seal, else one set in this lab on the same market or on the same bars file, whatever the run called its study. `fills`: the
    days and prices of the trades (fills_of)."""
    root = records._root(lab)
    found = [(r, how) for r in _seals(root) if (how := _covers(r, study, root, symbol, Path(bars) if bars else None, fills))]
    rec, how = min(found, key=lambda f: (f[0].get("study") != study, f[1] == "price", f[0]["seal_date"]), default=(None, None))
    if rec and len(dates := sorted({r["seal_date"] for r, _ in found if r.get("study") == rec.get("study")})) > 1:
        say_once(TWO_SEALS.format(study=rec.get("study"), a=dates[0], b=dates[-1]))
    date = rec["seal_date"] if rec else _lab_date(root)
    if not date:
        return None
    under = rec["study"] if rec else None  # the lab's own date is one set of hidden years for every study
    n = len(_seen(under, lab, rec is not None))
    text = f"{'sealed at download' if rec and rec.get('kind') == 'sealed' else 'self-sealed'} from {date}"
    if n:
        text += ", looked at once" if n == 1 else f", looked at {n} times (no longer a hold-out)"
    else:
        text += f", opened on {rec['opened_on']}" if rec and rec.get("opened_on") else ", not looked at"
    matched = f", matched by price to {one_line(rec.get('symbol') or 'its sealed bars')} (study '{under}')" if how == "price" else ""
    if rec and study and under != study:
        text += matched or f" (set for study '{under}')"
    return {"date": date, "looks": n, "text": text, "study": under, "matched": matched}


DAY = r"(?:19|20)\d\d-?[01]\d-?[0-3]\d"
_FROM = r"(?:start|begin|since|from)"
WHICH = re.compile(rf"((?<![a-z]){_FROM}|(?<!-)>)|(?<![a-z])(?:end|until|stop|to(?![a-z_]))|<", re.I)  # what stands before a date in code: a start, or an end
QUOTED = re.compile(r"""["']([^"'\n]+\.(?:parquet|csv|txt|feather|gz|zip))["']""", re.I)
IN_CODE = re.compile(rf"""["']({DAY})(?=["'T ])|\bdate(?:time)?\((\d{{4}}),\s*(\d\d?),\s*(\d\d?)""")
NOT_BARS = re.compile(r"out|trade|result|fill|cost|order|signal|equity|save|write|log", re.I)
OPTION = re.compile(r"""["'](--?[A-Za-z][\w-]*)["']""")
FALLBACK = re.compile(r"\belse\b|\bdefault\b|\bor\b|\.get\(|\bgetenv\(|^\s*def\s")
OTHERWISE = re.compile(r"\s*(?:else|except\b[^:]*):\s*(?:#.*)?$")  # the line above a fallback
SCRIPT = (".py", ".r", ".jl", ".js", ".ts", ".rb")
TAKES = {"-w", "-x", "-p", "--python", "--with", "--directory", "--project", "--env-file", "-n"}  # an interpreter's options that take the next word
BEFORE = {"timeout", "gtimeout", "sudo", "stdbuf", "caffeinate"}  # programs that run the command after them


def _script(words: list[str]) -> int | None:
    """Where in a command's words the script stands that an interpreter runs, or that is run itself; None for any other program."""
    from .runner import INTERPRETERS
    k = 0
    while k < len(words):
        w = words[k].lower()
        base = re.sub(r"(?:\.exe)?$", "", re.split(r"[/\\]", w)[-1])
        if w.endswith(SCRIPT):
            return k
        if w in ("-c", "-m", "-"):
            return None
        if w in TAKES:
            k += 1
        elif not (w.startswith("-") or base in INTERPRETERS | BEFORE or k and re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", w) or re.fullmatch(r"python[\d.]+", base) or re.fullmatch(r"[a-z_$][\w:]*=.*", w)):
            return None
        k += 1
    return None


def _is_bars(word: str, before: str, at: Path) -> bool:
    """Whether an argument is a file of bars to read: not one the script writes, nor a trade list or a costs file."""
    opt, _, name = word.rpartition("=")
    f = at / name
    if NOT_BARS.search(opt or (before if before.startswith("-") else "")) or NOT_BARS.search(f.name) or not QUOTED.match(f'"{f.name}"') or not f.is_file():
        return False
    if f.suffix.lower() not in (".csv", ".txt"):
        return True
    with open(f, encoding="utf-8", errors="replace") as lines:
        return "close" in lines.readline(2000).lower()


def _read_in(code: str, words: list[str], given: bool) -> list[str]:
    """The data files a script names. `given`: the command names one itself; then a name the script only falls back to (`else "bars.csv"`, a
    default) isn't read, whether it stands on that line or in a variable used there. A default of an option the command leaves out is."""
    lines = code.splitlines()
    options = {w.partition("=")[0] for w in words}
    falls = [x for above, x in zip(["", *lines], lines) if (FALLBACK.search(x.partition("#")[0]) or OTHERWISE.match(above))
             and (not (o := OPTION.findall(x)) or options & set(o))] if given else []
    out = []
    for x in lines:
        for m in QUOTED.finditer(x):
            var = re.match(r"\s*(\w+)\s*(?::[^=]*)?=\s*$", re.sub(r"(?:pathlib\.)?Path\(\s*$", "", x[:m.start()]))
            used = [y for y in lines if var and y is not x and re.search(rf"\b{var[1]}\b", y.partition("#")[0])]
            if not (given and (x in falls or used and all(y in falls for y in used))):
                out.append(m[1])
    return out


def _day(text: str) -> str:
    d = text.replace("-", "")
    return f"{d[:4]}-{d[4:6]}-{d[6:]}"


def _typed_days(words: list[str]) -> tuple[list[str], bool]:
    """The days a command names as words of their own (never one inside a file's name), and whether one of them may be an end:
    not when it stands behind a start option."""
    days, stops = [], False
    for before, word in zip(["", *words], words):
        name, _, value = word.rpartition("=")
        for part in value.split(","):
            if m := re.match(rf"({DAY})(?=$|[T :/])", part):
                days.append(_day(m[1]))
                stops |= not re.match(rf"--?{_FROM}(?![a-z])", name or before, re.I)
    return days, stops


def _may_open(words: list[str], code: str, seal: str) -> bool:
    """Whether a run may read the days from `seal` on: the command names one; or it names no end, and the script names one, or no end either."""
    days, stops = _typed_days(words)
    if stops or any(d >= seal for d in days):
        return any(d >= seal for d in days)
    ends = []
    for line in code.splitlines():
        for m in IN_CODE.finditer(line):
            said = [w[1] for w in WHICH.finditer(line[:m.start()])]
            name = re.match(r"\s*(\w+)\s*=[^=]", line)  # `HIDDEN_FROM = ...` is an end when the code only keeps what is before it
            before = name and re.search(rf"<=?\s*{name[1]}\b", code) and not re.search(rf">=?\s*{name[1]}\b", code)
            if before or not (said and said[-1]):  # the nearest word or sign before the date isn't one for a start
                ends.append(_day(m[1]) if m[1] else f"{int(m[2]):04d}-{int(m[3]):02d}-{int(m[4]):02d}")
    return not ends or any(d > seal for d in ends)


def opens(command: str, lab=None) -> dict | None:
    """{study, date, logged} when a shell command runs a script over the file whose last years a study hides, those years are still unopened, and
    nothing shows that the run stops before them (_may_open). The file is known by its content, as an argument or as a name written in the
    script. `logged`: the command goes through `qwk run`. A guess from the command and the script's text: the limits are in hooks/README.md."""
    from .lab.hooks import _files_named, _segments, _split
    from .runner import LEAD, VIA_QWK
    root = records._root(lab)
    seals = [r for r in _seals(root) if r.get("kind") == "self" and r.get("file_sha256") and not r.get("opened_on")]
    if not seals:
        return None
    at = Path()
    command = re.sub(r"\\(?=[\w.])", "/", command)  # PowerShell's paths
    for seg in (part for s in _segments(command) for part in re.split(r"\$\(|`", s)):
        seg = LEAD.sub("", seg)
        seg = re.sub(r"\)[\"']?\s*$", "", seg) if seg.count(")") > seg.count("(") else seg  # the end of `(cd data && ...)` or `$(...)`
        words = _split(seg)
        if words[:1] == ["cd"] and len(words) == 2:
            at = at / Path(words[1]).expanduser()
        logged, whole = VIA_QWK.search(seg.split(" -- ", 1)[0]) is not None, words
        if logged:
            words = words[words.index("--") + 1:] if "--" in words else []
        k = _script(words)
        if k is None or not (at / words[k]).is_file():
            continue
        code = (at / words[k]).read_text(encoding="utf-8", errors="replace")[:1_000_000]
        files = set(_files_named([x for w in words[k + 1:] for x in {w, w.rpartition("=")[2]}], at))
        given = any(_is_bars(w, before, at) for before, w in zip(words[k:], words[k + 1:]))
        files |= {f for n in _read_in(code, words[k + 1:], given) if (f := at / n).is_file()}
        for rec in seals:
            raw = next((f for h in qwk_homes(lab=root) if (f := h / "raw" / rec["file_sha256"]).is_file()), None)  # its size spares reading a big file
            if (any((raw is None or f.name == "bars.parquet" or f.stat().st_size == raw.stat().st_size) and _is_file(f, rec, root) for f in files)
                    and _may_open(whole, code, rec["seal_date"]) and not _seen(rec["study"], lab, True)):
                return {"study": rec["study"], "date": rec["seal_date"], "logged": logged}
    return None


def days_of(tr) -> dict:
    """What a trade list says of its days: `last`, the last one of its rows, also of a row left out for its side or a number; `doubt`, the day and
    the number of each row whose times are in doubt; `unknown`, whether a trade was entered whose exit isn't known."""
    from . import card
    a, b = (np.where(tr.every[k] < card.OPEN, tr.every[k], np.iinfo(np.int64).min) for k in ("entry_ts", "exit_ts"))
    t, doubt = np.maximum(a, b), tr.every["doubt"]
    return {"last": str(card._day_of(t[~doubt].max())), "doubt": [(str(card._day_of(t[i])), int(i) + 1) for i in np.flatnonzero(doubt)],
            "unknown": bool(((a > b) & (tr.every["exit_ts"] == card.OPEN)).any())}


def reached(date: str, days: dict, end: str | None, bars) -> tuple[str | None, str | None]:
    """(the last day read, what to say of a row whose times are in doubt). One such row is no look when the run stopped before the hidden
    years: a look can't be taken back, and the row may hold a typing error. Where it stopped is where its bars end, else the end it states."""
    last = max((d for d in (end, days.get("last")) if d), default=None)
    there = [d for d in days.get("doubt", ()) if d[0] >= date]
    if (last or "") >= date or not there:
        return last, None
    day, row = max(there)
    if len(there) == 1 and ((_bars_end(Path(bars)) if bars else None) or end or date) < date:
        return last, STRAY.format(row=row, date=date, day=day)
    return day, None


def untold(study: str, days: dict, end: str | None, lab, symbol: str | None, bars, fills: tuple | None, stated: bool = True) -> str | None:
    """The note when the lab has hidden years on a market this may or may not be."""
    root = records._root(lab)
    for r in _seals(root):
        last, stray = reached(r["seal_date"], days, end, bars)
        into, undated = (last or "") >= r["seal_date"], not stated and not bars and days.get("unknown")
        if (stray or into or undated) and _covers(r, study, root, symbol, Path(bars) if bars else None, fills) is None:
            if not into:
                return stray or UNDATED.format(date=r["seal_date"])
            return (f"this lab has hidden years from {r['seal_date']} (study '{r['study']}'{', ' + one_line(r['symbol']) if r.get('symbol') else ''}), and "
                    f"qwk can't tell from the prices whether this is the same market: no look was logged. If it is, run it with --study {r['study']}")
    return None


def note(study: str, *, days: dict, end: str | None, stated: bool, lab=None, run: str | None = None, trades: str | None = None,
         symbol: str | None = None, bars: str | Path | None = None, fills: tuple | None = None, same: tuple = (), what: str = "this run read") -> str | None:
    """Compare what was read with the hidden years and log the look if it reached them. What to tell the user, or None.
    `days`: days_of the trades; `end`: the last date stated or asked for; `stated`: that no dates are missing.
    `trades`: the sha256 of the trades shown; `same`: earlier run ids of the same version."""
    hidden = of(study, lab, symbol, bars, fills)
    if not hidden:
        said = untold(study, days, end, lab, symbol, bars, fills, stated)
        return said or ((k := not_known(lab)) and f"hold-out {k}")
    date, under = hidden["date"], hidden["study"]
    last_day, stray = reached(date, days, end, bars)
    if stray:
        return stray
    if last_day is None or last_day < date:
        to = None if stated or bars is None else _bars_end(Path(bars))
        if stated or (last_day is not None and (not days.get("unknown") if to is None else to < date)):
            return None
        return UNDATED.format(date=date)
    seen = _seen(under, lab, under is not None)
    if not {trades, run, *same} & set(seen) - {None}:
        params = {"run": run, "trades": trades, "from": date, "to": last_day, "study": study}
        root = records._root(lab)
        if (root / ".quant").is_dir() or (root / "research" / "graph").is_dir():
            records.record(f"hidden years read by {run or 'a trade list'}", under or study, params=params, lab=lab, kind="holdout_look")
        if under:
            _keep_home({**params, "study": under, "lab": str(root.resolve()), "at": iso(utcnow())})
    set_for = hidden["matched"] or f" (set for study '{under}'; this is study '{study}')" if under and under != study else ""
    return f"{what} the hidden years (from {date}): look {of(study, lab, symbol, bars, fills)['looks']}{set_for}"


def _keep_home(look: dict) -> None:
    try:
        kept = qwk_home() / "seals" / LOOKS
        kept.parent.mkdir(parents=True, exist_ok=True)
        with open(kept, "a", encoding="utf-8") as f:
            f.write(json.dumps(look, sort_keys=True) + "\n")
    except (OSError, Refused):  # the lab's own log has it
        pass


def _bars_end(bars: Path) -> str | None:
    from . import card
    try:
        return str(np.datetime64(int(card._bar_ts(card.read_bars(bars))[-1]), "ns"))[:10]
    except (Refused, OSError, ValueError, KeyError, IndexError):
        return None


def _list(path: str | Path | None) -> dict:
    """{days, symbol, trades, fills} of a trade list: days_of it, its one symbol, its sha256, its days and prices. {} for one the
    card can't read, which says nothing about dates; {refused}
    when that is a list refused as a whole."""
    from . import card
    if not path:
        return {}
    try:
        tr = card.read_trades(Path(path), open_ok=True)
        if not len(tr["exit_ts"]):
            return {}
        return {"days": days_of(tr), "symbol": symbol_of(tr), "trades": file_sha256(Path(path)),
                "fills": fills_of(tr)}
    except Refused:
        return {"refused": True}
    except Exception:
        return {}


def symbol_of(tr: dict) -> str | None:
    """The one symbol a trade list names, or None: none, or several."""
    names = set(tr["symbol"] or [])
    return names.pop() if len(names) == 1 else None


def fills_of(tr: dict) -> tuple:
    """(days, prices) of every fill in a trade list."""
    from . import card
    closed = tr["exit_ts"] < card.OPEN
    return (card._day_of(np.concatenate([tr["entry_ts"], tr["exit_ts"][closed]])),
            np.concatenate([tr["entry_price"], tr["exit_price"][closed]]))


def not_known(lab=None) -> str | None:
    """What a card says in place of "no hold-out set" where the project came with records of hidden years that aren't used, or its log
    has a look whose seal isn't on this computer. Nothing is taken from those records but that they are there."""
    root = records._root(lab)
    if any(any((f / "seals").glob("*.json*")) for f in unknown_folders(root)):
        return "not known (this project came with hold-out records that qwk doesn't use)"
    logged = {e.get("study") for e in graph.read(root) if e.get("by") == SEAL_BY or
              e.get("kind") == "holdout_look" and {"from", "to"} <= set(e.get("params") or {})}
    if logged - {r.get("study") for r in _seals(root)}:
        return "not known (this project's log tells of hidden years whose record isn't on this computer)"
    return None


SEAL_BY = "hold-out seal"  # the line a seal leaves in the lab's log, which stays with the project when ~/.qwk doesn't


def note_seal(study: str) -> None:
    lab = find_lab(Path.cwd())
    try:
        if lab:
            graph.append(lab, "register", {"by": SEAL_BY, "study": study})
    except graph.LogError:  # the log can't be written; the seal itself is kept
        pass


def undated(event: dict, lab=None) -> str | None:
    """What can't be told of a run that states no dates and whose trade list is refused as a whole, where hidden years may be meant."""
    res, root = event.get("result") or {}, records._root(lab)
    if (event.get("tested") or {}).get("end") or not _list((res.get("trades") or {}).get("path")).get("refused"):
        return None
    path = (res.get("bars") or {}).get("path")
    bars = Path(path) if path else None
    end = _bars_end(bars) if bars else None
    hidden = of(event["study"], lab, None, bars)
    dates = [hidden["date"]] if hidden else [r["seal_date"] for r in _seals(root) if _covers(r, event["study"], root, None, bars) is None]
    return UNDATED.format(date=min(dates)) if dates and (end is None or end >= min(dates)) else None


def note_run(event: dict, lab=None) -> str | None:
    """The note for a logged run, from its stated dates, its trade list and its bars."""
    res, tested = event.get("result") or {}, (event.get("tested") or {}).get("end")
    got = _list((res.get("trades") or {}).get("path"))
    if got.get("refused") and not tested:
        return undated(event, lab)
    same = [e["run_id"] for e in records.read(lab) if event.get("run_key") and e.get("run_key") == event["run_key"] and e.get("run_id")]
    return note(event["study"], days=got.get("days") or {}, end=tested, stated=bool(tested), lab=lab,
                run=event["run_id"], trades=got.get("trades"), symbol=got.get("symbol"), bars=(res.get("bars") or {}).get("path"),
                fills=got.get("fills"), same=tuple(same))


def first_look(study: str, trades: str | Path | None, *, end: str | None, bars: str | None = None, lab=None) -> bool:
    """Whether a run that isn't logged yet reached hidden years nobody has looked at. Logs nothing."""
    got = _list(trades)
    hidden = of(study, lab, got.get("symbol"), bars, got.get("fills"))
    if not hidden or hidden["looks"] or got.get("refused"):
        return False
    last, stray = reached(hidden["date"], got.get("days") or {}, end, bars)
    return not stray and (last or "") >= hidden["date"]


def note_trades(study: str, trades: str | Path | None, *, end: str | None = None, bars: str | Path | None = None, lab=None,
                run: str | None = None, what: str = "these trades reach") -> str | None:
    """The note for a trade list a command describes, with the last date it was asked for."""
    got, end = _list(trades), str(end)[:10] if end else None
    return note(study, days=got.get("days") or {}, end=end, stated=True, lab=lab, run=run, trades=got.get("trades"), symbol=got.get("symbol"), bars=bars,
                fills=got.get("fills"), what=what) if end or got.get("days") else None


def band_text(lab: Path) -> str | None:
    """The count band's part: every sealed study of this lab, or None."""
    root = Path(lab).resolve()
    studies = list(dict.fromkeys(e.get("study") for e in records.read(root)))
    mine = dict.fromkeys(r["study"] for r in _seals(root) if r.get("study") in studies or r.get("lab") == str(root))
    parts = [f"{h['text']} ({s})" for s in mine if (h := of(s, root))]
    if _lab_date(root) and (h := of("", root)):
        parts.append(h["text"])
    return "; ".join(parts) or None
