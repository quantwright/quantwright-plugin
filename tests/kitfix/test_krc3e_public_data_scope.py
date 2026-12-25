# SPDX-License-Identifier: MIT
"""QuantWright plus an agent must never be weaker than the agent alone. No text bans fetching data
or searching the web, none makes the count a budget ("one run per round"), and none uses the server's `beat` answer to
check another dataset (Tiingo's terms) or names a public price source. What the skills say in full: tests/kb."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
SCANNED = ["skills", "agents", "hooks", "templates", "output-styles"]
SUFFIXES = {".md", ".json", ".toml", ".txt", ".yml", ".yaml", ".template"}
BAN = re.compile(
    r"\b(?:never|do not|don't)\b[^.;\n]{0,40}\b(?:download|fetch) (?:prices|data)\b"
    r"|\b(?:never|do not|don't) download\b"
    r"|\b(?:never|do not|don't) (?:look|search) for [^.;\n]{0,40}\bon the web\b"
    r"|\b(?:never|do not|don't) (?:search|browse) the web\b"
    r"|\b(?:never|do not|don't) (?:use|run) (?:a )?web ?(?:search|fetch)\b", re.I)
def _flat(t: str) -> str:
    return " ".join(t.split())


def ban_hits(root: Path) -> list[str]:
    files = [p for d in SCANNED for p in (root / d).rglob("*") if p.is_file() and p.suffix in SUFFIXES]
    files.append(root / "README.md")
    return [f"{p.relative_to(root).as_posix()}: {m.group(0)}" for p in sorted(files)
            for m in BAN.finditer(_flat(p.read_text(encoding="utf-8")))]


def test_no_skill_agent_hook_or_template_text_bans_downloading_or_web_search():
    assert ban_hits(ROOT) == []


@pytest.mark.parametrize("line", [
    "never estimate one, never download prices and never look for results on the web.",
    "If the user has no copy of the data, say that nothing was compared. Never fill in data or fetch prices.",
    "Do not search the web.",
])
def test_the_ban_scan_catches_a_planted_ban(tmp_path, line):
    for d in SCANNED:
        (tmp_path / d).mkdir()
    (tmp_path / "README.md").write_text("ok\n")
    (tmp_path / "agents" / "x.md").write_text(line + "\n")
    assert ban_hits(tmp_path)


def test_one_run_per_round_is_gone_everywhere():
    """The count is a record, not a budget: no skill tells the agent to skip a rerun because it "would add a counted try"."""
    files = [p for d in SCANNED for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in SUFFIXES]
    hits = [p.relative_to(ROOT).as_posix() for p in files + [ROOT / "README.md"]
            if "one run per round" in _flat(p.read_text(encoding="utf-8")).lower()]
    assert hits == []


RECONCILE = re.compile(r"\b(?:check|compare|match|reconcile|confirm|validate|verify)\b[^.;\n]{0,80}\bbeat\b"
                       r"|\bbeat\b[^.;\n]{0,80}\b(?:check|reconcile|confirm|validate|verify)\b", re.I)
SOURCE_NAMES = re.compile(r"\b(?:yahoo|stooq|yfinance|alpha ?vantage|google finance)\b", re.I)


def test_no_text_reconciles_its_own_buy_and_hold_with_the_server_or_names_a_source():
    """Tiingo's terms forbid using their data to "validate, reconcile,
    or confirm another dataset", so no kit text tells the agent to check its public figure against the server's `beat`;
    and the kit names no public data source."""
    files = [p for d in SCANNED for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in SUFFIXES]
    for p in files + [ROOT / "README.md"]:
        t = _flat(p.read_text(encoding="utf-8"))
        assert not RECONCILE.search(t), (p.relative_to(ROOT).as_posix(), RECONCILE.search(t).group(0))
        assert not SOURCE_NAMES.search(t), (p.relative_to(ROOT).as_posix(), SOURCE_NAMES.search(t).group(0))


@pytest.mark.parametrize("line", ["Check your buy-and-hold figure against the server's beat answer.",
                                  "If the result's beat disagrees, reconcile the two figures."])
def test_the_reconcile_scan_catches_a_planted_line(line):
    assert RECONCILE.search(line)


def test_lab_rule_1_is_every_check_counted():
    rule = "Run every check the question needs; every version run through `qwk` or our server is counted."
    for rel in ("templates/lab/LAB.md", "templates/lab/agents-block.md"):
        t = _flat((ROOT / rel).read_text(encoding="utf-8")).replace("through `qwk` is", "through `qwk` or our server is")
        assert rule in t and "extra versions only when asked" not in t, rel
