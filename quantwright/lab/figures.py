# SPDX-License-Identifier: MIT
"""H13b, the figures check: a Stop hook that compares the figures a reply declares with the run record.

A reply declares a figure as `<label> <number> [<role>: <source>]`, for example `Sharpe 1.24 [observed: run_7]`.
Roles are observed, derived, proposed, cited and count. Only observed and derived figures are checked. They must
match the record after the reply's own rounding. The record is the lab's local log (`run` events) read by run id.

- A figure is compared with the run's own of that name. One of its long or short side is compared with that side's, and never
  stands for the whole run. It is a side's only where its own sentence or heading speaks of that side's trades.
- A mismatch blocks once, with the reason. A second stop in the same turn (`stop_hook_active`) is never blocked.
- A run or a figure the record doesn't hold is marked "unchecked", and the reply goes through.
- An observed or derived figure with no run id, or a cited one that carries one, is a note. Nothing is stopped for it.
- A figure whose source is TradingView is shown on the user's screen, not recorded, and is not checked.

It reads the reply text and the lab's own log. It never reads a tool's output, writes nothing and calls no network.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import graph

ROLES = ("observed", "derived", "proposed", "cited", "count")
CHECKED = ("observed", "derived")
FIGURE = re.compile(
    r"(?P<label>[A-Za-z][A-Za-z0-9 _.\-/]{0,40}?)\s+(?P<num>-?\d[\d,]*(?:\.\d+)?)(?P<pct>%?)\s*"
    r"\[(?P<role>observed|derived|proposed|cited|count)(?:\s*:\s*(?P<src>[^\]]*))?\]", re.I)
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]*$")
TV_SOURCE = re.compile(r"tradingview", re.I)
WHOLE = frozenset(("card", "figures", "summary", "metrics", "result"))  # what holds the run's own figures
SIDES = ("long", "short")
OWN = {"net": ("net", "net_return", "return", "total_return", "strategy_return"), "trades": ("trades", "number_of_trades"),
       "hold": ("buy_hold", "buy_and_hold", "buy_hold_return", "buy_and_hold_return")}  # `qwk run`'s figures (runner.FIGURES)
FILLER = frozenset("side sides trade trades of the for on".split())
# A side counts as named where the text speaks of its trades. "In short", "in the long run", "short-term" and "long-only" name none.
NAMED = r"(?P<{0}>long|short)(?:\s+(?:side|trade|position|leg|signal)s?(?![\w-])|\s+(?:entry|entries)\b|s\b)"
SIDE = re.compile(r"(?<![\w-])" + NAMED.format("a") + r"|^[^\w\n]{0,20}(?P<b>long|short)[^\w\n]{0,6}(?:[:|]|$)", re.I | re.M)
BOTH = re.compile(r"\b(?:long|short)s?(?:\s+\w+)?\s*(?:,|/|&|\+|\band\b|\bor\b|\bvs\b|\bversus\b)\s*(?:the\s+)?(?:long|short)s?\b(?:\s+(?:side|trade|position)s?\b)?", re.I)
WHOLE_RUN = re.compile(r"\b(?:whole|overall|total|all|altogether|together|combined|entire|both)\b", re.I)
AFTER = re.compile(r"\s*(?:(?:a|per)\s+trade\s*)?,?\s*(?:\(|(?:on|for|of|in|from|over|across)\s)\s*(?:the\s+|its\s+)?" + NAMED.format("a"), re.I)
IN_BRACKETS = re.compile(r"\s*\(\s*(long|short)s?\s*\)", re.I)
# A line or list item that is a side's name alone, in bold or not, with a remark in brackets: "- **Long side** (40 trades)".
SIDE_LINE = re.compile(r"\s*(?:[-*\u2022]\s+|\d+[.)]\s+)?\**(?:the\s+)?(long|short)(?:s|\s+(?:side|trade|position|leg|signal)s?|\s+entries)?\**\s*"
                       r"(?:\((?:(?!long|short)[^()])*\))?\s*:?\**\s*", re.I)
HEADING = re.compile(r"\s*#|\s*\*\*[^*]+\*\*:?\s*$")
ITEM = re.compile(r"\s*(?:[-*\u2022]\s|\d+[.)]\s|\|)")

OWN_RUN = "*own_run"  # marks a run `qwk run` logged: the record holds what the user's own script gave, and no more
NO_RUN_ID = "{label} {num} is tagged {role} but names no run id. Name the run it came from, or tag it cited or proposed."
CITED_WITH_RUN = "{label} {num} is tagged cited but carries a run id. A cited figure names its paper or page, never a run."
MISMATCH = "{label} {num} doesn't match run {run} ({rec})."
NOT_ITS_OWN = "{label} {num} isn't what run {run}'s own results say ({rec})."
CAN_BE_RIGHT = "It can still be right: the card counts by account size, and a part of the run or other costs give other figures. Say which it is."
WHICH_SIDE = ' If it is the {side} side\'s, write "{side} {label}".'
UNCHECKED = "Not checked against a record: {items}."


def key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")


def declared(text: str) -> list[dict]:
    out, text = [], text or ""
    for m in FIGURE.finditer(text):
        label = m.group("label").strip()
        label = re.sub(r"^(?:and|the|a|is|was|of|at|to|with|,)\s+", "", label, flags=re.I)
        out.append({"label": label, "key": key(label), "num": m.group("num") + m.group("pct"),
                    "text": m.group("num").replace(",", ""), "pct": bool(m.group("pct")),
                    "role": m.group("role").lower(), "src": (m.group("src") or "").strip(),
                    "side": _side(text, m)})
    return out


def _side(text: str, m: re.Match) -> str | None:
    """The one side the text around a figure says it is of: the last one named before it in its sentence, or right after it, or by the
    heading above it. None where words like "the whole run" stand between, or where both sides are named."""
    start = max((x.end() for x in re.finditer(r"\n|[.;!?](?=\s)", text[:m.end("label")])), default=0)
    end = re.search(r"\n|[.;!?](?=\s|$)|,|\[", rest := text[m.end():])
    after = rest[:end.start()] if end else rest
    if WHOLE_RUN.search(after):
        return None
    if got := AFTER.match(after) or IN_BRACKETS.match(after):
        return got[1].lower()
    before = text[start:m.end("label")]
    if WHOLE_RUN.search(before) or BOTH.search(before) or SIDE.search(before) or (earlier := FIGURE.search(before)) and _of_label(earlier["label"]):
        return _last_side(before)
    return _heading(text[:text.rfind("\n", 0, m.start("label")) + 1].splitlines(), text[text.rfind("\n", 0, m.start("label")) + 1:])


def _last_side(before: str) -> str | None:
    named = [(x.end(), (x["a"] or x["b"]).lower()) for x in SIDE.finditer(before)]
    named += [(x.end("label"), s) for x in FIGURE.finditer(before) if (s := _of_label(x["label"]))]
    if not named:
        return None
    at, side = max(named)
    return None if WHOLE_RUN.search(before[at:]) or any(x.end() >= at for x in BOTH.finditer(before)) else side


def _of_label(label: str) -> str | None:
    named = {w.rstrip("s") for w in key(label).split("_") if w.rstrip("s") in SIDES}
    return named.pop() if len(named) == 1 else None


def _heading(above: list[str], line: str) -> str | None:
    """The side named by the line that heads this one: past the list or table it stands in, one that ends with a colon, else the
    section's own heading."""
    depth, near = len(line) - len(line.lstrip()), True
    for x in reversed(above):
        if not x.strip() or ITEM.match(x) and len(x) - len(x.lstrip()) >= depth:
            continue
        if near and ITEM.match(x) and WHOLE_RUN.search(x):
            return None
        if near and len(x) < 200 and (one := SIDE_LINE.fullmatch(x)):
            return one[1].lower()
        if HEADING.match(x) or near and x.rstrip(" *").endswith(":"):
            sides = {(s["a"] or s["b"]).lower() for s in SIDE.finditer(x.lstrip("#-* \t"))}
            return sides.pop() if len(sides) == 1 and not BOTH.search(x) and not WHOLE_RUN.search(x) else None
        near = False
    return None


