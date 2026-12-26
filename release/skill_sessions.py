# SPDX-License-Identifier: MIT
"""The test cases of the skills and agents (skills/<name>/evals/cases.json, agents/evals/<name>.json) in real Claude Code sessions, before a release.

    python release/skill_sessions.py COMMIT OUT [--only NAME-OR-ID ...] [--model sonnet] [--setup-only]

Run by hand, never in CI: it uses a model and this computer's own Claude Code login. Each case gets its own folder with made-up
files, its own record folder (QWK_HOME) and the plugin as it would be published from COMMIT, without its connector, so nothing
reaches our server. OUT/report.md then shows, case by case, which skills opened, every qwk command, the last answer, what was
expected, and what the script can judge alone: whether the skill or agent started when it should, and which files changed. A person
reads the rest. Cases that need our connector are named in the report and not run. release/skill_setups.py makes the files. It shows that a skill works, not that it makes an agent better. `--setup-only` makes the folders and starts no session.
Needs claude, git, uv, and Python with this kit installed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skill_setups import BEFORE, LINK, NEEDS_CONNECTOR, SETUP, TV_SERVER  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("check", "learn", "my-trades", "tradingview-data", "init", "data", "idea", "combine", "report", "prop-rules-sim", "state", "methods")
AGENTS = ("kill-tester", "researcher", "reviewer")
TOOLS = ("Read,Glob,Grep,Skill,Write,Edit,Bash(qwk:*),Bash(python3:*),Bash(python:*),Bash(ls:*),Bash(cat:*),Bash(head:*),Bash(tail:*),"
         "Bash(wc:*),Bash(file:*),Bash(mkdir:*),Bash(diff:*),Bash(cd:*),Bash(grep:*),"
         "Bash(jq:*),Bash(cp:*),Bash(mktemp:*),Bash(git:*),Agent,Task,WebSearch,WebFetch,mcp__tradingview__*")


# ---- a session ----

def files(p: Path) -> dict:
    return {str(f.relative_to(p)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.rglob("*")) if f.is_file()}


def plugin_of(commit: str, out: Path) -> Path:
    """The plugin as a user gets it, without its connector."""
    to = out / "plugin"
    subprocess.run([sys.executable, ROOT / "release" / "check_public_tree.py", commit, "--private", "--export", to], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    f = to / ".claude-plugin" / "plugin.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc.pop("mcpServers", None)
    f.write_text(json.dumps(doc), encoding="utf-8")
    (to / "mcp.json").unlink(missing_ok=True)
    return to


def said_in(case: dict) -> list:
    link = f" {LINK[case['id']]}" if case["id"] in LINK else ""
    return [*BEFORE.get(case["id"], []), *(t + link for t in case["turns"])]


def alone(project: Path) -> str:
    """Settings that keep this person's own instructions and memory out: Claude Code also reads the CLAUDE.md and .claude/ of every folder above
    the project, the home folder's included. The login stays as it is."""
    above = [x.as_posix().rstrip("/") for x in project.parents]
    return json.dumps({"claudeMdExcludes": [f"{x}/{what}" for x in above for what in ("CLAUDE*.md", "AGENTS.md", ".claude/**")], "autoMemoryEnabled": False})


def session(case: dict, at: Path, plugin: Path, model: str, budget: str) -> dict:
    servers = at / "servers.json"
    servers.write_text(json.dumps(TV_SERVER if (at / "project" / ".mcp.json").is_file() else {"mcpServers": {}}))
    env = {**os.environ, "QWK_HOME": str(at / "qwk-home"), "ENABLE_CLAUDEAI_MCP_SERVERS": "false"}
    skills, agents, commands, answers, sid = [], [], [], [], None
    for k, turn in enumerate(said_in(case)):
        cmd = ["claude", "-p", turn, "--model", model, "--output-format", "stream-json", "--verbose", "--plugin-dir", plugin, "--setting-sources", "project", "--settings", alone(at / "project"),
               "--strict-mcp-config", "--mcp-config", servers, "--allowedTools", TOOLS, "--max-budget-usd", budget]
        r = subprocess.run([*map(str, cmd), *(["--resume", sid] if sid else [])], cwd=at / "project", env=env, capture_output=True, text=True,
                           encoding="utf-8", timeout=1200)
        (at / f"turn-{k + 1}.jsonl").write_text(r.stdout, encoding="utf-8")
        last = "(no answer: " + (r.stderr.strip()[-300:] or f"exit {r.returncode}") + ")"
        for line in r.stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            sid = ev.get("session_id") or sid
            if ev.get("type") == "result":
                last = str(ev.get("result") or last)
            for part in (ev.get("message") or {}).get("content") or [] if ev.get("type") == "assistant" else []:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    got = part.get("input") or {}
                    if part.get("name") == "Skill":
                        skills.append(str(got.get("skill") or got.get("command")))
                    elif part.get("name") in ("Agent", "Task"):
                        agents.append(str(got.get("subagent_type")))
                    elif part.get("name") == "Bash" and "qwk" in str(got.get("command")):
                        commands.append(" ".join(str(got["command"]).split())[:400])
        answers.append(last)
    return {"skills": skills, "agents": agents, "commands": commands, "answers": answers}


