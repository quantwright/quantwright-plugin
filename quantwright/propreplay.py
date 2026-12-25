# SPDX-License-Identifier: MIT
"""The sizing and risk grid and the `prop_pass` series.

General maths on the user's own inputs, not a recommendation of any size. The user's own past trades are reshuffled
10,000 ways and each reshuffle is walked, exit by exit, through the firm's evaluation rules, at each risk multiple typed.
The answer is a count out of 10,000 for each multiple, in the order typed, with no row marked. It is a described
past: it assumes future trades look like past ones, so it never says "probability" and never says what to trade.

Money appears only as the firm's own evaluation figures (the trailing limit, the profit target, the lock): the
firm's published parameters, not the user's circumstances. There is no balance or net-worth input.

The rules are read on each exit: a dip inside a trade isn't seen. Nothing here reads the network, writes a file
or sends a number anywhere.
"""
from __future__ import annotations

import datetime as dt
import math
import tomllib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .util import Refused, lab_dir, one_line, plain_name

N_PATHS = 10_000
SEED = 20261202
CHUNK = 500
MAX_LEVELS = 20
AMBER_DAYS, REFUSED_DAYS = 14, 30  # amber after 14 days, refused after 30

LINE_TYPED = "rules you typed; verify with your firm"
LINE_DATED = "rules as of {date}; verify with your firm"
LABEL = ("your own past trades, reshuffled 10,000 ways and walked through the rules; a described past, "
         "not a forecast")
READ_ON = ("The rules are read on each exit: a dip inside a trade isn't seen. `qwk prop-rules-sim` walks one real order of days through "
           "a firm's rules and does check a daily loss limit.")
CHECKED = ("Checked: profit target and drawdown limit only. A daily loss limit isn't checked, so a path that breaks one can still count as "
           "passed.")  # in every row's own text: a row is quoted alone
READ = {"firm", "account", "rule_version", "checked_on", "drawdown", "target", "trailing", "lock"}
NOT_USED = "Not used from the rules file: {keys}."
FILE_NOT_USED = "The rules file wasn't used: these are the rules you typed."
NO_PRESET = "No dated rules for {firm}. Type your firm's rules; verify them with your firm."
TOO_OLD = "These rules are older than 30 days and are not used. Type them, or wait for the next check."
AMBER = "These rules were checked {days} days ago; check them with your firm."
NEEDS_RULES = ("Type the firm's rules to replay them: --prop-drawdown <dollars> and --prop-target <dollars>. "
               "Nothing was computed.")


@dataclass(frozen=True)
class Rules:
    drawdown: float
    target: float
    trailing: bool = True
    lock: float = 0.0
    firm: str | None = None
    account: str | None = None
    rule_version: str | None = None
    checked_on: str | None = None   # None: typed by the user
    days_old: int | None = None
    not_used: str | None = None     # what the rules file says that this replay doesn't read

    def line(self) -> str:
        return LINE_DATED.format(date=self.checked_on) if self.checked_on else LINE_TYPED

    def describe(self) -> dict:
        d = {"limit": "trailing" if self.trailing else "static", "drawdown": self.drawdown, "target": self.target,
             "lock": self.lock or None, "line": self.line(), "source": "dated preset" if self.checked_on else "typed"}
        for k in ("firm", "account", "rule_version", "checked_on"):
            if getattr(self, k):
                d[k] = getattr(self, k)
        if self.not_used:
            d["not_used"] = self.not_used
        if self.days_old is not None and self.days_old > AMBER_DAYS:
            d["amber"] = AMBER.format(days=self.days_old)
        return d


def parse_levels(text: str | None) -> list[float]:
    """The risk multiples the user typed, in the order typed. Nothing is added, sorted or dropped."""
    if text is None or not str(text).strip():
        return [1.0]
    out = []
    for part in str(text).split(","):
        try:
            v = float(part)
        except ValueError:
            raise Refused(f"A risk multiple must be a number, not {part.strip()!r}. Nothing was computed.")
        if not math.isfinite(v) or v <= 0:
            raise Refused(f"A risk multiple must be above 0, not {part.strip()}. Nothing was computed.")
        out.append(v)
    if len(out) > MAX_LEVELS:
        raise Refused(f"At most {MAX_LEVELS} risk multiples at a time. Nothing was computed.")
    return out


