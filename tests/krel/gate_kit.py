# SPDX-License-Identifier: MIT
"""A small kit in its own git repository, and evidence that passes every gate on it. The gate tests start from here and
break one thing. No test touches the real release/evidence."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path

from release import check_gates

ROOT = Path(__file__).resolve().parents[2]
MADE = "2026-12-20"
FILES = ("skills/a/SKILL.md", "agents/a.md", "hooks/hooks.json", "output-styles/a.md", "templates/lab/LAB.md",
         "templates/codex/hooks.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json", "mcp.json",
         "quantwright/hookgate.py", "quantwright/lab/hooks.py", "README.md")


def git(root: Path, *args: str, day: str = MADE) -> str:
    env = {**os.environ, "GIT_COMMITTER_DATE": f"{day}T12:00:00+00:00", "GIT_AUTHOR_DATE": f"{day}T12:00:00+00:00",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], env=env,
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(root: Path, day: str = MADE) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "kit", day=day)
    return git(root, "rev-parse", "HEAD")


def make_kit(root: Path, day: str = MADE) -> Path:
    for f in FILES:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(f"{f}\n")
    for f in (check_gates.LENS_FILE, "release/leave-out.json"):
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, root / f)
    git(root, "init", "-q")
    commit(root, day)
    return root


def good(root: Path, gate: str, kit: check_gates.Kit | None = None) -> str:
    """Evidence that passes `gate` on this kit, dated the day after it was made."""
    kit = kit or check_gates.Kit(root)
    if gate == "lens_verified":
        import hashlib
        sha = hashlib.sha256((root / check_gates.LENS_FILE).read_bytes()).hexdigest()
        return json.dumps({"file": check_gates.LENS_FILE, "file_sha256": sha, "kit_sha": kit.commit[:7], "result": "compiled",
                           "errors": 0, "table_drawn": True, "checked_on": "2026-12-21"})
    if gate == "ledger_7_days":
        today = dt.date.today()  # the week before today: the record's age counts
        days = [{"day": str(today - dt.timedelta(days=8 - i)), "qualifies": True} for i in range(7)]
        return json.dumps({"qualified": True, "prod_sha": "a" * 40, "fetched_at": f"{today}T09:00:00Z", "window_days": days})
    text = check_gates.template(gate, kit).replace("pending", "pass").replace(f"date: {dt.date.today()}", "date: 2026-12-21")
    return f"# {gate}\n\n{text}\n\n| Leg | Outcome |\n|---|---|\n| one | pass |\n"


def write_all_good(root: Path, evidence: Path) -> Path:
    evidence.mkdir(parents=True, exist_ok=True)
    kit = check_gates.Kit(root)
    for gate, name in check_gates.GATES.items():
        (evidence / name).write_text(good(root, gate, kit), encoding="utf-8")
    return evidence
