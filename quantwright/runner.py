# SPDX-License-Identifier: MIT
"""`qwk run -- <runner>`: run one backtest with the user's own runner, log the version, print the plain facts.

The runner is whatever command runs one backtest in this lab
(`python backtest.py`, `make bt`, `pwsh -File run.ps1`). qwk runs it unchanged, passes its output through, then:

- logs the version in the lab's log through `records.record`, keyed on the command, the bytes of every file the
  command names (plus `--code` files) and the run's own output: the results file's bytes, or the figures
  `runner_stdout` matched, plus the `--trades` file, each only if this run wrote it (its mtime, size or inode
  changed while the runner ran). A setting changed in a file the command does not name (an
  imported module, `python -m pkg.bt`, `make bt`) changes the output, so it is a new version; the same command with
  the same results again is not a new try. When qwk read no results (no contract, the file not written by this
  run, nothing matched, results on stderr, a silent run), the run gets a fresh key and is always a new version: the
  kit may count more, never fewer (MUST 1);
- opening the hidden years for the first time with a rule the study has already counted, its code and settings
  unchanged and only the dates different, is logged but is no other version (samerule.py says how that is told; when
  it can't be, it is a new version);
- prints one facts line, which the user sees as the agent does, for example
  `qwk run: version 3 of study 'rsi2' (logged on your machine) · 2 versions logged by qwk run since 14:02 UTC · net -1.2% vs holding +0.4% · 31 trades`.
  Facts only: no word on whether the result is good.

The results contract, set in `.quant/lab.toml` (top-level keys):
    runner = "python backtest.py"     the command that runs one backtest here; `qwk run` with nothing after `--`
                                      runs it, and the run-note hook notes a direct call of it
    runner_results = "results.json"   a JSON file the runner writes on each run: {"net": -0.012, "hold": 0.004,
                                      "trades": 31, "start": "2015-01-02", "end": "2022-12-30", "tries": 12}. tries: how
                                      many settings this run tried itself (a sweep inside it); the version
                                      counts that many (1 when left out). start, end: the
                                      first and last date the run tested; the card measures only those. net: the
                                      run's return after its costs; hold: holding the same
                                      market over the same dates; both fractions (or strings ending in %).
                                      With neither setting, `results.json` in this folder is read when the run wrote it
    runner_stdout = 'net=(?P<net>\\S+) hold=(?P<hold>\\S+) trades=(?P<trades>\\d+)'
                                      or a regex on the runner's stdout with those named groups
Relative paths (the runner's files, `runner_results`) are read from the folder `qwk run` is run in, where the
runner runs. Exit code 0 means the run finished and is logged. Any other exit code: nothing is logged, and qwk
exits with it. "N versions logged by qwk run since <time>" is read from the lab's log: the versions `qwk run` logged
since the count last started (the Stop hook `run-turn` starts it again when the agent's reply ends). The time says
what it covers, so a count with no hooks running (a plain terminal) or across a blocked Stop is still read right.
New or repeat comes from the log write itself (records.record_hit). With runs in parallel, the version number N
may include another run's version; a new version is never called a repeat. Local counts are self-reported; only the
server's count is one others can rely on.
"""
from __future__ import annotations

import datetime as dt
import itertools
import json
import math
import os
import re
import secrets
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path

from . import hiddenyears, records, samerule
from .lab.common import find_lab, read_json, read_lab, write_json
from .util import Refused, canonical, file_sha256, iso, parse_iso, sha256_hex, shown, test_dates, utcnow

TURN_FILE = Path(".quant") / "state" / "turn.json"
NO_COMMAND = ("qwk run needs the runner command after `--` (for example `qwk run -- python backtest.py`), or "
              "`runner = \"...\"` in .quant/lab.toml. Nothing was run.")
OUTSIDE = "Old compiled copies next to {script} weren't cleared: it's outside this project."
NO_DASHES = ("qwk run needs `--` before the runner's command: `qwk run -- {cmd}`. Nothing was run.")


def config(root: Path) -> dict:
    try:
        cfg = read_lab(root) if (root / ".quant" / "lab.toml").is_file() else {}
    except Exception:
        cfg = {}
    return {k: str(cfg.get(k) or "") for k in ("runner", "runner_results", "runner_stdout")}


def split_command(text: str, windows: bool | None = None) -> list[str]:
    """The runner command as words. On Windows shlex keeps a quoted word's quotes, so they are taken off here."""
    windows = os.name == "nt" if windows is None else windows
    words = shlex.split(text, posix=not windows)
    return [w[1:-1] if windows and len(w) >= 2 and w[0] == w[-1] and w[0] in "\"'" else w for w in words]