def _preset(firm: str, account: str | None, path: Path, today: dt.date) -> dict:
    try:
        doc = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused(NO_PRESET.format(firm=firm))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise Refused(f"Not checked: the dated rules file {e}. Nothing was computed.")
    rows = [r for r in doc.get("preset", []) if str(r.get("firm", "")).lower() == firm.lower()]
    if account:
        rows = [r for r in rows if str(r.get("account", "")).lower() == account.lower()]
    if not rows:
        raise Refused(NO_PRESET.format(firm=firm))
    if len(rows) > 1:
        raise Refused(f"More than one account for {firm}: {', '.join(one_line(r.get('account')) for r in rows)}. "
                      "Say which with --prop-account. Nothing was computed.")
    r = rows[0]
    need = ("account", "rule_version", "checked_on", "drawdown", "target")
    miss = [k for k in need if k not in r]
    if miss:
        raise Refused(f"Not checked: the dated rules for {firm} lack {', '.join(miss)}. Nothing was computed.")
    try:
        days = (today - dt.date.fromisoformat(str(r["checked_on"]))).days
    except ValueError:
        raise Refused(f"Not checked: checked_on for {firm} isn't a date (YYYY-MM-DD). Nothing was computed.")
    if days > REFUSED_DAYS:
        raise Refused(TOO_OLD)
    odd = sorted({plain_name(k, "a rule with an unusual name") for k in (set(r) - READ) | (set(doc) - {"preset"})})
    return dict(r, days_old=days, not_used=NOT_USED.format(keys=", ".join(odd)) if odd else None)


