# SPDX-License-Identifier: MIT
"""The kit says which count a count is, and keeps its words apart.

The server's try count is the lifetime floor, so `qwk state` says "(all time)" beside it.
"freeze", "frozen" and "lock" are the server court freeze's words. Everywhere else the kit says "register" (the Lens
version, /check, create_study), "committed" (the run commitment) or "track". The files named below are the court and
rule-freeze surfaces, or use the word for something else (a lock file, a lockbox, a firm's drawdown lock, a statistical
chart's frozen limits); a new file with the word in it is a new finding, not a quiet addition.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

import quantwright
from quantwright import commitment
from quantwright.lab import graph
from quantwright.lab.common import QW_TOOLS


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
from k2_fixtures import make_lab  # noqa: E402
WORD = re.compile(r"\b(freez\w*|frozen|unfreez\w*|lock(?:s|ed|ing)?|unlock\w*)\b", re.I)

# Each file, and why it may use the word. Court = freeze_strategy's surfaces (court, rule-freeze, the
# stamped export, the fills court, the forward check).
ALLOWED = {
    "quantwright/freeze.py": "court: qwk rule-freeze",
    "quantwright/court.py": "court",
    "skills/check/SKILL.md": "court: `qwk rule-freeze`, in the user's own word",
    "quantwright/courtfreeze.py": "court",
    "quantwright/normalrange.py": "court",
    "quantwright/courtintake.py": "court",
    "quantwright/fillscourt.py": "court",
    "quantwright/forwardcheck.py": "court: a frozen rule's forward trades",
    "quantwright/kbcli.py": "court send / fills court",
    "quantwright/rulevsyou.py": "court: a frozen rule against your fills",
    "quantwright/export.py": "the freeze-stamped export, and env.lock (a file name)",
    "quantwright/artifact.py": "court: the report's tries tree counts `qwk rule-freeze`'s freeze events",
    "quantwright/verify.py": "env.lock (a file name)",
    "quantwright/commitment.py": "env.lock (a file name)",
    "quantwright/vectors.py": "court vectors",
    "quantwright/cli.py": "court and rule-freeze commands, data lock, the lock files",
    "quantwright/card.py": "'A card has no frozen rule': the court's term, in a code comment",
    "quantwright/propreplay.py": "a firm's drawdown lock (its own rule)",
    "quantwright/proprules.py": "a firm's drawdown lock (its own rule)",
    "quantwright/propcli.py": "a firm's drawdown lock (its own rule)",
    "quantwright/spcsim.py": "statistical chart limits, frozen from the first weeks (a hidden vector)",
    "quantwright/lab/common.py": "a file lock",
    "quantwright/lab/learn.py": "a file lock",
    "quantwright/lab/hooks.py": "a file lock",
    "quantwright/lab/plugin_venv.py": "a file lock",
    "quantwright/lab/lockbox.py": "the lockbox (unchanged)",
    "quantwright/lab/cli.py": "the lockbox commands (unchanged)",
    "quantwright/lab/graph.py": "event type names and a file lock (identifiers)",
    "quantwright/lab/__init__.py": "none expected",
    "docs/seal-contract.md": "the seal contract; not part of the public kit",
    "docs/freeze-a-rule.md": "court: the freeze walkthrough (K-2)",
    "docs/release-and-rollback.md": "uv's own command name, for the maintainer",
    "families/families.md": "'frozen values' of the engine's golden numbers; frozen rules (court)",
    "pitfalls/validation.md": "plain English about tuning on a test block, not a product step",
    "skills/my-trades/SKILL.md": "court: rule vs you",
    "agents/researcher.md": "names the freeze tool it may not call",
    "lockbox/quantwright-lockbox.py": "the lockbox (unchanged)",
}
SCANNED = [*ROOT.glob("quantwright/**/*.py"), *ROOT.glob("skills/**/SKILL.md"), *ROOT.glob("agents/*.md"),
           *ROOT.glob("pitfalls/*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("hooks/*"), *ROOT.glob("families/*.md"),
           *ROOT.glob("lockbox/*.py")]


# QuantWright's own tool names (freeze_strategy, list_freezes, withdraw_freeze) are API identifiers, not wording: a hook
# matcher or its README row must name them (ksh). They are taken out of a line before the scan; prose is still scanned.
_TOOLS = re.compile(r"\b(" + "|".join(sorted(QW_TOOLS)) + r")\b")


def _hits(path: Path) -> list[str]:
    out = []
    for i, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        if WORD.search(_TOOLS.sub("", line)):
            out.append(f"{path.relative_to(ROOT)}:{i}: {line.strip()[:120]}")
    return out


def test_freeze_frozen_lock_appear_only_on_the_named_surfaces():
    found = [h for p in SCANNED if p.is_file() and p.relative_to(ROOT).as_posix() not in ALLOWED for h in _hits(p)]
    assert found == [], "B6: 'freeze', 'frozen' and 'lock' are the court freeze's words; say register, committed or track elsewhere"


def test_the_scan_sees_a_planted_word():
    assert WORD.search("This locks your rule") and WORD.search("A frozen copy") and WORD.search("freezing")
    assert not WORD.search("a clock, a block, unblocked")


def test_tool_names_are_not_wording_but_prose_beside_them_is_still_found():
    row = "| `h2` | PreToolUse `^mcp__.+__(freeze_strategy|list_freezes|withdraw_freeze)$` |"
    assert WORD.search(row) and not WORD.search(_TOOLS.sub("", row))
    assert WORD.search(_TOOLS.sub("", row + " Checks a frozen rule |"))  # must-fail twin: prose beside the names is found


def test_the_run_commitment_says_committed_not_registered():
    assert "committed" in commitment.UNREACHABLE and "registered" not in commitment.UNREACHABLE
    assert "registered" not in commitment.REGISTERED_BY_TEST and "commits" in commitment.REGISTERED_BY_TEST


def test_the_rule_notice_says_registered_rules_not_a_registered_freeze():
    src = (ROOT / "quantwright" / "rulenotice.py").read_text(encoding="utf-8")
    assert "registered freeze" not in src and "Your registered rules" in src


def test_the_try_count_names_its_scope(tmp_path):
    """The server's count is the lifetime floor, so it says so; the machine's log is its own count."""
    lab = make_lab(tmp_path)
    quantwright.record("v0", "s", lab=lab)
    st = lab / ".quant" / "state" / "server.json"
    st.parent.mkdir(parents=True)
    st.write_text(json.dumps({"research_state": {"n": 20}}))
    line = graph.count_line(lab)
    assert line == "N tries: 20 counted on our servers (all time), 1 logged on your machine"
    assert "(all time)" in line


def test_the_run_commitment_is_committed_on_the_card_and_in_the_reply():
    """The card's random-checks line and the commitment reply say commitment, never registration."""
    from quantwright import card
    for t in (card.RANDOM_CHECKS, card.RANDOM_CHECKS_TIINGO):
        assert "after that commitment" in t and "registration" not in t
    src = (ROOT / "quantwright" / "commitment.py").read_text(encoding="utf-8")
    assert '"Committed: the two fingerprints were sent' in src and '"Registered: ' not in src


def test_the_combine_skill_says_rules_not_frozen_rules():
    t = (ROOT / "skills" / "combine" / "SKILL.md").read_text(encoding="utf-8")
    assert "frozen" not in t.lower() and "the user's own rules" in t