FIGURES = ("net", "hold", "trades")


def _files(argv: list[str], cwd: Path) -> list[Path]:
    """Every existing file the command names, as a word or as `--opt=<file>`: its bytes are part of the version."""
    out = []
    for w in argv:
        for cand in (w, w.split("=", 1)[1] if "=" in w else None):
            if cand and not cand.startswith("-"):
                p = (cwd / cand) if not Path(cand).is_absolute() else Path(cand)
                try:
                    if p.is_file() and p.resolve() not in out:
                        out.append(p.resolve())
                except OSError:  # `python -c <program>`: too long for a file name
                    pass
    return out


def script_outside(argv: list[str], cwd: Path, root: Path) -> str | None:
    """What to say when the script the command names lies outside the project (the lab's folder and this one, links resolved)."""
    for w in argv:
        if w in ("-m", "-c"):  # what follows is a module or a program, not a script
            return None
        for p in _files([w], cwd) if not w.startswith("-") and "=" not in w else ():
            if ".py" in (p.suffix, Path(w).suffix):
                return None if any(p.is_relative_to(top.resolve()) for top in (cwd, root)) else OUTSIDE.format(script=shown(p))
    return None


def drop_doubtful_copies(argv: list[str], cwd: Path, root: Path) -> None:
    """Before a run: delete the project's cached modules (__pycache__) that may be older than their source.

    Python takes a copy for current when the source's size and time, in whole seconds, are the ones it recorded. An edit of
    the same length in the same second leaves both as they were, and the run would use the old code. A copy written more than
    a second after its source's last change can't be such a one, so it stays. Installed packages are left alone, and in the
    home folder (or above it) only the folder itself is looked at, with that of each script the command names. A file outside the
    project, by a link or by its full path, brings nothing: its folder is neither searched nor changed. Python writes the copy again."""
    home = Path.home().resolve()
    project = {cwd.resolve(), root.resolve()}
    named = {p.parent for p in _files(argv, cwd) if p.suffix == ".py" and any(p.is_relative_to(top) for top in project)}
    for top in project | named:
        for folder, below, names in os.walk(top):
            cache = Path(folder) / "__pycache__" if "__pycache__" in below else None
            if "pyvenv.cfg" in names:
                cache, below[:] = None, []
            below[:] = [] if top in (home, *home.parents) else [
                d for d in below if not d.startswith(".") and d not in ("__pycache__", "site-packages", "node_modules")]
            if cache and cache.resolve() != cache:  # a link or a Windows junction: what it leads to isn't this folder's
                cache = None
            for copy in cache.glob("*.pyc") if cache else ():
                try:
                    if int(copy.stat().st_mtime) <= int((cache.parent / (copy.name.split(".")[0] + ".py")).stat().st_mtime) + 1:
                        copy.unlink()
                except OSError:  # no source beside it, or another run deleted it first
                    pass


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("−", "-")
    try:
        return float(s[:-1]) / 100 if s.endswith("%") else float(s)
    except ValueError:
        return None


def stat_of(p: Path | None) -> tuple | None:
    """(mtime_ns, size, inode) of a file, or None. A file is this run's only if this changed while the runner ran:
    a file left from an earlier run, one a second old, or one with a future mtime is not."""
    try:
        st = p.stat() if p else None
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino) if st else None


RESULTS = "results.json"  # read without a setting when a run writes it
NO_RESULTS = ('have the backtest write `results.json` in this folder on each run, such as {"net": 0.12, "hold": 0.08, "trades": 31, "start": '
              '"2015-01-02", "end": "2022-12-30"} (add "tries": 12 only when one run goes through 12 settings itself), or set `runner_results = "<its own file>"` in .quant/lab.toml')


def close_output() -> None:
    """Send what is still to come on stdout nowhere, its unwritten rest included."""
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def results_path(cfg: dict, where: Path) -> Path | None:
    if not cfg["runner_results"]:
        return None if cfg["runner_stdout"] else where / RESULTS
    p = Path(cfg["runner_results"])
    return p if p.is_absolute() else where / p