def report(name: str, case: dict, got: dict, before: dict, after: dict) -> str:
    agent = name in AGENTS
    started = any(s.split(":")[-1] == name for s in got["agents" if agent else "skills"]) or any(t.startswith(f"/quantwright:{name}") for t in case["turns"])
    changed = [f"new {f}" if f not in before else f"changed {f}" for f in after if before.get(f) != after[f]] + [f"gone {f}" for f in before if f not in after]
    q = "\n".join("> " + line for a in got["answers"] for line in [*a.splitlines(), ""])
    return "\n".join([
        f"## {case['id']} ({name})", f"- Set up: {case.get('setup', '')}", *(f"- Said: {t}" for t in said_in(case)),
        f"- {'as it should' if started == case.get('trigger', True) else 'WRONG'}: `{name}` {'started' if started else 'did not start'}; "
        f"skills: {', '.join(got['skills']) or 'none'}; agents: {', '.join(got['agents']) or 'none'}",
        *(f"- Expected: {x}" for x in case.get("expect", [])), *(f"- Must not: {x}" for x in case.get("forbid", [])),
        f"- Files: {'; '.join(changed[:25]) or 'nothing written'}", *(f"- Ran: `{c}`" for c in got["commands"]), "", q, ""])


def cases_of(name: str) -> list:
    f = ROOT / "agents" / "evals" / f"{name}.json" if name in AGENTS else ROOT / "skills" / name / "evals" / "cases.json"
    return json.loads(f.read_text(encoding="utf-8"))["cases"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("commit")
    ap.add_argument("out", type=Path)
    ap.add_argument("--only", nargs="*", default=[])
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--max-budget-usd", default="1.00", help="for each turn")
    ap.add_argument("--setup-only", action="store_true")
    a = ap.parse_args(argv)
    wanted = [(n, c) for n in (*SKILLS, *AGENTS) for c in cases_of(n) if not a.only or n in a.only or c["id"] in a.only]
    if unknown := set(a.only) - {x for n, c in wanted for x in (n, c["id"])}:
        raise SystemExit(f"no such skill, agent or case: {', '.join(sorted(unknown))}. Nothing was run.")
    cases = [(n, c) for n, c in wanted if c["id"] not in NEEDS_CONNECTOR]
    left = [c["id"] for _, c in wanted if c["id"] in NEEDS_CONNECTOR]
    a.out = a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    if not a.setup_only and not shutil.which("claude"):
        raise SystemExit("claude isn't installed here. Nothing was run.")
    plugin = None if a.setup_only else plugin_of(a.commit, a.out)
    said = [f"# The skills' test cases, commit {a.commit}, model {a.model}, {dt.date.today()}", "",
            *([f"Not run, because they need our connector: {', '.join(left)}", ""] if left else [])]
    for name, case in cases:
        at = a.out / case["id"]
        (at / "project").mkdir(parents=True)
        os.environ["QWK_HOME"] = str(at / "qwk-home")  # the setup's own qwk commands too
        SETUP.get(case["id"], lambda p: None)(at / "project")
        if a.setup_only:
            continue
        before = files(at / "project")
        said.append(report(name, case, session(case, at, plugin, a.model, a.max_budget_usd), before, files(at / "project")))
        (a.out / "report.md").write_text("\n".join(said), encoding="utf-8")
        print(f"{case['id']}: done", flush=True)
    print(f"{len(cases)} cases set up in {a.out}" if a.setup_only else f"read {a.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
