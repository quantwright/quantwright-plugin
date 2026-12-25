# SPDX-License-Identifier: MIT
"""Kit copy uses only the vocabulary for tries, seals and data claims (a grep with an allowlist),
here over everything the forward check prints. Local tries are "logged on your machine"; "counted" is our server's
word, so it never appears in a local forward check. No advice word and none of the banned copy words."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kb"))
from kb_fixtures import run  # noqa: E402

from quantwright import forwardcheck  # noqa: E402

ADVICE = ("should", "stop", "costs you", "size down", "trade smaller", "next trade")
BANNED_COPY = ("verified safe", "secure", "certified", "tamper-proof", "edge", "profitable", "guaranteed",
               "pass probability")
# words that name how a try, a seal or a data claim is known; only these may be used for it here
NOT_THE_VOCABULARY = ("counted", "recorded", "tracked", "tallied", "saved", "stored", "verified", "validated",
                      "authenticated", "notarised", "notarized", "stamped")
ALLOWED_LOGGED = re.compile(r"\blogged\b(?! on your machine)")
REG = "2029-03-01T00:00:00Z"
TRADES = ("entry_ts,exit_ts,side,qty,entry_price,exit_price,pnl\n"
          "2029-02-20T15:00:00,2029-02-20T16:00:00,long,1,100,101,10\n"
          "2029-03-02T15:00:00,2029-03-02T16:00:00,long,1,100,103,30\n")


def outputs(tmp_path) -> list[str]:
    lab, f = str(tmp_path), tmp_path / "t.csv"
    f.write_text(TRADES)
    g = tmp_path / "none.csv"
    g.write_text(TRADES.split("\n")[0] + "\n")
    got = [forwardcheck.FIRST_WARNING, forwardcheck.SECOND_REFUSED]
    got += [v for k, v in vars(forwardcheck).items() if k.isupper() and isinstance(v, str) and k not in ("BY",)]
    _, out, _ = run(["forward-check", "hidden-years", "--window", "SIM-1", "--lab", lab])
    _, _, err = run(["forward-check", "hidden-years", "--window", "SIM-1", "--lab", lab])
    got += [out, err]
    for path in (f, f, g):                                     # looks 1 and 2 with trades, then none after registration
        _, out, _ = run(["forward-check", "run", "--trades", str(path), "--registered-at", REG, "--lab", lab])
        got += [out, json.loads(out)["text"]]
    return got


def bad_words(text: str) -> list[str]:
    low = text.lower()
    hits = [w for w in ADVICE + BANNED_COPY if re.search(rf"\b{re.escape(w)}\b", low)]
    hits += [w for w in NOT_THE_VOCABULARY if re.search(rf"\b{w}\b", low)]
    hits += ALLOWED_LOGGED.findall(low)
    return hits


def test_the_forward_check_uses_only_the_vocabulary_and_no_banned_word(tmp_path):
    texts = outputs(tmp_path)
    assert len(texts) >= 10
    assert [(t[:60], bad_words(t)) for t in texts if bad_words(t)] == []
    assert any("logged on your machine" in t for t in texts)  # the local word is actually used


@pytest.mark.parametrize("planted", ["counted on your machine", "a try recorded", "we should stop here", "a secure look",
                                     "logged"])
def test_the_grep_catches_each_kind_of_bad_word(planted):
    assert bad_words(planted)
