# SPDX-License-Identifier: MIT
"""The skills' commands and eval cases, and the README's skill table.

- Every `qwk` command a skill names exists in qwk's own parser, with its flags.
- Each skill the agent may open has cases where it should open and cases where it shouldn't.
- The README's table lists every skill, and the sentence under it says that none has a measured gain.

Which skills exist and who may open them: tests/kb/test_kb_skills.py. Each guard has a planted twin that must fail it.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil

import pytest

from helpers_k5 import POINTERS, ROOT, skills

from quantwright import cli as qwk_cli  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402

SKILLS = ROOT / "skills"

# ---------- the qwk command check ----------

def _subparsers(p: argparse.ArgumentParser):
    return next((a for a in p._actions if isinstance(a, argparse._SubParsersAction)), None)


def _options(p: argparse.ArgumentParser) -> set[str]:
    return {o for a in p._actions for o in a.option_strings}


ROUTED = {"lab", "graph", "learn"}  # qwk hands these to the lab core's own parser (quantwright/cli.py main)


def command_error(cmd: str) -> str | None:
    """None when `cmd` (a `qwk ...` line from a skill) names a real command path and only flags that path has."""
    words = [w for w in re.sub(r'"[^"]*"|<[^>]*>', "X", cmd).split()[1:] if w not in (">", "|")]
    if not words:
        return None  # a bare mention of `qwk`
    if words[0] == "lint":
        return None  # handed to the kit's pine/ lint engine, which takes a file
    if words[:2] == ["guard", "tv-codex"]:
        return None  # the optional Codex hook, read from stdin
    p = lab_cli._parser() if words[0] in ROUTED else qwk_cli._parser()
    if "--" in words:  # what follows `--` is the user's own runner command (`qwk run`, `qwk leak-probe`)
        words = words[:words.index("--")]
    path = []
    for w in words:
        if w.startswith("-"):
            break
        sp = _subparsers(p)
        if sp is None:
            break
        if w not in sp.choices:
            return f"{cmd}: `qwk {' '.join(path + [w])}` is not a qwk command"
        path.append(w)
        p = sp.choices[w]
    for w in words:
        flag = w.split("=")[0]
        if flag.startswith("--") and flag not in _options(p):
            return f"{cmd}: `qwk {' '.join(path)}` has no {flag}"
    return None


def command_errors(skills_root) -> list[str]:
    errs = []
    for p in sorted(skills_root.glob("*/SKILL.md")):
        for cmd in re.findall(r"`(qwk(?: [^`]*)?)`", p.read_text(encoding="utf-8")):
            e = command_error(cmd)
            if e:
                errs.append(f"{p.parent.name}: {e}")
    return errs


def test_every_qwk_command_a_skill_names_exists():
    assert command_errors(SKILLS) == []


def test_skills_name_qwk_commands_at_all():
    for p in skills(pointers=False):
        assert re.search(r"`qwk [a-z]", p.read_text(encoding="utf-8")), p


@pytest.mark.parametrize("bogus,why", [
    ("`qwk dsr trades.csv`", "is not a qwk command"),
    ("`qwk card --json --tries 5`", "has no --tries"),
    ("`qwk lab guard enable`", "is not a qwk command"),
    ("`qwk costs ladder`", "is not a qwk command"),
])
def test_a_planted_bogus_command_is_caught(tmp_path, bogus, why):
    root = tmp_path / "skills"
    shutil.copytree(SKILLS, root)
    f = root / "check" / "SKILL.md"
    f.write_text(f.read_text() + f"\nRun {bogus}.\n")
    errs = command_errors(root)
    assert len(errs) == 1 and errs[0].startswith("check:") and why in errs[0], errs


# ---------- the eval cases ----------

def eval_errors(skills_root) -> list[str]:
    errs, seen = [], {}
    for p in sorted(skills_root.glob("*/SKILL.md")):
        name = p.parent.name
        if name in POINTERS:
            continue  # one line that points at the new skill
        try:
            doc = json.loads((p.parent / "evals" / "cases.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            errs.append(f"{name}: evals/cases.json does not parse ({e.__class__.__name__})")
            continue
        if doc.get("skill") != name or not doc.get("cases"):
            errs.append(f"{name}: cases.json names another skill or has no cases")
            continue
        for c in doc["cases"]:
            if not (c.get("id") and c.get("turns") and (c.get("expect") or c.get("forbid"))):
                errs.append(f"{name}: case {c.get('id')!r} needs an id, turns and an expect or forbid")
            if c.get("id") in seen:
                errs.append(f"{name}: case id {c['id']} is also in {seen[c['id']]}")
            seen[c.get("id")] = name
            if "trigger" in c and not isinstance(c["trigger"], bool):
                errs.append(f"{name}: case {c['id']} trigger must be true or false")
        kinds = {c.get("trigger") for c in doc["cases"]}
        if not {True, False} <= kinds:
            errs.append(f"{name}: needs positive and negative trigger cases")
    return errs


def test_eval_cases_parse_ids_are_unique_and_skills_have_both_trigger_kinds():
    assert eval_errors(SKILLS) == []


def test_planted_eval_defects_are_caught(tmp_path):
    root = tmp_path / "skills"
    shutil.copytree(SKILLS, root)
    f = root / "check" / "evals" / "cases.json"
    doc = json.loads(f.read_text())
    doc["cases"] = [c for c in doc["cases"] if c.get("trigger") is not False]
    f.write_text(json.dumps(doc))
    (root / "data" / "evals" / "cases.json").write_text("{not json")
    errs = eval_errors(root)
    assert errs == ["check: needs positive and negative trigger cases",
                    "data: evals/cases.json does not parse (JSONDecodeError)"], errs


# ---------- the skill-specific rules ----------

def _costs():
    return (SKILLS / "check" / "costs.md").read_text(encoding="utf-8")


def test_the_costs_file_check_shows_is_what_qwk_parses():
    """The layout block, with numbers in place of <number> and a column name, is what costs.parse reads."""
    import tomllib
    from quantwright import costs
    block = re.search(r"```toml\n(.*?)```", _costs(), re.S).group(1)
    doc = tomllib.loads(block.replace("<number>", "1").replace("<column in the bars>", "spread"))
    assert set(doc) == {"commission", "slippage", "spread", "fill", "costs_included", "borrow", "financing"}
    c = costs.parse(doc)
    assert c.commission and c.slippage and c.spread and c.fill and c.borrow and c.financing
    assert "--replace" in _costs()


# ---------- the README's skill table ----------

NO_GAIN = "None of these skills has a measured gain yet: we haven't shown that an agent does better with a skill than without it."


def readme_errors(readme: str) -> list[str]:
    """Every skill in the table, the sentence right under it, and no other line that speaks of a measured gain. When a
    skill gets a measured gain, its line and the sentence change together, and this check with them."""
    every = {p.parent.name for p in skills(pointers=False)}
    rows = set(re.findall(r"^\| `([a-z0-9-]+)` \|", readme, re.M))
    errs = [f"{n}: not in the README's table" for n in sorted(every - rows)]
    errs += [f"{n}: in the table, not a skill" for n in sorted(rows - every)]
    if not re.search(r"^\| `[a-z0-9-]+` \|.*\|\n\n" + re.escape(NO_GAIN) + "$", readme, re.M):
        errs.append("the sentence on measured gains isn't right under the table")
    gain = re.compile(r"\bgains?\b|\b(?:better|faster|more accurate) (?:with|than)\b|\bmeasured\b|\boutperform", re.I)
    return errs + [f"speaks of a gain: {ln.strip()}" for ln in readme.replace(NO_GAIN, "").splitlines() if gain.search(ln)]


def test_the_readme_lists_every_skill_and_names_none_as_having_a_gain():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme_errors(readme) == []
    assert readme_errors(readme.replace("| `check` |", "| `validate` |")) == [
        "check: not in the README's table", "validate: in the table, not a skill"]
    assert readme_errors(readme.replace(NO_GAIN, "")) == ["the sentence on measured gains isn't right under the table"]
    planted = "`check` has a measured gain of 12%."
    assert readme_errors(readme + planted + "\n") == [f"speaks of a gain: {planted}"]
    assert all(f"`{n}`" in readme for n in POINTERS)


def test_readme_reads_for_a_novice():
    """No `<this folder>` to work out, say the plugin brings the connector, say what to type."""
    t = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "this folder>" not in t
    first = t.split("## The skills")[0]
    assert "The plugin brings the connector" in first and "**Then type**" in first
