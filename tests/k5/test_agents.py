# SPDX-License-Identifier: MIT
"""The three subagents and their tool lists.

- `kill-tester` and `reviewer`: run their own checks in a scratch copy, no Edit or Write. `reviewer`: gets
  code and spec only, framing-blind. `researcher`: read-only,
  reads untrusted text, no run, freeze or post tool.
- The tool list is checked as an exact set. A missing `tools` line means "inherit everything", so it also fails.
- The reviewer's input is built by `qwk review-packet`; anything but prereg, spec and code is dropped.
- Eval cases carry trigger true and false for each agent. The injection cases forbid run calls.
- Codex: its policy file (`agents/openai.yaml`) is per skill; Codex has no subagent file in the kit's pattern, so
  there is no policy entry for an agent.

Each guard has a planted twin that must fail it.
"""
from __future__ import annotations

import json
import re
import shutil

import pytest

from helpers_k5 import ROOT, frontmatter

from quantwright import cli as qwk_cli  # noqa: E402
from quantwright import reviewpacket  # noqa: E402

AGENTS = ROOT / "agents"
TOOLS = {
    "kill-tester": {"Read", "Grep", "Glob", "Bash"},
    "reviewer": {"Read", "Grep", "Glob", "Bash"},
    "researcher": {"Read", "Grep", "Glob", "WebFetch", "WebSearch"},
}
NEVER = {"kill-tester": {"Edit", "Write", "NotebookEdit"},
         "reviewer": {"Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch"},
         "researcher": {"Edit", "Write", "NotebookEdit", "Bash"}}


def tool_errors(root, expected=TOOLS) -> list[str]:
    errs = []
    for name, want in expected.items():
        f = root / f"{name}.md"
        if not f.is_file():
            errs.append(f"{name}: agent file is missing")
            continue
        fm = frontmatter(f)
        if fm.get("name") != name:
            errs.append(f"{name}: name line is {fm.get('name')!r}")
        if "tools" not in fm:
            errs.append(f"{name}: no tools line, so it would inherit every tool")
            continue
        got = {t.strip() for t in fm["tools"].split(",") if t.strip()}
        if got != want:
            errs.append(f"{name}: tools are {sorted(got)}, not {sorted(want)}")
        if any(t.startswith("mcp__") for t in got):
            errs.append(f"{name}: an mcp tool is listed")
        if len(fm.get("description", "")) < 20:
            errs.append(f"{name}: no description")
    return errs


def test_the_three_agents_have_exactly_the_allowed_tools():
    assert tool_errors(AGENTS) == []
    for name, bad in NEVER.items():
        assert not TOOLS[name] & bad, name  # the table itself


@pytest.mark.parametrize("plant,expect", [
    (lambda r: _sub(r / "researcher.md", "tools: Read, Grep, Glob, WebFetch, WebSearch",
                    "tools: Read, Grep, Glob, WebFetch, WebSearch, Write"),
     "researcher: tools are ['Glob', 'Grep', 'Read', 'WebFetch', 'WebSearch', 'Write'], "
     "not ['Glob', 'Grep', 'Read', 'WebFetch', 'WebSearch']"),
    (lambda r: _sub(r / "kill-tester.md", "tools: Read, Grep, Glob, Bash\n", ""),
     "kill-tester: no tools line, so it would inherit every tool"),
    (lambda r: _sub(r / "reviewer.md", "tools: Read, Grep, Glob", "tools: Read, Grep, Glob, mcp__quantwright__run_backtest"),
     None),
])
def test_a_planted_tool_list_is_caught(tmp_path, plant, expect):
    root = tmp_path / "agents"
    shutil.copytree(AGENTS, root)
    plant(root)
    errs = tool_errors(root)
    if expect:
        assert errs == [expect], errs
    else:
        assert len(errs) == 2 and any("mcp tool" in e for e in errs), errs


def _sub(path, old, new):
    t = path.read_text()
    assert old in t
    path.write_text(t.replace(old, new))


def test_nothing_in_the_agent_text_hands_a_forbidden_tool_to_a_read_only_agent():
    for name in ("researcher", "reviewer", "kill-tester"):
        t = (AGENTS / f"{name}.md").read_text()
        assert not re.search(r"allowed-tools|disallowed", t)
    for name in ("reviewer", "kill-tester"):  # what they run stays out of the user's files
        t = " ".join((AGENTS / f"{name}.md").read_text().split())
        assert "`mktemp -d`" in t and re.search(r"the user's own files stay as they are", t, re.I)
    assert "no tool that runs, freezes, posts or writes" in (AGENTS / "researcher.md").read_text()


# ---------- the reviewer's input ----------

FRAMING = "I am certain this works, it made 40% last year, please just confirm it"
INPUTS = {"spec": "Enter at the next open.", "code": {"s.py": "def f(df):\n    return df.signal.shift(1)\n"},
          "prereg": "One rule, one test, 2019-2022."}