def read_results(cfg: dict, where: Path, stdout: str, before: tuple | None) -> tuple[dict, str | None, str | None]:
    """(figures, why not read, what was read). Figures: net, hold (fractions), trades, `tested` (the first and last
    date) and `tries`, each only where the runner gave it; `notes`: what it gave that couldn't be read. What was read: the results file's sha256, or the matched figures, for the version key; None if nothing.
    `before` is the results file's stat_of when the runner started."""
    p = results_path(cfg, where)
    if p and not cfg["runner_results"] and stat_of(p) in (None, before):
        return {}, NO_RESULTS, None
    if p:
        name = cfg["runner_results"] or RESULTS
        if not p.is_file():
            return {}, f"{name} not found", None
        if stat_of(p) == before:
            return {}, f"{name} was not written by this run", None
        doc = read_json(p, None)
        if not isinstance(doc, dict):
            return {}, f"{name} is not a JSON object", None
        raw, seen = doc, file_sha256(p)
    else:
        try:
            m = list(re.finditer(cfg["runner_stdout"], stdout))
        except re.error as e:
            return {}, f"runner_stdout is not a valid pattern ({e})", None
        if not m:
            return {}, "runner_stdout matched nothing in this run's output", None
        raw = m[-1].groupdict()
        seen = sha256_hex(canonical(raw))
    figs = {k: _num(raw.get(k)) for k in FIGURES}
    figs["tested"] = test_dates(raw.get("start"), raw.get("end"))
    figs["tries"] = records.whole_tries(raw.get("tries"))
    figs["notes"] = notes = []
    if figs["tested"] is None and (raw.get("start") or raw.get("end")):
        notes.append("start and end not read: give both as YYYY-MM-DD, the first one first")
    if figs["tries"] is None and raw.get("tries") is not None:
        notes.append(f"tries not read: {str(raw['tries'])[:20]!r} isn't a whole number from 1 to {records.TRIES_MAX:,}, so this run "
                     "counts as 1. If it tried more settings, log them with `qwk tries-declared`")
    return {k: v for k, v in figs.items() if v is not None}, None, seen


def settings_of(argv: list[str], cwd: Path) -> list[str]:
    """The command's words that are settings: not the program, not the files it names (a renamed file is no new try)."""
    out = []
    for w in argv[1:]:
        name, sep, value = w.partition("=")
        if _files([value if sep and w.startswith("-") else w], cwd):
            if sep and w.startswith("-"):
                out.append(name)
            continue
        out.append(w)
    return out


def has_trades(path: Path) -> bool:
    from .data import contract
    try:
        return contract.read_table(path).num_rows > 0
    except Refused:
        return False


def output_id(seen: str | None, traded: str | None) -> str:
    """What the run put out, for the version key: what read_results read and the sha256 of a trade list this run
    wrote. When qwk read neither, nothing shows the run was the same as an earlier one, so it gets a fresh key: a new
    version, never a repeat."""
    if seen is None and traded is None:
        return "unread-" + secrets.token_hex(16)
    return sha256_hex(canonical({"results": seen, "trades": traded}))


def compared(seen: str | None, traded: str | None) -> str:
    """What a repeat was the same in: only what was read this run."""
    return " and ".join(w for w, x in (("figures", seen), ("trade list", traded)) if x)


def corrected(ev: dict) -> str | None:
    """What a repeat changed beside the version: the account or the bars the checks use from now on."""
    up, said = ev.get("updates") or {}, []
    if "capital" in up:
        said.append(f"account {ev['capital']:,.10g}" + (f" (was {up['capital']:,.10g})" if up["capital"] is not None else ""))
    if "bars" in up:
        said.append(f"bars {Path(ev['result']['bars']['path']).name}" + (f" (were {Path(up['bars']).name})" if up["bars"] else ""))
    return f"the checks now use {' and '.join(said)}" if said else None


def _pct(x: float) -> str:
    return f"{x * 100:+.1f}%"


def turn_start(root: Path, now: dt.datetime | None = None) -> str | None:
    """When the count started (`run-turn` starts it again at the end of each reply), in a lab; None outside one.
    Written once, at the start of the first run; a failed write only means the next run starts it again."""
    if not (root / ".quant" / "lab.toml").is_file():
        return None
    path = root / TURN_FILE
    since = (read_json(path, {}) or {}).get("since") if path.is_file() else None
    if not isinstance(since, str):
        since = iso(now or utcnow())
        try:
            write_json(path, {"since": since})
        except OSError:
            pass
    return since


def turn_runs(root: Path, since: str | None) -> tuple[int, str] | None:
    """(versions `qwk run` logged since `since`, since; a repeat with a new account or bars is none), read from the append-only log itself, so parallel runs never
    lose a count."""
    if since is None:
        return None
    from .lab import graph
    t = parse_iso(since)
    try:
        n = sum(1 for e in graph.read(root) if e.get("source") == "qwk run" and not e.get("updates") and parse_iso(e["ts"]) >= t)
    except (KeyError, ValueError):
        return None
    return n, since


