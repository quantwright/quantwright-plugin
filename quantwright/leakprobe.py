# SPDX-License-Identifier: MIT
"""`qwk leak-probe --bars <file> -- <runner with {bars} and {trades}>`: leak-test's truncation probe in code, run only
when called.

The signal at bar t must not change when the bars after t are removed. The probe runs the user's own runner once on
all the bars, then once on the bars up to each cut point, and compares the trades:
- cut points: the bars of the full run's own entries (spread evenly, `--cuts`, default 10), because a look-ahead
  shows where the rule acts;
- compared at a cut on bar T: entries before T and on T (time and side), and trades that closed before T (entry,
  exit, side). Anything after T is not compared;
- an entry priced at T's open is also run on the same cut with T's high, low and close set to its open: a rule that fills
  at the open can't have known the rest of that bar.
The runner contract: `{bars}` in the command is replaced by a bars file (the same format as --bars, cut), `{trades}`
by the path the runner writes its trade list to (CSV, DATA-CONTRACT.md trades columns). A trade still open when the
bars end is written with an empty exit, or with the last bar as its exit. A runner that leaves such trades out can't be
checked at the cut: an honest entry there looks the same as one that needed a later bar, so the answer is "not checked".

Exit 0: no difference at these cuts (never "no leak": only these cuts and these trades were compared). Exit 1:
trades differ. Exit 2: not checked. Each run is a check of the code, not a version of the idea: nothing is logged. What
came out is kept beside the full run's trades (`FOUND`, in a lab), so the card of these trades says it.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from .data import contract
from .lab.common import find_lab, read_json, write_json
from .runner import drop_doubtful_copies, script_outside
from .util import Refused, canonical, sha256_hex

DEFAULT_CUTS = 10
FOUND = Path(".quant") / "state" / "leak-probe.json"  # {trades id: {"cuts": n, "differ": n}}
HAIR = 1e-6
NEEDS = ("qwk leak-probe needs {bars} and {trades} in the runner command after `--`: where your runner reads its "
         "bars and writes its trade list. Nothing was run.")
EARLIER = ("No difference this time, but an earlier probe of these same trades found one at {differ} of {cuts} cuts. That stands, and the card keeps saying "
           "it: another cut that shows nothing doesn't take it back. Repair the rule; its new trades are judged by themselves.")


def _sub(argv: list[str], bars: Path, trades: Path) -> list[str]:
    return [w.replace("{bars}", str(bars)).replace("{trades}", str(trades)) for w in argv]


def _run(argv: list[str], bars: Path, trades: Path) -> str | None:
    """None when the runner finished and wrote its trade list, else why not."""
    drop_doubtful_copies(argv, Path.cwd(), find_lab(Path.cwd()) or Path.cwd())
    try:
        r = subprocess.run(_sub(argv, bars, trades), capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return f"couldn't start `{argv[0]}` ({e.strerror or e})"
    if r.returncode != 0:
        return f"the runner exited with code {r.returncode}"
    if not trades.is_file():
        return "the runner wrote no trade list"
    return None


def _trades(path: Path, left: list[str]) -> dict:
    """The trades of one run; `left` takes what the reader left out of them, which is then not compared."""
    from .card import read_trades
    tr = read_trades(path, open_ok=True)
    if tr.left_out:
        left.append(" ".join(n for n in tr.notes if " left out: " in n))
    return tr


def trades_id(tr: dict) -> str:
    """The same trades, whatever file they are in: each one's times, side and prices."""
    def price(x):
        return None if x != x else f"{x:.8g}"
    return sha256_hex(canonical(sorted([int(a), int(b), int(s), str(price(p)), str(price(q))] for a, b, s, p, q in
                                       zip(tr["entry_ts"], tr["exit_ts"], tr["side"], tr["entry_price"], tr["exit_price"]))))


def said_of(tr: dict, lab=None) -> dict | None:
    """What the probe found on exactly these trades: {"cuts", "differ"}, or None when it never compared them."""
    kept = read_json(Path(lab or Path.cwd()) / FOUND, {})
    got = kept.get(trades_id(tr)) if isinstance(kept, dict) else None
    return got if isinstance(got, dict) and all(isinstance(got.get(k), int) for k in ("cuts", "differ")) else None


def _keep(tr: dict, cuts: int, differ: int, lab: Path) -> None:
    """What was found on these trades stays: a later probe that cut elsewhere and found nothing doesn't take it back."""
    kept = read_json(lab / FOUND, {})
    kept = kept if isinstance(kept, dict) else {}
    old = said_of(tr, lab)
    if (lab / ".quant").is_dir() and (differ or not old or not old["differ"]):
        try:
            write_json(lab / FOUND, {**kept, trades_id(tr): {"cuts": cuts, "differ": differ}})
        except OSError:  # the answer is on the screen either way
            pass


