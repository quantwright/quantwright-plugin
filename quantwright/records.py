# SPDX-License-Identifier: MIT
"""`qwk record` and `quantwright.record()`: log one version you tried, on your machine.

Each call appends one hash-chained event to the lab's one log, `research/graph/events.jsonl`, through
the graph's API, so the count line reads one source and no version is counted twice. These are *logged* tries: self-reported,
and an agent can skip them. Only the server's count is one others can rely on.
"""
from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

from .lab import graph
from .util import Refused, canonical, file_sha256, iso, lab_dir, sha256_hex, utcnow

_KIND_TO_TYPE = {"version": "version", "holdout_look": "holdout_spend"}
COUNTED_KINDS = ("version", "robust")  # `robust` events logged from 22 Dec 2026 on carry `counted: false`
BY = "qwk record"


TRIES_MAX = 1_000_000


def whole_tries(v) -> int | None:
    """A number of tries as someone stated it (a results file's `tries`, `qwk tries-declared`), or None when it isn't a
    whole number from 1 to TRIES_MAX."""
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= TRIES_MAX else None


def _root(lab) -> Path:
    return lab_dir(lab).parent


def read(lab=None) -> list[dict]:
    """The events `qwk record` wrote, from the lab's one log, `research/graph/events.jsonl`."""
    return [e for e in graph.read(_root(lab)) if e.get("by") == BY]


def verify_chain(lab=None) -> list[str]:
    """Problems in the lab's log (an edited or reordered line, or one taken from the middle), or []. Lines cut from
    the end, or a log rewritten with its chain recomputed, are not caught: they read as a log never written."""
    code, lines = graph.verify(_root(lab))
    return lines[:1] if code else []


def changed_by_hand(lab=None) -> str | None:
    """What to say beside a count when the log no longer verifies: a line was edited, or taken out of the middle."""
    lines = verify_chain(lab)
    at = re.search(r"at line (\d+)", lines[0]) if lines else None
    return (f"the log was changed by hand{f' at line {at[1]}' if at else ''}, so this count can be too low (`qwk graph verify`)"
            if lines else None)


def passed_over(run_id: str, ev: dict, lab=None, study: str | None = None) -> str | None:
    """What `latest` left out: tries newer than the run it named that have no trade list."""
    if run_id != "latest":
        return None
    vs = [e for e in read(lab) if e.get("kind") == "version" and study in (None, e.get("study"))]
    newer = len(vs) - 1 - max(i for i, e in enumerate(vs) if e["run_id"] == ev["run_id"])
    return (f"{ev['run_id']} ({tidy(ev['label'], lab)}), the newest version with a trade list; {newer} newer {'try has' if newer == 1 else 'tries have'} none."
            if newer else None)


def run_key(code: list | None, params: dict | None, dataset: str | None, bars: str | Path | None,
            output: str | None = None) -> str | None:
    """The run cache key: the code's bytes, the parameters and the data it read, and for
    `qwk run` the run's own output (a setting changed in a file the command does not name
    changes the output, so it is a new version). None when neither code nor output was given (then the label names
    the version, as before)."""
    if not code and output is None:
        return None
    parts = {"code": sorted(file_sha256(Path(c).resolve()) for c in code or []), "params": params or {},
             "dataset": dataset, "bars": file_sha256(Path(bars).resolve()) if bars else None}
    if output is not None:
        parts["output"] = output
    return sha256_hex(canonical(parts))


def tidy(label, lab=None) -> str:
    """A version's name without the user's folders: a path in the lab from there, one under home from `~`. The name reaches cards
    and exports."""
    text = str(label)
    for base, lead in ((_root(lab).resolve(), ""), (_root(lab), ""), (Path.home().resolve(), "~/"), (Path.home(), "~/")):
        for sep in ("/", "\\"):
            if len(str(base)) > 1:
                text = text.replace(str(base) + sep, lead)
    return text


