# SPDX-License-Identifier: MIT
"""Kit release: a gate reads its evidence. For every gate: an empty file, a file made on another kit, a file that
says FAIL, skipped or pending, a date before the files it speaks for, and a date in the future are all refused."""
from __future__ import annotations

import datetime as dt
import functools
import json
import re
import shutil
from pathlib import Path

import pytest
from gate_kit import FILES, commit, good, make_kit, write_all_good

from release import check_gates
from release.check_gates import GATES, SPEAKS_FOR, missing_gates

GATE_FILES = {**GATES, "codex_evidence": "codex-run.md"}
MARKDOWN = sorted(SPEAKS_FOR)
ALL = sorted(GATE_FILES)
LENS = check_gates.LENS_FILE


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    d = tmp_path_factory.mktemp("made")
    write_all_good(make_kit(d / "kit"), d / "evidence")
    return d


@pytest.fixture(scope="module")
def kit(made):
    """Shared: no test that takes it commits."""
    return made / "kit"


@pytest.fixture
def own(tmp_path, made):
    return shutil.copytree(made / "kit", tmp_path / "own")


@pytest.fixture
def ev(tmp_path, made):
    return shutil.copytree(made / "evidence", tmp_path / "evidence")


@functools.cache
def _kit(root: Path, head: str) -> check_gates.Kit:
    return check_gates.Kit(root)


def at(root: Path) -> check_gates.Kit:
    """The kit at this repository's commit; one object per commit, so git is asked once."""
    ref = root / ".git" / (root / ".git/HEAD").read_text().split()[1]
    return _kit(root, ref.read_text())


def fails(gate: str, ev: Path, kit: Path, text: str) -> bool:
    if gate == "codex_evidence":
        (ev / "README.md").write_text("Tested with Codex 0.163.0.\n")
        (ev / "codex-run.md").write_text(text + "\n`codex-cli 0.163.0`\n", encoding="utf-8")
        return check_gates.codex_evidence(ev, ev, at(kit)) == ["codex_evidence:no_passing_run_on_this_kit"]
    (ev / GATES[gate]).write_text(text, encoding="utf-8")
    failing = list(check_gates.problems(ev, at(kit)))
    assert set(failing) <= {gate}, "one broken file fails only its own gate"
    return failing == [gate]


def day(text: str, new: str) -> str:
    """The same evidence dated otherwise."""
    return re.sub(r'(date: |"checked_on": "|"fetched_at": ")\d{4}-\d\d-\d\d', rf"\g<1>{new}", text)


@pytest.mark.parametrize("gate", ALL)
def test_good_evidence_passes(gate, ev, kit):
    assert not fails(gate, ev, kit, good(kit, gate, at(kit)))


@pytest.mark.parametrize("gate", ALL)
@pytest.mark.parametrize("text", ["", "\n", "x", "{}", "[]", "null", "The run was green.\n"])
def test_red_an_empty_file_or_one_that_only_exists(gate, text, ev, kit):
    assert fails(gate, ev, kit, text)


@pytest.mark.parametrize("gate", sorted(GATES))
def test_red_no_file(gate, ev, kit):
    (ev / GATES[gate]).unlink()
    assert missing_gates(ev, kit) == [gate]


@pytest.mark.parametrize("gate", sorted(set(ALL) - {"ledger_7_days"}))
def test_red_a_file_for_another_commit(gate, ev, own):
    """The evidence was right for the commit before; then the files it speaks for changed."""
    old = good(own, gate)
    for f in (*FILES, LENS):
        (own / f).write_text((own / f).read_text() + "changed\n", newline="\n")
    commit(own)
    write_all_good(own, ev)
    assert fails(gate, ev, own, old)
    assert not fails(gate, ev, own, good(own, gate))


@pytest.mark.parametrize("gate", MARKDOWN)
def test_red_a_file_that_names_this_hash_but_another_commit(gate, ev, own):
    first = check_gates.Kit(own).commit
    for f in FILES:
        (own / f).write_text("changed\n", newline="\n")
    now = commit(own)
    write_all_good(own, ev)
    assert fails(gate, ev, own, good(own, gate).replace(now, first))
    assert fails(gate, ev, own, good(own, gate).replace(now, now[:7]))  # a short commit id isn't a commit id


@pytest.mark.parametrize("gate", MARKDOWN)
@pytest.mark.parametrize("word", ["FAIL", "fail", "failed", "skipped", "pending", "not run", ""])
def test_red_a_result_that_is_not_pass(gate, word, ev, kit):
    assert fails(gate, ev, kit, good(kit, gate, at(kit)).replace("result: pass", f"result: {word}"))


@pytest.mark.parametrize("gate", MARKDOWN)
@pytest.mark.parametrize("line", ["| two | **FAIL** (331 over) |", "| two | skipped |", "**Status: not run.** It needs a person.",
                                  "- **Result: pending**", "Result: FAILED"])
def test_red_a_status_below_the_block_that_says_otherwise(gate, line, ev, kit):
    assert fails(gate, ev, kit, good(kit, gate, at(kit)) + line + "\n")
    assert not fails(gate, ev, kit, good(kit, gate, at(kit)) + "\n## History (not evidence)\n" + line + "\n")


