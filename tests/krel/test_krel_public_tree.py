# SPDX-License-Identifier: MIT
"""release/check_public_tree.py: each thing that must not become public is found in a planted commit, and a clean one passes.
The planted texts are put together here, so this file, which is public too, doesn't hold them."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

import pytest
from gate_kit import ROOT, commit, make_kit

from release import check_public_tree as cpt

NAME, HOST = "zork", "stage.quantwright.com"
sha = lambda t: hashlib.sha256(t.encode()).hexdigest()  # noqa: E731
REVIEWED = {"name_sha256": [sha(NAME)], "host_sha256": [sha(HOST)], "key_sha256": {}, "email_sha256": {}, "files": {}}
AT = "@"

PLANTED = {
    "home path": ["path: /Us" + "ers/alex/kit", "C:\\Us" + "ers\\alex\\kit", "see ~/q" + "w-work/notes"],
    "owner's name": [f"asked {NAME.title()} today", f"checked_by: {NAME}", f"{NAME.upper()}'s file"],
    "email address": [f"write to alex{AT}gmail.com", f"sales{AT}quantwright.com"],
    "staging address": [f"https://{HOST}/api"],
    "key or token": ["sk_li" + "ve_" + "a1b2c3d4e5", "ghp" + "_" + "a" * 30, "-----BEGIN RSA PRIV" + "ATE KEY-----",
                     "postgres:" + f"//u:pw{AT}db/x", "pypi" + "-" + "A" * 40],
}
NAMES = {
    "on the leave-out list": ["K2-SCOPE.md", "release/evidence/measure/alpha-default.json", "tests/skills7/gen_prop_fixtures.ts",
                                 "quantwright/data/flexpull.py", "quantwright/FlexPull.py", "learn/seal-contract.md"],
    "internal document or raw log": ["docs/K9-SCOPE-notes.md", "PLAN-2026.md", "release/evidence/run.log", "a/turn-01.jsonl", "CLAUDE.md"],
    "data file nobody reviewed": ["tests/real-prices.csv", ".env", "keys/a.pem"],
}


def findings(root, private=False):
    return cpt.check(cpt.Kit(root), private, REVIEWED)


def kinds(root):
    return {k for k, _ in findings(root)[1]}


def test_a_clean_kit_passes_and_reserved_addresses_are_nobodys(tmp_path):
    kit = make_kit(tmp_path / "kit")
    (kit / "README.md").write_text(f"support{AT}quantwright.com jane{AT}example.com t{AT}example.invalid /Users/you/data\n")
    commit(kit)
    public, found, out = findings(kit)
    assert found == [] and out == [] and "README.md" in public


@pytest.mark.parametrize("kind", PLANTED)
def test_red_a_planted_text_is_found_where_it_is(kind, tmp_path):
    kit = make_kit(tmp_path / "kit")
    for i, text in enumerate(PLANTED[kind]):
        (kit / f"note{i}.md").write_text(f"first line\n{text}\n")
    commit(kit)
    found = findings(kit)[1]
    assert {k for k, _ in found} == {kind}
    assert [p.split(" ")[0] for _, p in found] == [f"note{i}.md:2" for i in range(len(PLANTED[kind]))]


@pytest.mark.parametrize("kind", NAMES)
def test_red_a_file_that_must_not_be_there_is_found_by_its_name(kind, tmp_path):
    for i, name in enumerate(NAMES[kind]):
        kit = make_kit(tmp_path / f"kit{i}")
        (kit / name).parent.mkdir(parents=True, exist_ok=True)
        (kit / name).write_text("x\n")
        commit(kit)
        assert kinds(kit) == {kind}, name


def test_red_a_left_out_file_under_another_name_is_found_by_its_text_in_both_repositories(tmp_path):
    kit = make_kit(tmp_path / "kit")
    rules = [r for r in cpt.Kit(kit).rules if "holds" in r]
    for i, rule in enumerate(rules):
        (kit / f"note{i}.md").write_text(f"# {rule['holds']}\n")
    commit(kit)
    for private in (True, False):
        assert findings(kit, private)[1] == [("text of a file on the leave-out list", f"note{i}.md (as {rule['path']})")
                                             for i, rule in enumerate(rules)]


def test_utf16_and_file_names_are_read_too(tmp_path):
    kit = make_kit(tmp_path / "kit")
    (kit / "a.txt").write_bytes(f"for {NAME}\n".encode("utf-16"))
    (kit / f"{NAME}-notes.txt").write_text("x\n")
    commit(kit)
    assert [k for k, _ in findings(kit)[1]] == ["owner's name"] * 2


def test_the_private_commit_lists_what_stays_behind_and_the_rest_is_public(tmp_path):
    kit = make_kit(tmp_path / "kit")
    (kit / "K2-SCOPE.md").write_text(f"{NAME}\n")
    commit(kit)
    public, found, out = findings(kit, private=True)
    assert out == ["K2-SCOPE.md"] and found == [] and "K2-SCOPE.md" not in public


def test_every_reviewed_row_has_a_reason():
    rows = json.loads((ROOT / "release" / "public-tree-reviewed.json").read_text(encoding="utf-8"))
    for group in ("key_sha256", "email_sha256", "files"):
        assert rows[group] and all(len(why) > 10 for why in rows[group].values()), group


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="the tree the wheel is tested from has no git history")
def test_the_command_writes_the_list_and_the_folder(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "release" / "check_public_tree.py"), "--private", "--list", str(tmp_path / "list.txt"),
                    "--export", str(tmp_path / "tree")], capture_output=True, text=True, cwd=ROOT)
    listed = (tmp_path / "list.txt").read_text(encoding="utf-8").split()
    written = sorted(p.relative_to(tmp_path / "tree").as_posix() for p in (tmp_path / "tree").rglob("*") if p.is_file())
    assert "pyproject.toml" in listed and sorted(listed) == written and not any("SCOPE" in p for p in written)
    # committed again with a fresh history it is the same kit: every byte, and scripts/qwk still runs
    git = ["git", "-C", str(tmp_path / "tree"), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "public"]):
        subprocess.run([*git, *args], check=True)
    here, there = (subprocess.run([sys.executable, str(t / "release" / "kitid.py")], capture_output=True, text=True, check=True).stdout
                   for t in (ROOT, tmp_path / "tree"))
    assert here == there