def _leaves(obj: dict, out: dict, part: str = "") -> None:
    """The run's own figures by name, a part's with the part before it (`long_expectancy`, `window_n`), each with every value the
    record gives; [] for a part's figure that is withheld. The rows of a list have no name of their own and are left out."""
    for k, v in obj.items():
        name = key(str(k))
        if isinstance(v, dict):
            _leaves(v, out, part if name in WHOLE else f"{name}_" if name in SIDES else f"{part}{name}_")
        elif v is None and part:
            out.setdefault(part + name, [])
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out.setdefault(part + name, []).append(v)
            if part and part[:-1] not in SIDES:
                out.setdefault("*" + name, []).append(v)


def _own_run(figures: dict) -> dict:
    """A `qwk run`'s net, hold and trades by the names a reply gives them. It has no side of its own: a side's figure can't be told."""
    out: dict = {}
    for name, called in OWN.items():
        if isinstance(v := figures.get(name), (int, float)) and not isinstance(v, bool):
            for k in called:
                out[k] = [v]
                out[OWN_RUN] = [1]
                out.update({f"{s}_{k}": [] for s in SIDES})
    return out


def record(lab: Path | None) -> dict[str, dict]:
    """Run id -> {name: [numbers]}, from the lab's `run` events (whitelisted fields only, written by H6)."""
    runs: dict[str, dict] = {}
    if not lab:
        return runs
    for ev in graph.read(lab):
        if isinstance(ev.get("figures"), dict) and isinstance(ev.get("run_id"), str):  # `qwk run`, on the user's own files
            runs.setdefault(ev["run_id"], {}).update(_own_run(ev["figures"]))
            continue
        res = ev.get("result") if ev.get("type") == "run" else None
        if not isinstance(res, dict):
            continue
        rid = res.get("run_id") or res.get("id")
        if not isinstance(rid, str):
            continue
        _leaves(res, runs.setdefault(rid, {}))
    return runs


