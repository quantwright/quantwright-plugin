# SPDX-License-Identifier: MIT
"""`qwk artifact footer` and `qwk artifact check`, and the Write/Edit hook.

The footer is written by qwk, never by the model. `footer` emits it plus a `<script id="qw-card">` block whose
text is the card file byte for byte. `check` compares as the figures check does ("the log wins"): it flags an edited
card block or footer, a value typed into a slot, any number in prose that isn't a card value, and the word
"verified". Never "verified" on a file: a footer hash proves nothing to anyone else, because HTML can be edited.

Residual risk, stated plainly: files written through Bash skip the hook, and "the model never types a
number" is enforced for prose only through this digit check.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path

from .util import Refused, lab_dir, plain_name

CFTC_441 = (  # 17 CFR 4.41(b)(1)(i), verbatim from the 22 Nov 2026 snapshot (app repo docs/legal-snapshots/2026-11-22-plan-v5-18/cfr-17-4.41.txt)
    'These results are based on simulated or hypothetical performance results that have certain inherent limitations. Unlike the results shown in an actual performance record, these results do not represent actual trading. Also, because these trades have not actually been executed, these results may have under-or over-compensated for the impact, if any, of certain market factors, such as lack of liquidity. Simulated or hypothetical trading programs in general are also subject to the fact that they are designed with the benefit of hindsight. No representation is being made that any account will or is likely to achieve profits or losses similar to these being shown.'
)
FORBIDDEN = re.compile(r"\b(verified|odds|chance)\b", re.I)
BLOCK_RX = re.compile(r'<script id="qw-card" type="application/json">(.*?)</script>', re.S)
FOOTER_RX = re.compile(r'<footer id="qw-footer"[^>]*>.*?</footer>', re.S)


# A mode-2 (our data) file carries the grade, verdict and aggregate metrics as text,
# and the same text in its link preview. Never a chart, curve, price, per-trade return or monthly table.
PREVIEW_METRICS = [("sharpe", "Sharpe", "d2"), ("max_dd", "Max drawdown", "p1"), ("trades", "Trades", "d0"),
                   ("strategy_return", "Strategy return", "p1"), ("buy_hold_return", "Buy and hold return", "p1"),
                   ("exposure", "Time in market", "p0"), ("dsr", "Deflated Sharpe", "d2"), ("pbo", "Backtest overfitting", "p0")]
PREVIEW_RX = re.compile(r'<meta\s+(?:name="description"|property="og:description")[^>]*>', re.I)


def _fmt(v, f: str) -> str:
    return f"{v * 100:.{f[1]}f}%" if f[0] == "p" else f"{v:.{f[1]}f}"


def preview_text(card: dict) -> str:
    """The preview sentence for a mode-2 card, from the card alone; "" when it holds no grade, verdict or metrics
    (the server withheld them, or `alpha.mode2_share_text` was off when the card was made)."""
    if card.get("mode") != 2 or card.get("dataset_from_tradingview_export"):
        return ""
    parts = []
    if card.get("grade"):
        parts.append(f"Grade: {card['grade']}")
    if card.get("verdict"):
        parts.append(f"Verdict: {card['verdict']}")
    m = card.get("metrics") or {}
    figs = [f"{lab}: {_fmt(m[k], f)}" for k, lab, f in PREVIEW_METRICS if isinstance(m.get(k), (int, float))
            and not isinstance(m.get(k), bool)]
    parts += figs
    tail = " (before costs)" if card.get("before_costs") else (" (qwk took no costs off)" if card.get("qwk_took_no_costs")
                                                               else "")
    return "; ".join(parts) + (tail if figs else "")


def preview_meta(card_text: str) -> str:
    """The `<meta>` tags for the page's head (empty unless the card is mode 2 and holds text)."""
    try:
        card = json.loads(card_text)
    except json.JSONDecodeError:
        raise Refused("That isn't a card from `qwk card --json`. Nothing was written.")
    t = html.escape(preview_text(card), quote=True)
    if not t:
        return ""
    return f'<meta name="description" content="{t}">\n<meta property="og:description" content="{t}">'



# ---------- the report's tries tree and verify line ----------

TRIES_SCHEMA = "qw-tries-1"
TRIES_RX = re.compile(r'<script id="qw-tries" type="application/json">(.*?)</script>', re.S)
VERIFY_RX = re.compile(r'<p id="qw-verify">Check this file: <code>(qwk artifact check [^<\s"\']+|qwk verify https://[^<\s"\']+)'
                       r'</code></p>')