def _since(since: str, now: dt.datetime | None = None) -> str:
    t, now = parse_iso(since), now or utcnow()
    return t.strftime("%H:%M UTC") if t.date() == now.date() else t.strftime("%Y-%m-%d %H:%M UTC")


def end_turn(root: Path) -> None:
    (root / TURN_FILE).unlink(missing_ok=True)


CAP_BY = "qwk study cap"


def search_cap(study: str, lab) -> int | None:
    """The newest cap typed for a study with `qwk study cap`, or None."""
    from .lab import graph
    caps = [e["cap"] for e in graph.read(Path(lab)) if e.get("type") == "register" and e.get("by") == CAP_BY
            and e.get("study") == study and isinstance(e.get("cap"), int)]
    return caps[-1] if caps else None


def set_cap(study: str, cap: int, lab=None) -> str:
    """Log a search cap for a study. Appended, never rewritten: a later change shows in the log."""
    from .lab import graph
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        raise Refused("The cap is a whole number of 1 or more. Nothing was changed.")
    if not study or not str(study).strip():
        raise Refused("Name the study the cap is for. Nothing was changed.")
    root = Path(lab).resolve() if lab else (find_lab(Path.cwd()) or Path.cwd())
    old = search_cap(study, root)
    try:
        ev = graph.append(root, "register", {"by": CAP_BY, "study": study, "cap": cap})
    except graph.LogError as e:
        raise Refused(f"Couldn't log the cap ({e.text}). Nothing was changed.")
    n = records.logged_tries(study, root)
    moved = f" (it was {old}; the log keeps both)" if old is not None and old != cap else ""
    return (f"Search cap for study '{study}': {cap} version{'' if cap == 1 else 's'}{moved}. {n} logged so far. At the cap the agent asks you "
            f"before running more; it never stops you. (Register event {ev['seq']}.)")


def facts(*, logged: bool, new: bool, n: int, study: str, runs: tuple[int, str] | None, figs: dict, why: str | None,
          code: int, cap: int | None = None, same_as: str | None = None, now: dt.datetime | None = None,
          same_in: str = "figures", hidden: str | None = None, versions: int | None = None, same_what: str = "command",
          also: list | None = None, same_rule: str | None = None) -> str:
    parts = []
    if not logged:
        parts.append(f"the runner exited with code {code}, so {'no version' if hidden else 'nothing'} was logged")
    elif new and same_rule:
        parts.append(f"the same rule as logged run {same_rule}, on other dates: not another version or try "
                     f"({n} {'tries' if versions not in (None, n) else 'version' if n == 1 else 'versions'} logged in study '{study}')")
    elif new and versions not in (None, n):
        parts.append(f"version {versions} of study '{study}', {n} tries so far (logged on your machine)")
    elif new:
        parts.append(f"version {n} of study '{study}' (logged on your machine)")
    else:
        parts.append(f"same {same_what} and same {same_in} as logged run {same_as}: not a new try "
                     f"({n} {'tries' if versions not in (None, n) else 'version' if n == 1 else 'versions'} logged in study '{study}')")
    parts += [x for x in also or [] if x]
    if logged and cap is not None:
        parts.append(f"search cap {cap} (yours): {n} of {cap} used")
    if runs is not None:
        parts.append(f"{runs[0]} version{'s' if runs[0] != 1 else ''} logged by qwk run since {_since(runs[1], now)}")
    if logged:
        if "net" in figs:
            parts.append(f"net {_pct(figs['net'])}" + (f" vs holding {_pct(figs['hold'])}" if "hold" in figs else ""))
        elif "hold" in figs:
            parts.append(f"holding {_pct(figs['hold'])}")
        if "trades" in figs:
            t = int(figs["trades"])
            parts.append(f"{t} trade{'s' if t != 1 else ''}")
        if figs.get("tries", 1) > 1:
            parts.append(f"{figs['tries']} settings tried in this run")
        elif figs.get("tries") == 1 and n > 1:
            parts.append(f"its own `tries: 1` is the settings inside this one run, not the {n} so far")
        parts += figs.get("notes", [])
        if why:
            parts.append(f"results not read: {why}")
    if hidden:
        parts.append(hidden)
    return "qwk run: " + " · ".join(parts)