def _same(claim: dict, rec) -> bool:
    nd = len(claim["text"].split(".")[1]) if "." in claim["text"] else 0
    want = float(claim["text"])
    cands = [rec] + ([rec * 100] if claim["pct"] else [])
    return any(abs(c - want) <= 0.5 * 10 ** -nd + 1e-9 * max(1.0, abs(c)) for c in cands)  # a half may be rounded either way


def _compare(f: dict, rec: dict) -> str | None:
    """"" when the figure is the run's, what the record says when it isn't, None when the record can't tell. A figure the reply's own
    words tie to a side (`_side`) counts as right when it is that side's."""
    def right(name: str) -> bool:
        return any(_same(f, v) for v in rec.get(name) or ())
    own, words = rec.get(f["key"]), [w[:-1] if w in ("longs", "shorts") else w for w in f["key"].split("_")]
    if own is None and len(named := [s for s in SIDES if s in words]) == 1:
        side = "_".join([named[0], *([w for w in words if w not in FILLER and w not in named] or ["trades"])])
        return None if not rec.get(side) else "" if right(side) else f"{rec[side][-1]:g}"
    side = f"{f['side']}_{f['key']}"
    if right(f["key"]) or right("*" + f["key"]) or right(side):
        return ""
    if rec.get(side) == []:  # it is of a side whose figure is withheld
        return None
    if own:
        return f"{own[-1]:g}" + (f", {f['side']} {rec[side][-1]:g}" if side in rec else "")
    other = set(rec.get("*" + f["key"], ()))
    return f"{other.pop():g}" if len(other) == 1 else None


def run_id_of(src: str) -> str | None:
    s = src.strip()
    return s if RUN_ID.match(s) and not TV_SOURCE.search(s) else None


def check(text: str, runs: dict[str, dict]) -> tuple[list[str], list[str], list[str]]:
    """(blocking reasons, unchecked figures, notes) for a reply's declared figures."""
    reasons: list[str] = []
    notes: list[str] = []
    unchecked: list[str] = []
    for f in declared(text):
        shown = {"label": f["label"], "num": f["num"], "role": f["role"]}
        if f["role"] == "cited":
            if run_id_of(f["src"]) and f["src"].lower().startswith("run"):
                notes.append(CITED_WITH_RUN.format(**shown))
            continue
        if f["role"] not in CHECKED or TV_SOURCE.search(f["src"]):
            continue
        rid = run_id_of(f["src"])
        if not rid:
            notes.append(NO_RUN_ID.format(**shown))
            continue
        run = runs.get(rid) or {}
        rec = _compare(f, run)
        if rec is None:
            unchecked.append(f"{f['label']} {f['num']}")
        elif rec and OWN_RUN in run:  # never stopped: a year's return, or the card's, carries the same name
            if f["role"] == "observed":
                notes.append(NOT_ITS_OWN.format(run=rid, rec=rec, **shown))
            else:
                unchecked.append(f"{f['label']} {f['num']}")
        elif rec:
            its = [s for s in SIDES if not f["side"] and any(_same(f, v) for v in run.get(f"{s}_{f['key']}") or ())]
            reasons.append(MISMATCH.format(run=rid, rec=rec, **shown)
                           + (WHICH_SIDE.format(side=its[0], label=f["label"].lower()) if len(its) == 1 else ""))
    if any(" own results say (" in n for n in notes):
        notes.append(CAN_BE_RIGHT)
    return reasons, unchecked, notes


def reply_text(ev: dict) -> str:
    t = ev.get("last_assistant_message")
    if isinstance(t, str):
        return t
    p = ev.get("transcript_path")
    if not isinstance(p, str) or not Path(p).is_file():
        return ""
    last = ""
    for line in Path(p).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        msg = row.get("message") if isinstance(row, dict) else None
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            c = msg.get("content")
            parts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"] \
                if isinstance(c, list) else [c] if isinstance(c, str) else []
            if parts:
                last = "\n".join(parts)
    return last