def tries_tree(lab=None) -> dict:
    """The lab's log as the report's tries tree: per study, the versions logged (each label once, in order), the number
    logged on your machine (the card's count), the kills (`qwk lab retire`), the looks at hidden data and the freezes.
    Read from the log only; local counts are self-reported."""
    from . import records
    from .lab import graph
    root = lab_dir(lab).parent
    mine = records.read(lab)
    events = graph.read(root)
    studies: list[str] = []
    for e in mine + events:
        st = e.get("study")
        if isinstance(st, str) and st not in studies:
            studies.append(st)
    out = []
    for st in studies:
        labels: list[str] = []
        for e in mine:
            if e.get("study") == st and e.get("kind") in records.COUNTED_KINDS and e.get("label") not in labels:
                labels.append(str(e.get("label")))
        out.append({"study": st, "logged": records.logged_tries(st, lab), "versions": labels,
                    "kills": [str(e.get("reason", "")) for e in events if e.get("type") == "retire" and e.get("study") == st],
                    "spent_holdouts": sum(1 for e in events if e.get("study") == st and graph.is_look(e)),
                    "freezes": sum(1 for e in events if e.get("type") == "freeze" and e.get("study") == st)})
    return {"schema": TRIES_SCHEMA, "studies": out, "erased": graph.erased_count(root),
            "note": "Logged on your machine: self-reported. Each erased line still counts as one try in every study."}


def verify_line(card: dict, file_name: str) -> str:
    """The report's verify line: `qwk verify <record link>` for a server record, else `qwk artifact check <this file>`
    (a file is never verified; the check compares its figures with its card and, with the lab, with the log)."""
    url = card.get("record_url")
    cmd = f"qwk verify {url}" if isinstance(url, str) and url.startswith("https://") else f"qwk artifact check {file_name}"
    line = f'<p id="qw-verify">Check this file: <code>{html.escape(cmd, quote=True)}</code></p>'
    if not VERIFY_RX.fullmatch(line):
        raise Refused("The report's file name can't be written into its verify line (no spaces or quotes). Nothing was "
                      "written.")
    return line


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def footer_lines(card: dict) -> list[str]:
    t = card.get("tries") or {}
    lines = ["Hypothetical backtest or simulation, not real trading. Not investment advice or a recommendation.",
             f"Tries: {t.get('text', 'not logged')}."]
    lines.append(f"Hold-out: {card.get('holdout', 'no hold-out set')}.")
    lines.append(f"Costs and fills: {(card.get('assumptions') or {}).get('text', 'not stated')}.")
    d = card.get("data") or {}
    src = d.get("source", "not stated")
    lines.append(f"Data: {src.rstrip('.')}.")
    if card.get("mode") == 3:
        lines.append(f"Licence row: {d.get('licence_row', 'unknown')}; {d.get('attribution', '')}. "
                     "Guidance, not legal advice. You are responsible for your vendor licence.")
        if d.get("made_by"):
            lines.append(f"Data {d['made_by']}.")
    lines.append(f"Made {card.get('made_at', '')}.")
    lines.append("Commentary written by AI; QuantWright did not review this.")
    if card.get("futures"):
        lines.append(CFTC_441)
    if (card.get("series") or {}).get("mc_band"):
        lines.append("The Monte Carlo band is reshuffles of your past trades, not a forecast.")
    return lines


def footer(card_text: str) -> str:
    """The footer element and the card block. `card_text` is the card file's text, used byte for byte."""
    try:
        card = json.loads(card_text)
    except json.JSONDecodeError as e:
        raise Refused(f"That isn't a card from `qwk card --json` ({e}). Nothing was written.")
    if card.get("mode") == 1 or card.get("dataset_from_tradingview_export"):
        raise Refused("This card holds TradingView results. The kit is built to keep TradingView's results out of saved files "
                      "(our rule; TradingView's terms bar storing them systematically, §27.3), so qwk writes no footer "
                      "for a file. Nothing was written.")
    if "</script" in card_text.lower():
        raise Refused("The card text holds a closing script tag. Nothing was written.")
    body = " ".join(html.escape(x, quote=False) for x in footer_lines(card))
    foot = f'<footer id="qw-footer" data-qw-card-sha256="{_sha(card_text)}"><p>{body}</p></footer>'
    return foot + "\n" + f'<script id="qw-card" type="application/json">{card_text}</script>'


def _footer_only(card_text: str) -> str:
    return footer(card_text).split("\n<script", 1)[0]