@pytest.mark.parametrize("leg", check_gates.CHECKS["windows_hooks"])
def test_red_windows_needs_every_leg(leg, ev, kit):
    text = good(kit, "windows_hooks", at(kit))
    assert fails("windows_hooks", ev, kit, text.replace(f"check {leg}: pass\n", ""))
    assert fails("windows_hooks", ev, kit, text.replace(f"check {leg}: pass", f"check {leg}: skipped"))


@pytest.mark.parametrize("gate", MARKDOWN)
def test_red_evidence_for_another_gate(gate, ev, kit):
    other = next(g for g in MARKDOWN if g != gate)
    assert fails(gate, ev, kit, good(kit, gate, at(kit)).replace(f"gate: {gate}", f"gate: {other}"))


@pytest.mark.parametrize("gate", ALL)
@pytest.mark.parametrize("when", ["2026-12-19", "2099-01-01", "someday"])
def test_red_a_date_before_the_files_or_in_the_future_or_none(gate, when, ev, kit):
    if gate == "ledger_7_days" and when == "2026-12-19":
        when = json.loads(good(kit, gate))["window_days"][-1]["day"]  # its own last day: the day wasn't over
    assert fails(gate, ev, kit, day(good(kit, gate, at(kit)), when))


@pytest.mark.parametrize("change", [{"result": "failed"}, {"result": "pending"}, {"errors": 2}, {"errors": None},
                                    {"table_drawn": False}, {"kit_sha": ""}])
def test_red_a_lens_compile_that_did_not_work(change, ev, kit):
    assert fails("lens_verified", ev, kit, json.dumps({**json.loads(good(kit, "lens_verified")), **change}))


def test_red_a_ledger_week_that_does_not_qualify(ev, kit):
    rec = json.loads(good(kit, "ledger_7_days"))
    week = rec["window_days"]
    for change in ({"qualified": False}, {"prod_sha": "abc"}, {"window_days": week[:6]}, {"window_days": week[:3] + week[4:] + week[:1]},
                   {"window_days": week[:6] + [{**week[6], "qualifies": False}]}):
        assert fails("ledger_7_days", ev, kit, json.dumps({**rec, **change})), change


def test_red_a_ledger_week_older_than_two_weeks(ev, kit):
    def ending(days_ago: int) -> str:
        last = dt.date.today() - dt.timedelta(days=days_ago)
        rec = json.loads(good(kit, "ledger_7_days"))
        return json.dumps({**rec, "window_days": [{"day": str(last - dt.timedelta(days=6 - i)), "qualifies": True} for i in range(7)]})
    assert not fails("ledger_7_days", ev, kit, ending(14))
    assert fails("ledger_7_days", ev, kit, ending(15))
    assert "more than 14 days ago" in check_gates.ledger_problem(ending(15), at(kit))


def test_evidence_added_after_the_kit_keeps_the_kit_the_same(ev, own):
    """Evidence is committed on top of the commit it was made on, and a skill's measured record is evidence too."""
    before = check_gates.Kit(own).kit_id()
    for f in ("release/evidence/windows-hooks.md", "skills/a/evals/record.lock", "K9-SCOPE.md"):
        (own / f).parent.mkdir(parents=True, exist_ok=True)
        (own / f).write_text("evidence\n")
    commit(own, "2026-12-22")
    assert check_gates.Kit(own).kit_id() == before and missing_gates(ev, own) == []


def test_the_same_kit_in_a_repository_with_a_fresh_history_passes(tmp_path, ev, kit):
    """The public repository doesn't know the private commit, and every file there is dated the day it was published."""
    public = make_kit(tmp_path / "public", day="2026-12-22")
    assert check_gates.Kit(public).commit != check_gates.Kit(kit).commit
    assert missing_gates(ev, public) == []
    (public / "hooks/hooks.json").write_text("changed\n")
    commit(public, "2026-12-22")
    assert {"windows_hooks", "hooks_reference_reread", "budget_report"} == set(missing_gates(ev, public))


def test_one_version_everywhere_and_the_tag_names_it(tmp_path):
    root = check_gates.ROOT
    version = check_gates.tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if (root / "quantwright" / "__init__.py").is_file():  # not in the tree the wheel is tested from
        assert check_gates.versions_differ(root) == [] == check_gates.versions_differ(root, f"v{version}")
        assert check_gates.versions_differ(root, "v9.9.9")


def test_each_place_that_holds_the_version_is_compared(tmp_path):
    places = {"pyproject.toml": '[project]\nversion = "1.0"\n', "quantwright/__init__.py": '__version__ = "1.0"\n',
              "quantwright/lab/common.py": 'KIT_VERSION = "1.0"\n', "uv.lock": '[[package]]\nname = "quantwright"\nversion = "1.0"\n',
              **{f: '{"version": "1.0"}' for f in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json", "release/core-only-plugin.json")}}
    for rel, text in places.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    assert check_gates.versions_differ(tmp_path) == []
    for rel, text in places.items():
        (tmp_path / rel).write_text(text.replace("1.0", "0.9"))
        assert f"{rel}=0.9" in "".join(check_gates.versions_differ(tmp_path)), rel
        (tmp_path / rel).write_text(text)
