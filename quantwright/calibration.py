# SPDX-License-Identifier: MIT
"""`qwk calibration`: Sim calibration of your whole pipeline, the kit half; it needs the server's half to run. K = 20 sealed Sim markets with committed hashes: you run your own pipeline on each and
state p(edge), the probability that the market has a planted effect; the server scores false alarms, power and Brier.
Everything here is synthetic, not market data. This is not the "Sim method check".

**`qwk calibration fetch --out <dir>`** gets the set and its 20 markets and checks them before you run anything:
  - the set carries exactly K = 20 markets and no answer: a set with an `answer`, `planted`, `edge` or `salt` field
    anywhere is refused, because no market's answer may be readable before its prediction;
  - each market's bars hash to its committed `data_sha256` (a market that differs is named, and nothing is kept);
  - the 20 commitments hash to the set's `root`.
It writes `<dir>/<market_id>/bars.csv` for your pipeline, and `<dir>/set.json` last (only a fully checked set has one).

**`qwk calibration send <dir> --predictions p.json`** sends only your stated probabilities: all 20 or none (a partial
send would show answers you never predicted). The body is {"set_id", "predictions": [{"market_id", "p"}]} and
nothing else: no bars, no code, no results. The answer that comes back is checked: each revealed answer must open
its commitment from before your run ("differs at <market>"), and Brier, false alarms and power are recomputed here
from the revealed answers ("differs at <score>"). A prediction of p >= the server's stated threshold counts as
calling an effect (the threshold rule is proposed here; the server half fixes it).

The server half is not built (β). Its routes and shapes, as this kit expects them:
  GET  /api/calibration/sets/<id>        -> {"schema": "qw-cal-set-1", "set_id", "committed_at", "k": 20, "root",
                                              "markets": [{"market_id", "bars_path", "data_sha256", "commitment"}]}
  GET  <bars_path>                       -> the market's bars, CSV bytes (a long multi-symbol daily panel: session_date,symbol,close and one more column)
  POST /api/calibration/sets/<id>/predictions  {"set_id", "predictions": [{"market_id", "p"}]}
                                         -> {"schema": "qw-cal-score-1", "set_id", "threshold",
                                             "scores": {"false_alarms": {"count", "of"}, "power": {"count", "of"},
                                                        "brier"},
                                             "reveal": [{"market_id", "answer": 0 | 1, "salt"}]}
  commitment = SHA-256("qw-cal-1" || 0x00 || salt (32 bytes) || answer (1 byte) || data_sha256 (32 bytes))
  root       = SHA-256("qw-cal-set-1" || 0x00 || commitment_1 || ... || commitment_20), in the set's order.
The key is read by its environment variable's name only and never printed.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from .commitment import NO_TOKEN, TOKEN_ENV
from .server import server_base
from .util import OK, PROBLEMS, Refused

K = 20
SET_SCHEMA = "qw-cal-set-1"
SCORE_SCHEMA = "qw-cal-score-1"
LABEL = "synthetic, not market data"
ANSWER_KEYS = ("answer", "planted", "edge", "salt")
MARKET_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MATCHES = "matches"


def _fetch_failed(reason: str) -> Refused:
    return Refused(f"Couldn't fetch the calibration set ({reason}). Nothing was kept.")


def _send_failed(reason: str) -> Refused:
    return Refused(f"Couldn't send the predictions ({reason}). Nothing was scored.")


def _send_unanswered(reason: str) -> Refused:
    return Refused(f"Our server's answer didn't arrive ({reason}). It may have your predictions already. Send the same file again: the same "
                   "numbers get the same answer, changed ones are refused.")


# ---- the hashes ----
def commitment(salt: bytes, answer: int, data_sha256: str) -> str:
    if len(salt) != 32 or answer not in (0, 1):
        raise ValueError("salt must be 32 bytes and answer 0 or 1")
    return hashlib.sha256(b"qw-cal-1\x00" + salt + bytes([answer]) + bytes.fromhex(data_sha256)).hexdigest()


def root(commitments: list[str]) -> str:
    return hashlib.sha256(b"qw-cal-set-1\x00" + b"".join(bytes.fromhex(c) for c in commitments)).hexdigest()


# ---- the scores (the reference the server's must equal) ----
def score(predictions: dict[str, float], answers: dict[str, int], threshold: float) -> dict:
    """Brier = mean of (p - answer)^2 over the markets; false alarms = no-effect markets called (p >= threshold) out of
    the no-effect markets; power = effect markets called out of the effect markets."""
    ids = sorted(answers)
    called = {m: predictions[m] >= threshold for m in ids}
    none = [m for m in ids if answers[m] == 0]
    some = [m for m in ids if answers[m] == 1]
    s = 0.0
    for m in ids:
        s += (predictions[m] - answers[m]) ** 2
    return {"false_alarms": {"count": sum(called[m] for m in none), "of": len(none)},
            "power": {"count": sum(called[m] for m in some), "of": len(some)},
            "brier": s / len(ids)}


# ---- HTTP ----
def _token(env) -> str:
    t = (os.environ if env is None else env).get(TOKEN_ENV)
    if not t:
        raise Refused(NO_TOKEN)
    return t


def _request(url: str, opener, env, body: dict | None = None, fail=_fetch_failed, lost=_fetch_failed) -> bytes:
    """One request; `lost` is what to say when it was sent and no whole answer came."""
    headers = {"Authorization": "Bearer " + _token(env), "User-Agent": "qwk"}  # the server refuses Python-urllib's own agent
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET", headers=headers)
    try:
        with (opener or urllib.request.urlopen)(req, timeout=30) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read().decode("utf-8")).get("error")
        except (ValueError, OSError, AttributeError, http.client.HTTPException):
            why = None
        raise (lost if e.code >= 500 else fail)(f"HTTP {e.code}" + (f": {why}" if isinstance(why, str) and why else ""))
    except urllib.error.URLError as e:
        raise fail(str(e.reason))
    except (OSError, http.client.HTTPException) as e:
        raise lost(str(e) or type(e).__name__)


def _json(raw: bytes, fail):
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise fail("the answer isn't JSON")


def _has_answer(v) -> bool:
    if isinstance(v, dict):
        return any(k in ANSWER_KEYS for k in v) or any(_has_answer(x) for x in v.values())
    if isinstance(v, list):
        return any(_has_answer(x) for x in v)
    return False


def _check_set(doc) -> list[dict]:
    """The set's markets, checked for shape, K, no answer and the root; raises Refused otherwise."""
    if not isinstance(doc, dict) or doc.get("schema") != SET_SCHEMA:
        raise _fetch_failed(f"it isn't in the {SET_SCHEMA} shape")
    if _has_answer(doc):
        raise Refused("This calibration set carries an answer before your predictions; QuantWright's sets never do. "
                      "Nothing was kept.")
    if not isinstance(doc.get("set_id"), str) or not MARKET_ID.match(doc["set_id"]):
        raise _fetch_failed("its set id isn't letters, digits, - and _")
    ms = doc.get("markets")
    if not isinstance(ms, list) or len(ms) != K or doc.get("k") != K:
        raise _fetch_failed(f"a set has exactly {K} markets; this one has "
                            f"{len(ms) if isinstance(ms, list) else 'none'}")
    seen = set()
    for m in ms:
        if not (isinstance(m, dict) and isinstance(m.get("market_id"), str) and MARKET_ID.match(m["market_id"])
                and isinstance(m.get("bars_path"), str) and m["bars_path"].startswith("/")
                and all(isinstance(m.get(k), str) and HEX64.match(m[k]) for k in ("data_sha256", "commitment"))):
            raise _fetch_failed("a market isn't in the qw-cal-set-1 shape")
        if m["market_id"] in seen:
            raise _fetch_failed(f"market {m['market_id']} appears twice")
        seen.add(m["market_id"])
    if not isinstance(doc.get("root"), str) or root([m["commitment"] for m in ms]) != doc["root"]:
        raise Refused("differs at root: the 20 commitments don't hash to the set's root. Nothing was kept.")
    return ms