def _numbers_in(obj, out: set[str]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        v = float(obj)
        out.add(repr(v))
        out.add(repr(obj))
        for x in (v, abs(v), v * 100, abs(v) * 100):
            for nd in range(0, 5):
                s = f"{x:.{nd}f}"
                out.add(s)
                out.add(s.rstrip("0").rstrip(".") if "." in s else s)
        return
    if isinstance(obj, str):
        for m in re.findall(r"\d+(?:\.\d+)?", obj):
            out.add(m)
        return
    items = obj.values() if isinstance(obj, dict) else obj
    for v in items:
        _numbers_in(v, out)


def _visible_text(doc: str) -> str:
    doc = VERIFY_RX.sub(" ", doc)  # the verify line names the file; it is checked for its form in check_text
    doc = re.sub(r"<script\b.*?</script>", " ", doc, flags=re.S | re.I)
    doc = re.sub(r"<style\b.*?</style>", " ", doc, flags=re.S | re.I)
    doc = FOOTER_RX.sub(" ", doc)
    doc = re.sub(r"<!--.*?-->", " ", doc, flags=re.S)
    doc = re.sub(r"<[^>]+>", " ", doc)
    return html.unescape(doc)


def _shown(v) -> str:
    """A figure of a card as a problem line prints it; anything longer or with other characters is said in words."""
    return plain_name(v, "(not a plain figure)", "+")


def check_text(doc: str, recompute=None) -> list[str]:
    """Problems in an artifact's text, or []. `recompute(card) -> card | None` re-makes the card from the record."""
    probs: list[str] = []
    blocks = BLOCK_RX.findall(doc)
    if not blocks:
        return ["No card block (<script id=\"qw-card\">) in the file: its figures can't be checked."]
    if len(set(blocks)) != 1:
        probs.append("The file holds two different card blocks: one was edited.")
    card_text = blocks[0]
    try:
        card = json.loads(card_text)
    except json.JSONDecodeError:
        return probs + ["The card block isn't valid JSON: it was edited."]
    feet = FOOTER_RX.findall(doc)
    if len(feet) != 1:
        probs.append(f"The file holds {len(feet)} qwk footers; it needs exactly one, from `qwk artifact footer`.")
    else:
        m = re.search(r'data-qw-card-sha256="([0-9a-f]{64})"', feet[0])
        if not m or m.group(1) != _sha(card_text):
            probs.append("The card block was edited after `qwk artifact footer` wrote it.")
        elif feet[0] != _footer_only(card_text):
            probs.append("The footer was edited; only `qwk artifact footer` writes it.")
    if card.get("mode") == 1 or card.get("dataset_from_tradingview_export"):
        probs.append("This file holds a TradingView card (mode 1). The kit is built to keep TradingView's results out of "
                     "saved files (our rule; TradingView's terms bar storing them systematically, §27.3).")
    noscript = re.sub(r"<script\b.*?</script>", " ", doc, flags=re.S | re.I)
    if card.get("mode") == 2 and re.search(r"<svg\b|<canvas\b|<img\b|<table\b", noscript, re.I):
        probs.append("A mode-2 (our data) card may hold statistics as text only, with no chart or table.")
    if card.get("mode") == 2:
        want = preview_meta(card_text)
        have = "\n".join(PREVIEW_RX.findall(doc))
        if have != want:
            probs.append("The link preview of a mode-2 file is written by `qwk mode2-preview` from the card: its "
                         "text doesn't match the card." if want else
                         "This mode-2 card holds no grade, verdict or metrics, so the file carries no preview text.")
    if doc.count('id="qw-verify"') != len(VERIFY_RX.findall(doc)):
        probs.append("The verify line was edited; `join.py` writes it as `qwk artifact check <file>` or `qwk verify <record link>`.")
    for m in re.finditer(r'<(\w+)[^>]*\bdata-qw="([^"]+)"[^>]*>([^<]*)</\1>', doc):
        if m.group(3).strip():
            probs.append(f"A value was typed into the slot {plain_name(m.group(2), 'with an unusual name')!r} ({m.group(3).strip()[:20]!r}); slots "
                         "are filled from the card block when the page opens.")
    text = _visible_text(doc)
    for m in FORBIDDEN.finditer(text):
        probs.append(f"The word {m.group(0)!r} appears in the file. A file is never verified; only `qwk verify` "
                     "on a record link checks anything.")
        break
    allowed: set[str] = set()
    _numbers_in({k: v for k, v in card.items() if k != "series"}, allowed)  # charts draw series; prose quotes figures
    stray = []
    for m in re.finditer(r"(?<![\w.])-?\d+(?:[.,]\d+)*(?:\.\d+)?%?", text):
        raw = m.group(0).rstrip("%").lstrip("-").replace(",", "")
        if raw not in allowed and raw.rstrip("0").rstrip(".") not in allowed:
            stray.append(m.group(0))
    if stray:
        probs.append(f"Number(s) in the prose that aren't card values: {', '.join(stray[:5])}. Take every figure from "
                     "the card block (a data-qw slot).")
    if recompute is not None and card.get("run_id"):
        fresh = recompute(card)
        if fresh is None:
            pass  # the record can't be found: the figures stay "unchecked"
        else:
            for k, v in (card.get("metrics") or {}).items():
                fv = (fresh.get("metrics") or {}).get(k)
                if v != fv:
                    probs.append(f"{plain_name(k)} {_shown(v)} doesn't match run {plain_name(card['run_id'], 'with an unusual name')} ({_shown(fv)}).")
            if (card.get("tries") or {}).get("n") != (fresh.get("tries") or {}).get("n"):
                probs.append(f"Tries {_shown((card.get('tries') or {}).get('n'))} don't match the lab's record for run {plain_name(card['run_id'], 'with an unusual name')} "
                             f"({fresh['tries'].get('n')} now): re-make the card with qwk card --json.")
    return probs


def read_artifact(path: Path) -> str:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix == ".ipynb":  # a notebook counts as a file
        nb = json.loads(text)
        parts = []
        for cell in nb.get("cells", []):
            parts.append("".join(cell.get("source", [])))
            for o in cell.get("outputs", []):
                data = o.get("data", {})
                parts.append("".join(data.get("text/html", [])) + "".join(o.get("text", [])))
        text = "\n".join(parts)
    return text