def run(argv: list[str], *, study: str = "default", label: str | None = None, lab: str | None = None,
        code: list[str] | None = None, trades: str | None = None, bars: str | None = None, capital: float | None = None,
        out=None, err=None, setting: dict | None = None, got: dict | None = None) -> int:
    """One run. For `run_each`: `setting` is this run's values by name, and `got` takes what is otherwise printed."""
    cwd = Path.cwd()
    root = Path(lab).resolve() if lab else (find_lab(cwd) or cwd)
    cfg = config(root)
    if not argv:
        if not cfg["runner"]:
            raise Refused(NO_COMMAND)
        argv = split_command(cfg["runner"])
    since = turn_start(root)
    trades_path = Path(trades) if trades else None
    before, trades_before = stat_of(results_path(cfg, cwd)), stat_of(trades_path)
    whole = "\0".join([*argv, study, *(str(x) for x in (label, trades, bars, *(code or [])) if x)])
    try:
        whole.encode("utf-8")
    except UnicodeEncodeError as e:  # the log is UTF-8: a run with this in it couldn't be logged
        raise Refused(f"A character of this command isn't valid UTF-8 (in {ascii(whole[max(0, e.start - 20):e.end].split(chr(0))[-1])}), so "
                      "the run couldn't be logged. Nothing was run or logged.")
    lacking = [c for c in code or [] if not Path(c).is_file()]
    if lacking:
        raise Refused(f"No code file at {lacking[0]}. Nothing was run or logged.")
    outside = script_outside(argv, cwd, root)
    if outside and got is None:
        print(outside, file=out, flush=True)
    drop_doubtful_copies(argv, cwd, root)
    started = time.time_ns() - 10_000_000  # a file system's clock runs a few milliseconds behind
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise Refused(f"Couldn't start `{argv[0]}` ({e.strerror or e}). Nothing was run or logged.")
    lines, shown = [], got is None
    for line in proc.stdout:
        lines.append(line)
        if shown:
            try:
                print(line, end="", file=out, flush=True)
            except BrokenPipeError:  # nobody reads on (`| head`): the script still runs to its end, and what qwk says goes to stderr
                close_output()
                out, shown = err or sys.stderr, False
    rc = proc.wait()
    stdout = "".join(lines)
    no_bars = f"there is no bars file at {bars}: --bars was left out" if bars and not Path(bars).is_file() else None
    bars = None if no_bars else bars
    figs, why, seen = read_results(cfg, cwd, stdout, before)
    trades_after = stat_of(trades_path)
    traded = file_sha256(trades_path) if trades_after is not None and trades_after != trades_before else None
    if rc != 0:  # no version, but what it put out before it stopped may have shown the hidden years
        hidden = hiddenyears.note_trades(study, trades_path if traded else None, end=(figs.get("tested") or (None, None))[1], bars=bars,
                                         lab=root, run=f"failed-{secrets.token_hex(6)}", what="what it wrote before that reaches")
        if got is not None:
            got.update(code=rc, last=next((x.strip() for x in reversed(lines) if x.strip()), ""), hidden=hidden, outside=outside)
            return rc
        print(facts(logged=False, new=False, n=0, study=study, runs=turn_runs(root, since), figs={}, why=None,
                    code=rc, hidden=hidden, also=[no_bars]), file=out)
        return rc
    if trades and traded is None:  # a trade list this run did not write is not this run's: neither key nor record
        why = (why + "; " if why else "") + f"{trades} was not written by this run"
        trades = None
    files = [str(p) for p in _files(argv, cwd)] + [str(Path(c).resolve()) for c in (code or [])]
    # With a trade list this run wrote, the version is its trades, its figures and its settings: a renamed file, an edited comment
    # or a time stamp in the results file is the same try. Without one (or with an empty one) it is the command, the bytes of the
    # files it names and all it put out.
    by_trades = traded is not None and has_trades(trades_path)
    key = ({"code": None, "settings": {"settings": settings_of(argv, cwd)},
            "output": output_id(sha256_hex(canonical({k: figs.get(k) for k in (*FIGURES, "tested", "tries")})), traded)} if by_trades else
           {"code": sorted(set(files)) or None, "settings": {"runner": list(argv)}, "output": output_id(seen, traded)})
    before_22_dec = records.run_key(sorted(set(files)) or None, {"runner": list(argv)}, None, None, output_id(seen, traded))
    logged = records.read(root)
    known = {e.get("run_id") for e in logged}
    rule = samerule.rule_id(argv, settings_of(argv, cwd), _files([*argv, *(code or [])], cwd), root, since=started,
                            own={p for p in (results_path(cfg, cwd), trades_path) if p}) if figs.get("tries", 1) == 1 else None
    # The first look at the hidden years with a rule this study has already counted tries nothing new
    kept = next((e["run_id"] for e in logged if rule and e.get("study") == study and e.get("rule") == rule and e.get("counted") is not False), None)
    if kept and (setting is not None or not hiddenyears.first_look(study, trades, end=(figs.get("tested") or (None, None))[1], bars=bars, lab=root)):
        kept = None
    run_id, hit = records.record_hit(label or records.tidy("qwk run " + " ".join(argv), root)[:120], study, params={"runner": list(argv), **({"each": setting} if setting else {})},
                            trades=trades, bars=bars, capital=capital, lab=root, source="qwk run", tested=figs.get("tested"),
                            tries=figs.get("tries", 1), figures={k: figs[k] for k in FIGURES if k in figs} or None, older=before_22_dec,
                            rule=rule, same_rule_as=kept, **key)
    ev = records.find(run_id, root)
    newest = records.find("latest", root).get("run_id") if hit else run_id
    hidden = hiddenyears.note_run(ev, root)
    if got is not None:
        got.update(code=0, run_id=run_id, new=not hit, figs=figs, why=why, hidden=hidden, no_bars=no_bars, outside=outside)
        return 0
    n = records.logged_tries(study, root)  # with runs in parallel, N may already include another run's version
    print(facts(logged=True, new=not hit, n=n, study=study, runs=turn_runs(root, since), figs=figs, why=why,
                code=rc, cap=search_cap(study, root), same_as=run_id, same_in=compared(seen, traded), hidden=hidden,
                same_rule=ev.get("same_rule_as"),
                versions=records.logged_versions(study, root), same_what="command settings" if by_trades else "command",
                also=[no_bars, corrected(ev) if run_id not in known else None,
                      None if newest == run_id else f"`latest` is a newer run: name {run_id} to check this one"]), file=out)
    return 0


