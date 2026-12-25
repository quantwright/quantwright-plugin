# SPDX-License-Identifier: MIT
"""K-R2: the kit's static counter for what Claude Code loads at session start, pinned against a recorded measurement
(release/evidence/measure/*.json: Claude Code's own get_context_usage, 2.1.345 since 13 Dec, no model call).
Loaded set = the skills that are not `disable-model-invocation` (Claude Code leaves the others out), the agents' descriptions,
the server's tool definitions and instructions, and the hook output. A flat 3.5 bytes a token under-counted every JSON-heavy
piece by 12-15% against the measurement; 3.1 is what the measurement gives for tool JSON, skills and instructions."""
import json, math, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MEASURE = ROOT / "release" / "evidence" / "measure"
BYTES_PER_TOKEN = 3.1


def _front(p):
    m = re.split(r"^---\s*$", p.read_text(), flags=re.M)
    return m[1].strip() if len(m) > 2 else ""


def estimate(config, hook_tokens=0, root=ROOT, bytes_per_token=BYTES_PER_TOKEN):
    """config 'off' or 'alpha' -> {category: tokens}. hook_tokens: the SessionStart hook output as Claude Code wraps it."""
    tok = lambda s: math.ceil(len(s.encode("utf-8")) / bytes_per_token)
    skills = 0
    for p in sorted((root / "skills").glob("*/SKILL.md")):
        f = _front(p)
        if re.search(r"^disable-model-invocation:\s*true", f, re.M):
            continue
        skills += tok(f)
    agents = sum(tok(_front(p)) for p in sorted((root / "agents").glob("*.md")))
    spec = json.loads((MEASURE / f"tools-{config}.json").read_text())
    tools = sum(tok(json.dumps({"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]}))
                for srv in ("quantwright", "sim_stub_tv_shaped") for t in spec[srv])
    instr = tok(spec["instructions"]) if spec.get("instructions") else 0
    return {"skills": skills, "agents": agents, "tools": tools, "instructions": instr, "hooks": hook_tokens}


def measured(config, mode="nosearch"):
    """The measurement for a configuration: per category, and the net start over the bare Claude Code baseline."""
    r = json.loads((MEASURE / f"{config}-{mode}.json").read_text())
    base = json.loads((MEASURE / f"baseline-{mode}.json").read_text())
    cat = {c["name"]: c["tokens"] for c in r["categories"]}
    return {
        "skills": sum(s["tokens"] for s in r["skills"]["skillFrontmatter"] if s["source"] == "plugin"),
        "agents": cat.get("Custom agents", 0),
        "tools": sum(t["tokens"] for t in r["mcpTools"]),
        "instructions": sum(i["tokens"] for i in r["mcpInstructions"]),
        "hooks": r["messageBreakdown"]["attachmentsByType"][0]["tokens"] if r["messageBreakdown"]["attachmentsByType"] else 0,
        "net_start": r["totalTokens"] - base["totalTokens"] - cat.get("Memory files", 0),  # CLAUDE.md and LAB.md are counted apart
    }