def _write_cut(table, n: int, suffix: str, out: Path) -> None:
    cut = table.slice(0, n)
    if suffix == ".parquet":
        pq.write_table(cut, out)
    else:
        pacsv.write_csv(cut, out)


def _only_the_open(table, i: int):
    """All the bars, bar i as it stood at its open. The columns keep the file's own names. Its high and low lie a hair apart, as a runner may
    skip a bar without a range."""
    at = {c.strip().lower(): k for k, c in enumerate(table.column_names)}
    was = {k: float(table.column(at[k])[i].as_py()) for k in ("open", "close")}
    for k in ("high", "low", "close", "adj_close", "adj close"):
        if k not in at or (v := table.column(at[k]).to_pylist())[i] is None:
            continue
        v[i] = float(v[i]) * was["open"] / was["close"] if k.startswith("adj") and was["close"] else was["open"]
        v[i] += abs(v[i]) * {"high": HAIR, "low": -HAIR}.get(k, 0)
        f = table.schema.field(at[k])
        kind = f.type if pa.types.is_floating(f.type) else pa.float64()
        table = table.set_column(at[k], pa.field(f.name, kind), pa.array([None if x is None else float(x) for x in v], type=kind))
    return table


def _places(price: float) -> int:
    """The decimals a price is written with, at least 2: a runner may round its fills."""
    return max(2, len(np.format_float_positional(price).split(".")[1]))


def _at_the_open(tr: dict, t: int, bars: dict, i: int) -> set:
    """The entries on bar i that were filled at its open, and not at what could also be its close."""
    o, c = float(bars["open"][i]), float(bars["close"][i])
    return {(int(a), int(s)) for a, s, p in zip(tr["entry_ts"], tr["side"], tr["entry_price"])
            if a == t and round(o, _places(p)) == p != round(c, _places(p))}


def _when(ns: int) -> str:
    t = str(np.datetime64(int(ns), "ns"))[:16].replace("T", " ")
    return t[:10] if t.endswith("00:00") else t


def _sets(tr: dict, t: int):
    e, x, s = tr["entry_ts"], tr["exit_ts"], tr["side"]
    before = {(int(a), int(c)) for a, c in zip(e, s) if a < t}
    on_cut = {(int(a), int(c)) for a, c in zip(e, s) if a == t}
    closed = {(int(a), int(b), int(c)) for a, b, c in zip(e, x, s) if b < t}
    return before, on_cut, closed


def _open_at(tr: dict, t: int) -> set:
    return {(int(a), int(c)) for a, b, c in zip(tr["entry_ts"], tr["exit_ts"], tr["side"]) if a <= t < b}


def _side(v: int) -> str:
    return "long" if v > 0 else "short"