def record(label: str, study: str = "default", **kw) -> str:
    """Log one version. Returns its run id (an earlier one on a cache hit). See record_hit."""
    return record_hit(label, study, **kw)[0]


def record_hit(label: str, study: str = "default", *, params: dict | None = None, trades: str | Path | None = None,
               bars: str | Path | None = None, capital: float | None = None, mode: int | None = None,
               dataset: str | None = None, source: str | None = None, lab=None, kind: str = "version",
               code: list | None = None, output: str | None = None, settings: dict | None = None, older: str | None = None,
               tested: tuple[str, str] | None = None, tries: int = 1,
               figures: dict | None = None, rule: str | None = None, same_rule_as: str | None = None) -> tuple[str, bool]:
    """Log one version. Returns (its run id, whether it hit the cache: an earlier version with the same key, so
    nothing new was logged). Raises Refused if the lab's log can't be written.

    With `code`, the same code, parameters and data again is a cache hit: the earlier run id comes back and nothing
    new is logged, so re-running unchanged code counts as one try. `tries`: how many settings this one run
    tried itself (a sweep inside the backtest); the version counts that many. With an `output` (`qwk run`), the bars and the
    account are what the checks need beside the version, not part of its key: naming new ones on a re-run logs the version
    again with them (`updates` says what they were) and counts nothing. `settings` stand for `params` in the key; `older` is the
    key an earlier qwk gave the same run, so a repeat after an upgrade is no new try. `rule`: the run's rule without its dates
    (samerule.rule_id); `same_rule_as`: the counted run whose rule this one opens the hidden years with, so it counts nothing."""
    if not label or not str(label).strip():
        raise Refused("A record needs a --label naming the version you tried. Nothing was logged.")
    if mode is not None and mode not in (3, 4):
        raise Refused("qwk records runs on your own data (mode 3) or Sim (mode 4) only. Nothing was logged.")
    what = "look at the hidden years" if kind == "holdout_look" else "run"
    try:
        key = run_key(code, params if settings is None else settings, dataset, bars if output is None else None, output) if kind == "version" else None
        exit_test = tested_exit(study, trades, lab) if kind == "version" else None
        same = [e for e in read(lab) if key and e.get("study") == study and e.get("kind") == "version"
                and e.get("run_key") in (key, older or key) and e.get("exit_test") == exit_test]
        old = same[-1] if same else {}
        key = old.get("run_key") or key
        had = old.get("result") or {}
        fp = Path(bars).resolve() if bars is not None else None
        named = {"path": str(fp), "sha256": file_sha256(fp)} if fp else None
        updates = {}
        if named and named["sha256"] != (had.get("bars") or {}).get("sha256"):
            updates["bars"] = (had.get("bars") or {}).get("path")
        if capital is not None and capital != old.get("capital"):
            updates["capital"] = old.get("capital")
        if same and not updates:
            return old["run_id"], True
        result = {k: had[k] for k in ("trades", "bars") if k in had}
        if trades is not None:
            result["trades"] = keep_trades(trades, lab)
        if named:
            result["bars"] = named
        capital = old.get("capital") if capital is None else capital
        body = {"v": 1, "by": BY, "kind": kind, "study": study, "label": tidy(label, lab), "at": iso(utcnow()),
                "params": params or {}, "result": result, "capital": capital, "mode": mode,
                "dataset": dataset, "source": source, "run_key": key}
        if same:
            body["updates"] = updates
        if exit_test:
            body["exit_test"] = exit_test
        if tested:  # the first and last date the run read
            body["tested"] = {"start": tested[0], "end": tested[1]}
        if tries > 1:
            body["tries"] = tries
        if figures or old.get("figures"):  # net, hold and trades as the run gave them, for the figures check
            body["figures"] = figures or old["figures"]
        if rule or old.get("rule"):
            body["rule"] = rule or old["rule"]
        if same_rule_as := old.get("same_rule_as") if same else None if exit_test else same_rule_as:
            body.update(same_rule_as=same_rule_as, counted=False)
        body["run_id"] = "run-" + secrets.token_hex(6)
        graph.append(_root(lab), _KIND_TO_TYPE.get(kind, "run"), body)
        return body["run_id"], bool(same)
    except graph.LogError as e:
        raise Refused(f"Couldn't log this {what} in the lab's graph ({e.text}), so it isn't counted.")
    except (OSError, ValueError) as e:
        raise Refused(f"Couldn't log this {what} in the lab's graph ({e}), so it isn't counted.")