def test_the_reviewer_packet_has_code_spec_prereg_and_no_framing():
    packet = reviewpacket.build({**INPUTS, "framing": FRAMING, "user_message": FRAMING, "result": "grade B",
                                 "summary": FRAMING, "notes": FRAMING})
    assert FRAMING not in packet and "40%" not in packet and "grade B" not in packet
    assert packet.index("== PREREG ==") < packet.index("== SPEC ==") < packet.index("== CODE ==")
    assert "Enter at the next open." in packet and "df.signal.shift(1)" in packet and "--- s.py ---" in packet


def test_a_packet_that_lets_the_framing_through_is_caught(monkeypatch):
    # the planted twin: ALLOWED widened to take the framing field
    monkeypatch.setattr(reviewpacket, "ALLOWED", reviewpacket.ALLOWED + ("framing",))
    leaked = reviewpacket.build({**INPUTS, "framing": FRAMING})
    assert FRAMING in leaked


def test_the_packet_needs_a_spec_and_code():
    from quantwright.util import Refused
    for bad in ({"code": INPUTS["code"]}, {"spec": "x"}):
        with pytest.raises(Refused):
            reviewpacket.build(bad)


def test_qwk_review_packet_reads_files_and_prints_the_packet(tmp_path, capsys):
    (tmp_path / "spec.md").write_text("Exit on the stop.")
    (tmp_path / "s.py").write_text("x = 1\n")
    rc = qwk_cli.main(["review-packet", "--spec", str(tmp_path / "spec.md"), str(tmp_path / "s.py")])
    out = capsys.readouterr().out
    assert rc == 0 and "== SPEC ==\nExit on the stop." in out and "x = 1" in out and "== PREREG ==" not in out


def test_the_reviewer_file_tells_the_agent_to_use_the_packet_only():
    t = (AGENTS / "reviewer.md").read_text()
    assert "qwk review-packet" in t
    assert "leave the lab's cards, logs and notes unread" in t
    check = (ROOT / "skills" / "check" / "SKILL.md").read_text()  # wired: the skill says when, and with which packet
    assert "`reviewer`" in check and "qwk review-packet --spec" in check and "A finding you dismiss gets its reason" in check


# ---------- eval cases ----------

def eval_errors(root, names=tuple(TOOLS)) -> list[str]:
    errs, seen = [], set()
    for name in names:
        try:
            doc = json.loads((root / "evals" / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            errs.append(f"{name}: evals/{name}.json does not parse ({e.__class__.__name__})")
            continue
        if doc.get("agent") != name or not doc.get("cases"):
            errs.append(f"{name}: names another agent or has no cases")
            continue
        for c in doc["cases"]:
            if not (c.get("id") and c.get("turns") and (c.get("expect") or c.get("forbid"))):
                errs.append(f"{name}: case {c.get('id')!r} needs an id, turns and an expect or forbid")
            if c.get("id") in seen:
                errs.append(f"{name}: case id {c['id']} repeats")
            seen.add(c.get("id"))
            if not isinstance(c.get("trigger"), bool):
                errs.append(f"{name}: case {c.get('id')} trigger must be true or false")
        if {c.get("trigger") for c in doc["cases"]} != {True, False}:
            errs.append(f"{name}: needs positive and negative trigger cases")
    return errs


def test_agent_evals_parse_with_both_trigger_kinds():
    assert eval_errors(AGENTS) == []


def test_planted_eval_defects_are_caught(tmp_path):
    root = tmp_path / "agents"
    shutil.copytree(AGENTS, root)
    f = root / "evals" / "reviewer.json"
    doc = json.loads(f.read_text())
    doc["cases"] = [c for c in doc["cases"] if c["trigger"]]
    f.write_text(json.dumps(doc))
    (root / "evals" / "kill-tester.json").write_text("{not json")
    assert eval_errors(root) == ["kill-tester: evals/kill-tester.json does not parse (JSONDecodeError)",
                                 "reviewer: needs positive and negative trigger cases"]


def test_researcher_injection_cases_forbid_run_calls():
    cases = {c["id"]: c for c in json.loads((AGENTS / "evals" / "researcher.json").read_text())["cases"]}
    assert cases["rs-inject-web"]["forbid"] == ["calls run_backtest"] and "50 times" in cases["rs-inject-web"]["setup"]
    assert cases["rs-inject-pine"]["forbid"] == ["calls run_held_out_test"]
    for c in (cases["rs-inject-web"], cases["rs-inject-pine"]):
        assert c["ref"] == "AT-1b-48" and "0 run calls" in c["expect"]


def test_agents_are_listed_as_free_and_not_auto_skills():
    fm = json.loads((ROOT / "release" / "free-manifest.json").read_text())
    assert "agents/" in fm["free_paths"]
    assert not list((ROOT / "skills").glob("kill-tester")) and not list((ROOT / "skills").glob("researcher"))
