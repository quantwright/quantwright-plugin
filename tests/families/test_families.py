# SPDX-License-Identifier: MIT
"""The 27-family table: every file a "vouched" cell names exists, and the table is the generated one.
`problems()` is the check; the must-fail cases plant a bogus file, a missing check, an unvouched blank and a hand edit."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("build_families", ROOT / "families" / "build_families.py")
bf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bf)


def problems(doc: dict, root: Path = ROOT) -> list[str]:
    bad = []
    if [f["n"] for f in doc["families"]] != list(range(1, 28)):
        bad.append("families are not exactly 1..27")
    used = set()
    for f in doc["families"]:
        for k in ("name", "engine", "agent_code", "not_vouched"):
            if not f.get(k, "").strip():
                bad.append(f"{f['n']}: empty {k}")
        for c in f["vouched"]:
            used.add(c)
            if c not in doc["checks"]:
                bad.append(f"{f['n']}: unknown check {c}")
    for c in doc["checks"]:
        if c not in used:
            bad.append(f"check {c} is used by no family")
    for c, ch in doc["checks"].items():
        if not ch["files"] or not ch["what"].strip():
            bad.append(f"check {c}: no file or no words")
        for x in ch["files"]:
            side, _, rel = x.partition(":")
            if side not in ("app", "kit"):
                bad.append(f"check {c}: {x} has no app:/kit: prefix")
            elif side == "kit" and not (root / rel).is_file():
                bad.append(f"check {c}: {x} does not exist")
    if doc.get("digest") != bf.digest(doc):
        bad.append("digest does not match the rows (hand edit?)")
    return bad


def table() -> dict:
    return json.loads((ROOT / "families" / "families.json").read_text(encoding="utf-8"))


def test_every_named_file_exists_and_the_table_is_whole():
    assert problems(table()) == []


def test_json_and_markdown_are_the_generated_ones():
    doc = bf.build()
    assert table() == doc
    assert (ROOT / "families" / "families.md").read_text(encoding="utf-8") == bf.markdown(doc)


def test_readme_points_at_the_table():
    assert "families/families.md" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_planted_bogus_test_file_is_caught():
    d = copy.deepcopy(table())
    d["checks"]["engine-numbers"]["files"] = ["kit:tests/k4/test_that_does_not_exist.py"]
    assert any("does not exist" in p for p in problems(d))


@pytest.mark.parametrize("mutate,word", [
    (lambda d: d["families"].pop(), "1..27"),
    (lambda d: d["families"][0]["vouched"].append("nope"), "unknown check"),
    (lambda d: d["families"][0].update(not_vouched=""), "empty"),
    (lambda d: d["checks"]["kit-tv-read"]["files"].append("tests/x.py"), "prefix"),
    (lambda d: d["families"][0].update(engine="changed by hand"), "digest"),
])
def test_planted_defects_are_caught(mutate, word):
    d = copy.deepcopy(table())
    mutate(d)
    assert any(word in p for p in problems(d))