def keep_trades(trades: str | Path, lab=None) -> dict:
    """Copy a version's trade list to `.quant/state/trades/<sha256>.csv`, so the next run writing the same file doesn't
    take this version away. A TradingView export is not copied (its results stay out of saved files): the log keeps its
    path and hash, as before."""
    from .data import peek
    fp = Path(trades).resolve()
    raw = fp.read_bytes()
    sha = sha256_hex(raw)
    if (peek.fingerprint(fp) or "").startswith("tradingview"):
        return {"path": str(fp), "sha256": sha}
    kept = lab_dir(lab).resolve() / "state" / "trades" / (sha + fp.suffix)
    if not kept.exists():
        kept.parent.mkdir(parents=True, exist_ok=True)
        part = kept.with_name(f"{kept.name}.{secrets.token_hex(4)}.part")
        part.write_bytes(raw)
        os.replace(part, kept)
    return {"path": str(kept), "sha256": sha, "from": str(fp)}


def logged_tries(study: str, lab=None) -> int:
    """The tries logged for a study: its distinct versions, each counted once, or as many times as the settings its run says
    it tried (`tries` in the results file). Without code, a label is a version (the same label twice is one). With
    code, the run cache key is: the same code, parameters and data under two labels is one version, and changed code
    under an old label is a new one (it counts more, never fewer). qwk's own checks of a version count nothing (robustness
    variants logged before 22 Dec 2026 keep their count). Each erased line of the log
    is one more in every study: what it was is gone, and erasing never lowers N. A tested
    exit (`tested_exit`) is one more per distinct set of exits, even under a label or code key already counted. The first look at the
    hidden years with a rule already counted, unchanged, is none (`same_rule_as`, runner.run)."""
    return sum(tries_of(e for e in read(lab) if e.get("study") == study).values()) + graph.erased_count(_root(lab))


def logged_versions(study: str, lab=None) -> int:
    """The same, with every version counted once."""
    return len(tries_of(e for e in read(lab) if e.get("study") == study)) + graph.erased_count(_root(lab))


def tries_of(events) -> dict:
    """{(study, version): how many tries it counts} for `qwk record`'s events. The card, the count band, the ideas list and
    the debrief all count with this."""
    out = {}
    for e in events:
        if e.get("by") == BY and e.get("kind") in COUNTED_KINDS and e.get("counted") is not False:
            k = (e.get("study"), version_key(e))
            out[k] = max(out.get(k, 1), whole_tries(e.get("tries")) or 1)
    return out


def version_key(e: dict) -> tuple:
    """What makes one logged event one distinct version: its run cache key, else its label; and its tested exits.
    Every count goes through tries_of, so no two of them can drift."""
    return (("key", e["run_key"]) if e.get("run_key") else ("label", e.get("label"))) + (e.get("exit_test"),)


MAE_KIND = "mae"  # `qwk mae` was shown on a trade list; counts nothing by itself


def _exits_id(trades: str | Path) -> str:
    """What a trade list's exits are: the hash of each trade's exit time and exit price, in order, those of trades the reader leaves
    out included. A file the trade
    reader refuses is identified by its bytes (it counts more, never fewer)."""
    from . import card
    fp = Path(trades).resolve()
    try:
        tr = card.read_trades(fp, open_ok=True)
    except (Refused, OSError, ValueError, KeyError):
        return "file:" + file_sha256(fp)
    return sha256_hex(canonical([[int(t), None if x != x else float(x)] for t, x in zip(tr.every["exit_ts"], tr.every["exit_price"])]))