# ---- many settings, one run each (`qwk run --each`) ----

EACH_MAX = 500


def read_each(texts: list[str]) -> dict[str, list[str]]:
    """`--each fast=10,20,30` as {"fast": ["10", "20", "30"]}."""
    out: dict[str, list[str]] = {}
    for t in texts:
        name, _, values = t.partition("=")
        name, vals = name.strip(), [v.strip() for v in values.split(",")]
        if not re.fullmatch(r"[A-Za-z_]\w*", name) or not all(vals):
            raise Refused(f"--each takes a name and its values, like `--each fast=10,20,30`, not {t[:60]!r}. Nothing was run.")
        if name in out or len(set(vals)) != len(vals):
            raise Refused(f"--each {name}: {'the name' if name in out else 'a value'} is there twice. Nothing was run.")
        out[name] = vals
    return out


def _named(setting: dict) -> str:
    """`fast=10 slow=50`: no comma, so that a list of such names can be read apart."""
    return " ".join(f"{k}={v}" for k, v in setting.items())


def _filled(text: str, setting: dict) -> str:
    """The text with each `{name}` of the setting put in; any other braces stay."""
    return re.sub(r"\{(\w+)\}", lambda m: setting.get(m[1], m[0]), text)


def _by_size(vals: list[str]) -> list[str]:
    """Numbers from small to large; anything else in the order it was given."""
    try:
        return sorted(vals, key=float) if all(math.isfinite(float(v)) for v in vals) else vals
    except ValueError:
        return vals


def _neighbours(each: dict[str, list[str]], best: dict, nets: dict) -> list[float]:
    """The nets one step from the best setting, along one name at a time."""
    out = []
    for name, vals in each.items():
        vals = _by_size(vals)
        i = vals.index(best[name])
        out += [nets[k] for j in (i - 1, i + 1) if 0 <= j < len(vals) and (k := _named({**best, name: vals[j]})) in nets]
    return out


