# SPDX-License-Identifier: MIT
"""`qwk learn commit|reveal` and the local commit the reveal hook checks.

The real guard is on our server: a reveal returns a case's answer key only for a token whose commit came
first. The kit keeps the learner's guess on this machine first, then sends it, so an unreachable server
loses nothing. The token is 256 random bits made here, never derived from an email, account or key, and the
calls carry no key (the learn endpoints are keyless). No answer key is in the kit.

The store is `~/.qwk/learn/commits.json` (QWK_HOME; where ~/.qwk can't be written, the project's `.qwk`),
not `${CLAUDE_PLUGIN_DATA}`. A guess is looked for in both.
"""
from __future__ import annotations

import http.client
import json
import os
import secrets
import urllib.error
import urllib.request
from pathlib import Path

from ..server import server_base
from ..util import qwk_homes
from .common import iso, locked, qwk_home, read_json, utcnow, write_json

from ..kitroot import KIT_ROOT  # noqa: E402
CASES = KIT_ROOT / "learn" / "lab" / "cases.json"
DECISIONS = KIT_ROOT / "learn" / "decide" / "decisions.json"

REVEAL_FIRST = "Commit a guess and a confidence first. Nothing was revealed."
NO_GUESS = ("No guess for {id} is saved on this computer yet, so the reveal will answer that a guess and a confidence come "  # the hook
            "first: qwk learn commit {id}.")
UNREACHABLE = ("Our server is unreachable, so the answer can't be released. Your guess is saved on your machine; "
               "try the reveal again later.")
UNKNOWN = "There's no lab case called {id}. Nothing was revealed."
UNKNOWN_COMMIT = "There's no lab case called {id}. Nothing was saved."
ALREADY = "You committed a guess for {id} on {at}. A case takes one guess; reveal it with qwk learn reveal {id}."
BAD_CONFIDENCE = "The confidence is a number from 0 to 100 (your percent). Nothing was saved."
UNKNOWN_DECISION = "There's no decision exercise called {id}. Nothing was shown."
BAD_CHOICE = "Pick one of the letters: {letters}. Nothing was saved."
BAD_GUESS = "Type your guess (up to 200 characters). Nothing was saved."


def store_path(env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("QWK_HOME") or qwk_home()) / "learn" / "commits.json"  # util's resolver, as the hooks


def saved(case: str, env: dict | None = None) -> tuple[Path, dict] | None:
    """(the store that holds it, the guess) for `case`, the first one made when two folders hold one, or None."""
    env = os.environ if env is None else env
    stores = [h / "learn" / "commits.json" for h in qwk_homes(env.get("QWK_HOME"))]
    got = [(p, rec) for p in stores if isinstance(rec := (read_json(p, {}) or {}).get(case), dict) and rec.get("token")]
    return min(got, key=lambda x: str(x[1].get("at") or ""), default=None)


def has_commit(case: str, env: dict | None = None) -> bool:
    """True when this machine holds a committed guess for `case` (the reveal hook's check)."""
    return saved(case, env) is not None


def decisions() -> dict[str, dict]:
    """The decision exercises by id (`qwk learn decide`): scenario and options only, never an answer."""
    doc = read_json(DECISIONS, {}) or {}
    return {d["id"]: d for d in doc.get("decisions", []) if isinstance(d, dict) and d.get("id")}


def case_ids() -> set[str]:
    doc = read_json(CASES, {}) or {}
    return {c["id"] for c in doc.get("cases", []) if isinstance(c, dict) and c.get("id")} | set(decisions())


def decide(case: str | None = None) -> tuple[int, str]:
    """(exit code, text). With no id, the list; with one, the scenario and its options, and how to answer."""
    ds = decisions()
    if not case:
        return 0, "Decision exercises (pick one, commit a letter and a confidence, then reveal):\n" + "\n".join(
            f"  {i}  {d.get('title', '')}" for i, d in ds.items())
    d = ds.get(case)
    if d is None:
        return 1, UNKNOWN_DECISION.format(id=case)
    opts = "\n".join(f"  {k}. {v['text']}" for k, v in d["options"].items())
    return 0, (f"{d['id']}: {d.get('title', '')}\n{d['scenario']}\n{d['question']}\n{opts}\n"
               f"Commit your choice first: qwk learn commit {d['id']} <letter> <confidence 0-100>. "
               f"Then qwk learn reveal {d['id']}.")