def fetch(out: Path, set_id: str = "current", opener=None, env=None, base: str | None = None) -> str:
    """Fetch the set and its K markets, check every committed hash, and write them to `out` (set.json last)."""
    if not MARKET_ID.match(set_id):
        raise Refused("A set id is letters, digits, - and _ only. Nothing was fetched.")
    base = (base or server_base(env)).rstrip("/")  # QW_SERVER_URL, else production
    doc = _json(_request(f"{base}/api/calibration/sets/{set_id}", opener, env), _fetch_failed)
    ms = _check_set(doc)
    bars, bad = {}, []
    for m in ms:  # bars_path starts with "/": every request stays on our own host
        raw = _request(f"{base}{m['bars_path']}", opener, env)
        if hashlib.sha256(raw).hexdigest() != m["data_sha256"]:
            bad.append(m["market_id"])
        bars[m["market_id"]] = raw
    if bad:
        raise Refused(f"differs at {', '.join(bad)}: the bars don't match their committed hash. Nothing was kept.")
    out = Path(out)
    for mid, raw in bars.items():
        (out / mid).mkdir(parents=True, exist_ok=True)
        (out / mid / "bars.csv").write_bytes(raw)
    keep = {k: doc[k] for k in ("schema", "set_id", "committed_at", "k", "root", "markets") if k in doc}
    keep["label"] = LABEL
    (out / "set.json").write_text(json.dumps(keep, indent=1), encoding="utf-8")
    return (f"Calibration set {doc.get('set_id')}: {K} markets written to {out} ({LABEL}); every bars file matches "
            f"its committed hash. Run your pipeline on each and write p(edge) per market to a JSON file, then "
            f"qwk calibration send {out} --predictions <file>.")