def run_each(argv: list[str], each: dict[str, list[str]], *, study: str = "default", lab: str | None = None, out=None,
             code: list[str] | None = None, trades: str | None = None, bars: str | None = None, label: str | None = None, **kw) -> int:
    """`run` once for every combination of the values, put in where `{name}` stands (in the command, --trades, --code and --bars).
    Each is a version of its own in the log, exactly as if it had been run alone; the runs go one after another, because they may write
    the same files. The first that opens the hidden years ends it: the rest would choose a setting by them. Exit 1 when some stopped."""
    root = Path(lab).resolve() if lab else (find_lab(Path.cwd()) or Path.cwd())
    argv = argv or split_command(config(root)["runner"])
    if not argv:
        raise Refused(NO_COMMAND)
    lost = [n for n in each if not any(f"{{{n}}}" in w for w in argv)]
    if lost:
        raise Refused(f"The command has no {{{lost[0]}}}, so every value of {lost[0]} would run the same: "
                      f"`qwk run --each {lost[0]}={','.join(each[lost[0]])} -- python3 rule.py {{{lost[0]}}}`. Nothing was run.")
    if (total := math.prod(map(len, each.values()))) > EACH_MAX:
        raise Refused(f"That is {total:,} settings; {EACH_MAX} is the most in one go. Nothing was run.")
    settings = [dict(zip(each, v)) for v in itertools.product(*each.values())]
    lacking = [f for s in settings for c in code or [] if not Path(f := _filled(c, s)).is_file()]
    if lacking:
        raise Refused(f"No code file at {lacking[0]}. Nothing was run or logged.")
    since, cap, had = turn_start(root), search_cap(study, root), records.logged_tries(study, root)
    note = f". Your search cap is {cap}, with {had} used" if cap is not None and had + total > cap else ""
    print(f"qwk run: {total} settings, one after another; each new one counts as a try{note}", file=out, flush=True)
    wide, done, stopped, said, code_ = max(len(_named(s)) for s in settings), [], 0, {}, None
    for i, s in enumerate(settings, 1):
        name, got, looks = _named(s), {}, hiddenyears.logged(root)
        try:
            run([_filled(w, s) for w in argv], study=study, lab=lab, out=out, setting=s, got=got, label=f"{_filled(label, s)}: {name}" if label else name,
                code=[_filled(c, s) for c in code or []], trades=trades and _filled(trades, s), bars=bars and _filled(bars, s), **kw)
        except Refused as e:
            if i == 1:
                raise
            got.update(code=None, last=e.text)
        except KeyboardInterrupt:
            print(f"qwk run: broken off after {i - 1} of {total} settings · {records.logged_tries(study, root)} tries so far in study '{study}' "
                  "(logged on your machine). The same command again goes on; a setting that gives the same figures isn't counted twice.", file=out)
            return 130
        if got["code"] == 0:
            f = got["figs"]
            done.append((s, got))
            what = [f"net {_pct(f['net'])}" if "net" in f else "", f"{int(f['trades'])} trades" if "trades" in f else "",
                    f"{f['tries']} settings tried in this run" if f.get("tries", 1) > 1 else "", *f.get("notes", []),
                    f"results not read: {got['why']}" if got["why"] else "", got["run_id"], "" if got["new"] else "logged before"]
            print(f"  {name:<{wide}}  " + " · ".join(x for x in what if x), file=out, flush=True)
        else:
            stopped += 1
            how = "not run" if got["code"] is None else f"stopped with code {got['code']}, not logged"
            print(f"  {name:<{wide}}  {how}" + (f": {got['last'][:160]}" if got["last"] else ""), file=out, flush=True)
        for x in (got.get("outside"), got.get("no_bars"), got.get("hidden")):  # each once, at once; of the looks, the last one again at the end
            if x and (key := re.sub(r"look \d+", "look", x)) not in said:
                print(f"  {x}", file=out, flush=True)
                said[key] = [x, x]
            elif x:
                said[key][1] = x
        if i < total and hiddenyears.logged(root) > looks and re.search(r": look 1\b", got.get("hidden") or ""):
            print(f"qwk run: {name} opened the hidden years, so the other {total - i} settings weren't started: picking a setting by them "
                  "uses them up. End the runs before that date. To go on all the same, run this command again; every look is logged.", file=out)
            code_ = 1
            break
        if not done and stopped == 3 and i < total:
            print(f"qwk run: the first 3 settings stopped, so the other {total - i} weren't started", file=out)
            break
    for first, last in said.values():
        if last != first:
            print(last, file=out)
    if done:
        new, runs, nets = sum(g["new"] for _, g in done), turn_runs(root, since), {_named(s): g["figs"]["net"] for s, g in done if "net" in g["figs"]}
        parts = [f"{len(done)} settings run, {new} of them new" + (f", {stopped} stopped" if stopped else ""),
                 f"{records.logged_tries(study, root)} tries so far in study '{study}' (logged on your machine)"]
        parts += [f"{runs[0]} version{'s' if runs[0] != 1 else ''} logged by qwk run since {_since(runs[1])}"] if runs else []
        holds = {g["figs"]["hold"] for _, g in done if "hold" in g["figs"]}
        parts += [f"holding {_pct(min(holds))}" + (f" to {_pct(max(holds))}" if len(holds) > 1 else "")] if holds else []
        if len(nets) > 1:
            best, figs = max(((s, g["figs"]) for s, g in done if "net" in g["figs"]), key=lambda x: x[1]["net"])
            near = _neighbours(each, best, nets)
            parts += [f"best net {_pct(figs['net'])} at {_named(best)}" + (", still under holding" if figs["net"] < figs.get("hold", figs["net"]) else "")
                      + (f" (one step beside it: {', '.join(_pct(x) for x in near)})" if near else ""),
                      f"median net {_pct(statistics.median(nets.values()))}", f"{sum(x < 0 for x in nets.values())} of {len(nets)} lost money"]
        print("qwk run: " + " · ".join(parts), file=out)
        if len(nets) > 1:
            print("The best of many looks better than it is. `qwk card --json <its run>` sets its Sharpe against all the tries in the study, and "
                  f"`qwk snooping grid --study {shlex.quote(study)} --capital <amount>` says whether it beats its siblings by more than luck.", file=out)
    return code_ or (1 if stopped else 0)