def _post(url: str, body: dict) -> tuple[int, dict]:
    """POST JSON, keyless. Returns (HTTP status, JSON body). Raises OSError when the server can't be reached."""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "qwk-learn"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except http.client.HTTPException as e:  # the answer was cut off
        raise OSError(str(e)) from None
    try:
        doc = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        doc = {}
    return status, doc if isinstance(doc, dict) else {}


def _send_commit(case: str, rec: dict, post, env: dict | None = None) -> bool:
    status, _ = post(server_base(env) + "/api/learn/commit", {"case": case, "token": rec["token"], "guess": rec["guess"],
                                       "confidence": rec["confidence"]})
    return 200 <= status < 300


def _mark_sent(path: Path, case: str) -> None:
    with locked(path):
        doc = read_json(path, {}) or {}
        doc[case]["sent"] = True
        write_json(path, doc)


def commit(case: str, guess: str, confidence: str, env: dict | None = None, post=None) -> tuple[int, str]:
    """(exit code, text). Saves the guess on this machine, then sends it. Exit 0 saved, 1 refused."""
    post = post or _post
    if case not in case_ids():
        return 1, UNKNOWN_COMMIT.format(id=case)
    guess = (guess or "").strip()
    if not guess or len(guess) > 200:
        return 1, BAD_GUESS
    try:
        conf = float(str(confidence).strip().rstrip("%"))
    except ValueError:
        return 1, BAD_CONFIDENCE
    if not 0 <= conf <= 100:
        return 1, BAD_CONFIDENCE
    if case in decisions():  # a decision's guess is one of its letters, kept upper-case
        letters = list(decisions()[case]["options"])
        if guess.upper() not in letters:
            return 1, BAD_CHOICE.format(letters=", ".join(letters))
        guess = guess.upper()
    path = store_path(env)
    if old := saved(case, env):
        return 1, ALREADY.format(id=case, at=str(old[1].get("at", "an earlier day"))[:10])
    with locked(path):
        doc = read_json(path, {}) or {}
        if case in doc:
            return 1, ALREADY.format(id=case, at=doc[case].get("at", "an earlier day")[:10])
        rec = {"token": secrets.token_urlsafe(32), "guess": guess, "confidence": conf, "at": iso(utcnow()),
               "sent": False}
        doc[case] = rec
        write_json(path, doc)
    try:
        sent = _send_commit(case, rec, post, env)
    except OSError:
        sent = False
    if sent:
        try:
            _mark_sent(path, case)
        except OSError:  # the server has the commit; a reveal sends it again, and the server ignores a repeat
            return 0, (f"Your guess for {case} is committed: our server has it, though this machine couldn't note "
                       f"that it was sent. Reveal the answer with qwk learn reveal {case}.")
        return 0, f"Your guess for {case} is committed. Reveal the answer with qwk learn reveal {case}."
    return 0, (f"Your guess for {case} is saved on your machine. Our server didn't take it yet; qwk learn reveal "
               f"{case} sends it first.")


def reveal(case: str, env: dict | None = None, post=None) -> tuple[int, str]:
    """(exit code, text). Exit 0 with the server's answer, 1 refused, 2 server unreachable."""
    post = post or _post
    if case not in case_ids():
        return 1, UNKNOWN.format(id=case)
    held = saved(case, env)
    if held is None:
        return 1, REVEAL_FIRST
    path, rec = held
    try:
        if not rec.get("sent"):
            if not _send_commit(case, rec, post, env):
                return 2, UNREACHABLE
            try:
                _mark_sent(path, case)
            except OSError:
                pass  # the server has the commit; noting it here is only a convenience
        status, body = post(server_base(env) + "/api/learn/reveal", {"case": case, "token": rec["token"]})
    except OSError:
        return 2, UNREACHABLE
    if status == 404:
        return 1, UNKNOWN.format(id=case)
    if 400 <= status < 500:
        return 1, REVEAL_FIRST
    if not 200 <= status < 300:
        return 2, UNREACHABLE
    return 0, (f"Your guess: {rec['guess']} (confidence {rec['confidence']:g}%).\nThe answer key: "
               + json.dumps(body, sort_keys=True, ensure_ascii=False))