def probe(bars_path: str, argv: list[str], cuts: int = DEFAULT_CUTS) -> tuple[int, str]:
    if not any("{bars}" in w for w in argv) or not any("{trades}" in w for w in argv):
        raise Refused(NEEDS)
    if cuts < 1:
        raise Refused("--cuts must be 1 or more. Nothing was run.")
    src = Path(bars_path)
    from .card import _bar_ts, read_bars
    table = contract.read_table(src)
    bars = read_bars(src)
    bar_ts = _bar_ts(bars)
    with tempfile.TemporaryDirectory(prefix="qwk-leak-probe-") as tmp:
        tmp = Path(tmp)
        full_bars = tmp / f"full{src.suffix}"  # the same rewrite as each cut, so a format change alone never differs
        _write_cut(table, table.num_rows, src.suffix, full_bars)
        why = _run(argv, full_bars, tmp / "full.csv")
        if why:
            return 2, f"Not checked: on all the bars, {why}. Nothing was compared."
        left_full, left_cut = [], []
        full = _trades(tmp / "full.csv", left_full)
        idx = np.unique(np.searchsorted(bar_ts, full["entry_ts"], side="right") - 1)
        idx = idx[(idx >= 0) & (idx < len(bar_ts) - 1)]  # a cut on the last bar removes nothing
        if len(idx) == 0:
            return 2, " ".join(["Not checked: the full run made no entry before the last bar, so there is nowhere to cut.", *left_full])
        pick = idx[np.unique(np.linspace(0, len(idx) - 1, min(cuts, len(idx))).round().astype(int))]
        outside = script_outside(argv, Path.cwd(), find_lab(Path.cwd()) or Path.cwd())
        found, lines, checked, writes_open = [], [outside] if outside else [], 0, False
        order = np.argsort(full["entry_ts"], kind="stable")
        one_at_a_time = bool((full["entry_ts"][order][1:] >= full["exit_ts"][order][:-1]).all())
        for i, c in enumerate(pick):
            cut_bars, cut_trades = tmp / f"cut-{i}{src.suffix}", tmp / f"cut-{i}.csv"
            _write_cut(table, int(c) + 1, src.suffix, cut_bars)
            why = _run(argv, cut_bars, cut_trades)
            t = int(bar_ts[c])
            if why:
                lines.append(f"Cut at {_when(t)}: not checked ({why}).")
                continue
            checked += 1
            a, b = _sets(full, t), _sets(_trades(cut_trades, left_cut), t)
            gone = sorted((a[0] - b[0]) | (a[1] - b[1]))
            new = sorted((b[0] - a[0]) | (b[1] - a[1]))
            closed = sorted(a[2] ^ b[2])
            still = _open_at(full, t)
            writes_open |= bool(still & (b[0] | b[1]))
            at_open, early, ended = _at_the_open(full, t, bars, int(c)), [], False
            if at_open:  # with the later bars, so that an honest trade can close on one of them
                flat_bars, flat_trades = tmp / f"open-{i}{src.suffix}", tmp / f"open-{i}.csv"
                _write_cut(_only_the_open(table, int(c)), table.num_rows, src.suffix, flat_bars)
                if _run(argv, flat_bars, flat_trades) is None:
                    flat = _trades(flat_trades, left_cut)
                    early = sorted(at_open - _sets(flat, t)[1])
                    # a rule that holds one position at a time entered again later: the one looked for isn't just still open at the end
                    ended = one_at_a_time and bool((flat["entry_ts"] > t).any())
            found.append((t, gone, new, closed, still, early, ended))
        if not writes_open and any(set(gone) & still or (early and not ended) for _, gone, _, _, still, early, ended in found):
            # does this runner write a trade that is still open? Cut one bar before the exit of the trade held longest
            into, out_of = (np.searchsorted(bar_ts, full[k], side="right") - 1 for k in ("entry_ts", "exit_ts"))
            k = int(np.argmax(out_of - into))
            if out_of[k] - into[k] >= 2:
                _write_cut(table, int(out_of[k]), src.suffix, tmp / f"held{src.suffix}")
                if _run(argv, tmp / f"held{src.suffix}", tmp / "held.csv") is None:
                    held = _trades(tmp / "held.csv", left_cut)
                    writes_open = (full["entry_ts"][k], full["side"][k]) in set(zip(held["entry_ts"], held["side"]))
        differ, left_out = [], 0
        for t, gone, new, closed, still, early, ended in found:
            if not writes_open:  # the runner drops open trades: their absence at the cut says nothing
                early, unsure = (early, []) if ended else ([], early)
                left_out += bool(unsure or any(g in still for g in gone))
                gone = [g for g in gone if g not in still]
            early = [x for x in early if x not in gone]
            # one trade is one difference, also when its entry and its exit both changed
            named = {*gone, *new}
            closed = list({(e, s): (e, x, s) for e, x, s in closed if (e, s) not in named}.values())
            if gone or new or closed or early:
                said = ([f"{_side(s)} entry {_when(e)} only with the later bars" for e, s in gone[:3]]
                        + [f"{_side(s)} entry {_when(e)} only without them" for e, s in new[:3]]
                        + [f"{_side(s)} trade {_when(e)} to {_when(x)} closed differently" for e, x, s in closed[:3]]
                        + [f"{_side(s)} entry at the open of {_when(e)} only with that bar's own high, low and close" for e, s in early[:3]])
                differ.append(f"Cut at {_when(t)}: {len(gone) + len(new) + len(closed) + len(early)} trade(s) up to the cut differ "
                              f"from the run on all the bars: {'; '.join(said)}.")
    head = (f"Truncation probe on {src.name}: your runner ran on all the bars, then on the bars up to {len(pick)} cut "
            f"point(s) (bars where the full run entered). Nothing was logged: a leak check is not a version.")
    lines = [f"Not compared, from the run on all the bars: {x}" for x in left_full] + lines
    if left_cut:
        lines.insert(len(left_full), f"Not compared, from the runs on fewer bars: {len(left_cut)} of them had trades left out, the first: {left_cut[0]}")
    if not checked:
        return 2, "\n".join([head, *lines, "Not checked: no cut run finished."])
    lines += differ
    lab = find_lab(Path.cwd()) or Path.cwd()
    old = said_of(full, lab)
    if differ or not left_out:
        _keep(full, checked, len(differ), lab)
    if differ:
        tail = ("A trade that changes when later bars are removed used something it could not have known then. Show "
                "the user the code line behind it; a fixed version is a new version and counts as a try.")
        return 1, "\n".join([head, *lines, tail])
    if old and old["differ"]:
        return 1, "\n".join([head, *lines, EARLIER.format(**old)])
    if left_out:
        tail = (f"Not checked: your runner leaves out a trade that is still open when the bars end, so at {left_out} of {checked} "
                "cut(s) the entry on the cut itself could not be compared. The trades closed before each cut are the same. Write "
                "an open trade with an empty exit (or the last bar as its exit) and run the probe again.")
        return 2, "\n".join([head, *lines, tail])
    tail = (f"No difference at these {checked} cut(s). Only trades up to each cut, at these cuts, were compared; this "
            "does not show the code has no look-ahead elsewhere.")
    return 0, "\n".join([head, *lines, tail])