def rules_from(*, firm: str | None = None, account: str | None = None, rules_file: Path | None = None,
               drawdown: float | None = None, target: float | None = None, trailing: str | None = None,
               lock: float | None = None, lab=None, today: dt.date | None = None) -> Rules:
    """Dated rules for a firm (a local file, `.quant/prop-rules.toml` by default), with anything the user typed on
    top. Typed numbers win and make the rules "rules you typed"."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    base: dict = {}
    typed = drawdown is not None or target is not None
    if firm:
        try:
            base = _preset(firm, account, rules_file or (lab_dir(lab) / "prop-rules.toml"), today)
        except Refused:
            if drawdown is None or target is None:
                raise
            base = {}
    dd = drawdown if drawdown is not None else base.get("drawdown")
    tg = target if target is not None else base.get("target")
    if dd is None or tg is None:
        raise Refused(NEEDS_RULES)
    for name, v in (("drawdown", dd), ("target", tg)):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise Refused(f"The {name} must be a number above 0. Nothing was computed.")
    tr = trailing if trailing is not None else base.get("trailing", "trailing")
    if tr not in ("trailing", "static"):
        raise Refused("--prop-trailing takes trailing or static. Nothing was computed.")
    lk = lock if lock is not None else float(base.get("lock", 0.0) or 0.0)
    if lk < 0:
        raise Refused("The lock can't be below 0. Nothing was computed.")
    from_preset = bool(base) and not typed
    not_used = base.get("not_used") if base else FILE_NOT_USED if rules_file else None
    return Rules(drawdown=float(dd), target=float(tg), trailing=(tr == "trailing"), lock=float(lk),
                 firm=firm if base or firm else None, account=one_line(base["account"], 60) if base else account,
                 rule_version=one_line(base["rule_version"], 60) if from_preset else None,
                 checked_on=str(base["checked_on"]) if from_preset else None,
                 days_old=base.get("days_old") if from_preset else None, not_used=not_used)


def _outcomes(equity: np.ndarray, r: Rules) -> tuple[int, int, int]:
    """(passed, breached, neither) for a block of paths. `equity` is each path's equity after each exit, starting from 0.
    The trailing level follows the highest equity seen (never below the start) and stops rising at `lock`; a breach is equity at or under the level; a pass is equity at or over the target. On the same exit a
    breach is counted first."""
    n = equity.shape[1]
    if r.trailing:
        peak = np.maximum.accumulate(np.maximum(equity, 0.0), axis=1)
        level = peak - r.drawdown
    else:
        level = np.full_like(equity, -r.drawdown)
    if r.lock > 0:
        level = np.minimum(level, r.lock)
    breach = equity <= level
    hit = equity >= r.target
    bi = np.where(breach.any(axis=1), breach.argmax(axis=1), n)
    pi = np.where(hit.any(axis=1), hit.argmax(axis=1), n)
    passed = (pi < n) & (pi < bi)
    breached = (bi < n) & (bi <= pi)
    return int(passed.sum()), int(breached.sum()), int((~passed & ~breached).sum())


def replay(pnl, rules: Rules, levels: list[float], n_paths: int = N_PATHS, seed: int = SEED) -> list[dict]:
    """One row per risk multiple, in the order given. Every multiple walks the same reshuffles, so rows differ only
    by the multiple. Counts out of `n_paths`. `pnl` has a number for each trade, or its parts' in the order they left. Whole trades are
    drawn and their parts stay together, so every order holds the same exits."""
    parts = [np.atleast_1d(np.asarray(p, dtype=float)) for p in pnl]
    x = np.concatenate(parts) if parts else np.zeros(0)
    size = np.array([len(p) for p in parts], dtype=np.int64)
    first = np.cumsum(size) - size
    if len(parts) < 2 or not np.isfinite(x).all():
        raise Refused("Too few trades to reshuffle (needs 2 or more). Nothing was computed.")
    rows = []
    for m in levels:
        rng = np.random.default_rng(seed)
        tot = np.zeros(3, dtype=np.int64)
        done = 0
        while done < n_paths:
            c = min(CHUNK, n_paths - done)
            idx = rng.permuted(np.tile(np.arange(len(parts)), (c, 1)), axis=1).ravel()
            if (size != 1).any():  # each drawn trade's exits, in their order
                k = size[idx]
                idx = np.repeat(first[idx] - (np.cumsum(k) - k), k) + np.arange(k.sum())
            tot += _outcomes(np.cumsum(x[idx].reshape(c, -1) * m, axis=1), rules)
            done += c
        p, b, o = (int(v) for v in tot)
        rows.append({"risk_multiple": m, "passed": p, "breached": b, "neither": o, "of": n_paths,
                     "text": f"x{m:g}: {p} of {n_paths} simulated paths passed; {b} breached the limit; "
                             f"{o} did neither. " + " ".join(filter(None, (CHECKED, rules.not_used)))})
    return rows


def grid(pnl, rules: Rules, levels: list[float], n_trades: int | None = None) -> dict:
    """The sizing and risk grid: the rows as typed, the firm's rules and the lines that go with them."""
    rows = replay(pnl, rules, levels)
    out = {"label": LABEL, "n_paths": N_PATHS, "trades": n_trades if n_trades is not None else len(pnl),
           "rules": rules.describe(), "rows": rows, "read_on": READ_ON,
           "note": "A formula on the numbers you typed, not a size we suggest."}
    return out


def series(pnl, rules: Rules, levels: list[float]) -> dict:
    """The card's `prop_pass` series: counts out of 10,000 at each multiple typed, in the order typed."""
    rows = replay(pnl, rules, levels)
    return {"x_unit": "Risk multiple (typed by you)", "y_unit": f"Simulated paths passed, of {N_PATHS:,}",
            "labels": [f"x{r['risk_multiple']:g}" for r in rows], "values": [r["passed"] for r in rows],
            "breached": [r["breached"] for r in rows], "neither": [r["neither"] for r in rows], "n_paths": N_PATHS,
            "text": [r["text"] for r in rows],
            "rules": rules.describe(), "label": LABEL, "read_on": READ_ON}