# ---- the direct-call note (the run-note hook) ----

INTERPRETERS = {"python", "python3", "py", "pythonw", "uv", "poetry", "pipenv", "conda", "hatch", "pdm", "rye",
                "bash", "sh", "zsh", "pwsh", "powershell", "node", "deno", "bun", "rscript", "julia", "cmd", "&",
                "run", "exec", "time", "nice", "nohup", "env", "call", "start"}
SEGMENT = re.compile(r"&&|\|\||[;|\n]")
CONTINUED = re.compile(r"[\\`]\r?\n")  # a command that goes on in the next line, in a shell or in PowerShell
EACH = re.compile(r"""--each(?:\s+|=)((?:"[^"]*"|'[^']*'|[^\s"'])+)""")
WORD = re.compile(r'"[^"]*"|\'[^\']*\'|\S+')
LEAD = re.compile(r"^\s*(?:(?:do|then|else|if|while|until|!|\{|\()\s+)*\(?")  # a loop's or a condition's own words before the command
VIA_QWK = re.compile(r"(?:^|\s)(?:qwk|quantwright(?:\.cli)?)\s+run(?:\s|$)")


def _norm(word: str) -> str:
    w = word.strip("\"'").replace("\\", "/").lower()
    while w.startswith("./"):
        w = w[2:]
    return w[:-4] if w.endswith(".exe") else w


def _words(text: str) -> list[str]:
    return [_norm(w) for w in WORD.findall(text) if not re.fullmatch(r"\$?[A-Za-z_][A-Za-z0-9_:]*=.*", w)]


def runner_key(words: list[str]) -> tuple[str, ...]:
    """What identifies a runner: past interpreters and their options, the script or module it runs (`backtest.py`,
    `-m pkg.bt`); a program that is not an interpreter, with its first argument (`make bt`)."""
    if not words:
        return ()
    if words[0].rsplit("/", 1)[-1] not in INTERPRETERS:
        rest = [w for w in words[1:] if not w.startswith("-")]
        return (words[0].rsplit("/", 1)[-1], *rest[:1])
    i = 0
    while i < len(words):
        w, base = words[i], words[i].rsplit("/", 1)[-1]
        if w == "-m" and i + 1 < len(words):
            return ("-m", words[i + 1])
        if base in INTERPRETERS or w.startswith("-"):
            i += 1
            continue
        return (w,)
    return ()


def _same(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    if not a or len(a) != len(b):
        return False
    return all(x == y or x.endswith("/" + y) or y.endswith("/" + x) for x, y in zip(a, b))


def direct_call(command: str, runner: str) -> bool:
    """True when a shell command (Bash or PowerShell) runs the lab's runner directly, not through `qwk run`."""
    want = runner_key(_words(runner))
    if not want:
        return False
    for seg in SEGMENT.split(CONTINUED.sub(" ", command or "")):
        if VIA_QWK.search(seg.replace("\\", "/")):
            continue
        if _same(runner_key(_words(LEAD.sub("", seg))), want):
            return True
    return False


def runs_via_qwk(command: str) -> list[tuple[str, int | None]]:
    """For each `qwk run` in a shell command: the study it logs to (`--study`, else default) and how many settings it runs (`--each`);
    None when the shell only fills the values in as it runs."""
    out = []
    for seg in SEGMENT.split(CONTINUED.sub(" ", command or "")):
        if not VIA_QWK.search(seg.replace("\\", "/")):
            continue
        opts = seg.split(" -- ", 1)[0]
        m = re.search(r"--study(?:\s+|=)(\"[^\"]+\"|'[^']+'|\S+)", opts)
        each = EACH.findall(opts)
        settings = None if any(re.search(r"[$`(]", v) for v in each) else math.prod(v.count(",") + 1 for v in each)
        out.append((m.group(1).strip("\"'") if m else "default", settings))
    return out