def _load_set(d: Path) -> tuple[dict, list[dict]]:
    try:
        doc = json.loads((Path(d) / "set.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(f"No checked set in {d} (qwk calibration fetch --out {d} first). Nothing was sent.")
    try:
        return doc, _check_set(doc)
    except Refused as e:
        raise Refused(f"The set in {d} no longer checks ({e.text}). Nothing was sent.")


def _predictions(path: Path, ids: list[str]) -> dict[str, float]:
    try:
        p = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refused(f"Couldn't read {Path(path).name} ({e}). Nothing was sent.")
    if not isinstance(p, dict):
        raise Refused('Predictions are a JSON object {"<market_id>": p, ...}. Nothing was sent.')
    missing, extra = sorted(set(ids) - set(p)), sorted(set(p) - set(ids))
    if missing or extra:
        parts = ([f"missing {', '.join(missing)}"] if missing else []) + ([f"not in the set: {', '.join(extra)}"]
                                                                          if extra else [])
        raise Refused(f"All {K} markets or none ({'; '.join(parts)}). Nothing was sent.")
    for m in ids:
        v = p[m]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
            raise Refused(f"{m}: p(edge) must be a number from 0 to 1. Nothing was sent.")
    return {m: float(p[m]) for m in ids}


def body(set_id: str, preds: dict[str, float], ids: list[str]) -> dict:
    """Exactly what leaves the machine: the set id and one stated probability per market."""
    return {"set_id": set_id, "predictions": [{"market_id": m, "p": preds[m]} for m in ids]}


def check_answer(ms: list[dict], preds: dict[str, float], ans) -> tuple[int, str]:
    """(exit code, one line): the reveal against the commitments, then the scores against the reference."""
    try:
        if ans.get("schema") != SCORE_SCHEMA:
            raise ValueError
        thr, sc = float(ans["threshold"]), ans["scores"]
        rev = {r["market_id"]: r for r in ans["reveal"]}
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Refused(f"The server's answer isn't in the {SCORE_SCHEMA} shape. Your predictions were sent; nothing "
                      "was checked.")
    bad, answers = [], {}
    for m in ms:
        r = rev.get(m["market_id"])
        try:
            ok = commitment(bytes.fromhex(r["salt"]), r["answer"], m["data_sha256"]) == m["commitment"]
        except (TypeError, ValueError, KeyError):
            ok = False
        if not ok:
            bad.append(m["market_id"])
        else:
            answers[m["market_id"]] = r["answer"]
    if bad or len(rev) != K:
        return PROBLEMS, "differs at " + ", ".join(bad or ["reveal"])
    ref = score(preds, answers, thr)
    diffs = [k for k in ("false_alarms", "power") if not isinstance(sc.get(k), dict) or
             (sc[k].get("count"), sc[k].get("of")) != (ref[k]["count"], ref[k]["of"])]
    b = sc.get("brier")
    if isinstance(b, bool) or not isinstance(b, (int, float)) or abs(b - ref["brier"]) > 1e-12:
        diffs.append("brier")
    if diffs:
        return PROBLEMS, "differs at " + ", ".join(diffs)
    return OK, (f"{MATCHES}: every answer opens its commitment from before your run. False alarms "
                f"{ref['false_alarms']['count']} of {ref['false_alarms']['of']}, power {ref['power']['count']} of "
                f"{ref['power']['of']}, Brier {ref['brier']:.4f} ({LABEL}).")


def send(d: Path, predictions: Path, opener=None, env=None, base: str | None = None) -> tuple[int, str]:
    """Send all K stated probabilities (and nothing else), then check the server's answer."""
    doc, ms = _load_set(Path(d))
    ids = [m["market_id"] for m in ms]
    preds = _predictions(Path(predictions), ids)
    sent = body(doc["set_id"], preds, ids)
    raw = _request(f"{(base or server_base(env)).rstrip('/')}/api/calibration/sets/{doc['set_id']}/predictions", opener, env, sent,
                   fail=_send_failed, lost=_send_unanswered)
    (Path(d) / "sent.json").write_text(json.dumps(sent, indent=1), encoding="utf-8")
    ans = _json(raw, _send_unanswered)
    (Path(d) / "score.json").write_text(json.dumps(ans, indent=1), encoding="utf-8")
    return check_answer(ms, preds, ans)