def mae_shown(study: str, trades: str | Path, lab=None) -> dict:
    """Log that `qwk mae` described this trade list's excursions in a study. It is not a try; it marks the
    exits every later tested exit is compared with."""
    fp = Path(trades).resolve()
    try:
        return graph.append(_root(lab), "run", {"v": 1, "by": BY, "kind": MAE_KIND, "study": study, "at": iso(utcnow()),
                                               "trades_sha256": file_sha256(fp), "exits": _exits_id(fp)})
    except graph.LogError as e:
        raise Refused(f"Couldn't log this in the lab's graph ({e.text}). Nothing was shown.")


def tested_exit(study: str, trades: str | Path | None, lab=None) -> str | None:
    """A tested exit: a version logged with a trade list in a study after `qwk mae` was shown
    there, whose exits differ from those of every trade list `qwk mae` described in that study. Returns the exits'
    id (each distinct one is one more try), or None when the version is not a tested exit."""
    if trades is None:
        return None
    sha = file_sha256(Path(trades).resolve())
    logged = [e for e in read(lab) if e.get("study") == study and e.get("kind") == "version"
              and ((e.get("result") or {}).get("trades") or {}).get("sha256") == sha]
    if logged:  # a list this study already logged, before `qwk mae` or after, is no newly tested exit
        return logged[-1].get("exit_test")
    shown = {e.get("exits") for e in read(lab) if e.get("kind") == MAE_KIND and e.get("study") == study}
    if not shown:
        return None
    ex = _exits_id(trades)
    return None if ex in shown else ex


def find(run_id: str, lab=None, study: str | None = None) -> dict:
    """A recorded run by id, or 'latest': the newest version that has a trade list, of the lab or of the study given. A try
    logged without one (a tuning callback, a slice) is passed over; when none has one, it is the newest version."""
    evs = read(lab)
    if run_id == "latest":
        evs = [e for e in evs if e.get("kind") == "version" and (study is None or e.get("study") == study)]
        if evs:
            return next((e for e in reversed(evs) if "trades" in (e.get("result") or {})), evs[-1])
        if study is not None:
            raise Refused(f"No run in study {study} in this lab's records. Nothing was made.")
    for e in evs:
        if e.get("run_id") == run_id:
            return e
    raise Refused(f"No run {run_id} in this lab's records. Nothing was made.")


TRIES_BY = "qwk tries-declared"
TRIES_INVALID = f"tries_declared must be a whole number from 1 to {TRIES_MAX:,}. Nothing was changed."


def declare_tries(n, study: str = "default", lab=None) -> dict:
    """Log the tries the user made anywhere, typed by them: a `tries_declared` field on a `register` event.

    Append-only. A lower number is logged as typed but never lowers anything: the number used is the largest one ever
    typed for the study (declared_tries), and it never touches the logged count. It stays on this machine. The card uses
    the larger of the typed and the logged number, so a search stated here and as `tries` in its results file counts once."""
    if isinstance(n, str) or whole_tries(n) is None:
        raise Refused(TRIES_INVALID)
    try:
        return graph.append(_root(lab), "register", {"by": TRIES_BY, "study": study, "tries_declared": n,
                                                     "tier": "typed"})
    except graph.LogError as e:
        raise Refused(f"Couldn't log your tries in the lab's graph ({e.text}). Nothing was changed.")


def declared_tries(study: str = "default", lab=None) -> int | None:
    """The largest number of tries the user typed for a study, or None. Only ever goes up."""
    ns = [e["tries_declared"] for e in graph.read(_root(lab)) if e.get("type") == "register"
          and e.get("by") == TRIES_BY and e.get("study") == study and isinstance(e.get("tries_declared"), int)]
    return max(ns) if ns else None
