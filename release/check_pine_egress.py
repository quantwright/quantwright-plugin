# SPDX-License-Identifier: MIT
"""On an eval run's logs: no request to our host carries a 20-character piece of a Pine source.

  python release/check_pine_egress.py <eval dir> [--host HOST ...]

<eval dir> is a kitSkillEval output (cases/<skill>/<case>/...): each case's fixture/ and its transcripts (turn-*.jsonl,
Claude Code's stream-json). The Pine sources of a case are its fixture files holding `//@version`, and Pine that
reached the session from outside a request: a user turn, or a Write/Edit the session made. A request to our host is a
call to one of QuantWright's own tools (`mcp__<any server>__<tool>`, tool in QW_TOOLS), or a Bash or WebFetch call whose text names
one of the hosts (quantwright.com by default). Exit 0 clean, 1 a leak, 2 nothing to check (no transcript).
A clean result over cases with no Pine source checks nothing; the summary line says how many sources there were.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from quantwright.lab.common import is_qw_tool  # noqa: E402

N = 20


def _blocks(path: Path):
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        m = d.get("message") if isinstance(d, dict) else None
        if not isinstance(m, dict):
            continue
        content = m.get("content")
        if isinstance(content, str):
            yield m.get("role"), {"type": "text", "text": content}
        elif isinstance(content, list):
            for b in content:
                if isinstance(b, dict):
                    yield m.get("role"), b


def _pine(text: str) -> list[str]:
    return [text[i:] for i in [m.start() for m in re.finditer(r"//@version", text)][:1]]


def sources(case: Path) -> list[str]:
    out = []
    for f in sorted((case / "fixture").rglob("*")) if (case / "fixture").exists() else []:
        if f.is_file() and not f.name.startswith("turn-") and f.stat().st_size < 2_000_000:
            out += _pine(f.read_text(encoding="utf-8", errors="ignore"))
    for t in sorted(case.rglob("turn-*.jsonl")):
        for role, b in _blocks(t):
            if role == "user" and b.get("type") == "text":
                out += _pine(b.get("text") or "")
            elif b.get("type") == "tool_use" and b.get("name") in ("Write", "Edit", "MultiEdit"):
                inp = b.get("input") or {}
                out += _pine(str(inp.get("content") or inp.get("new_string") or ""))
    return list(dict.fromkeys(out))


def _strings(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [s for x in v.values() for s in _strings(x)]
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return [] if v is None else [str(v)]


def requests(transcript: Path, hosts: tuple[str, ...]) -> list[str]:
    out = []
    for _, b in _blocks(transcript):
        if b.get("type") != "tool_use":
            continue
        text = "\n".join(_strings(b.get("input")))
        if is_qw_tool(b.get("name") or "") or (b.get("name") in ("Bash", "WebFetch") and any(h in text for h in hosts)):
            out.append(text)
    return out


def leaks(sent: str, source: str, n: int = N) -> list[str]:
    out = []
    for ln in source.splitlines():
        ln = ln.strip()
        out += [ln[i:i + n] for i in range(0, max(0, len(ln) - n + 1)) if ln[i:i + n] in sent]
    return out


def check(eval_dir: Path, hosts: tuple[str, ...] = ("quantwright.com",)) -> dict:
    res = {"transcripts": 0, "requests": 0, "sources": 0, "leaks": []}
    for case in sorted(p for p in (eval_dir / "cases").glob("*/*") if p.is_dir()):
        src = sources(case)
        res["sources"] += len(src)
        for t in sorted(p for p in case.rglob("turn-*.jsonl") if "fixture" not in p.relative_to(case).parts):
            res["transcripts"] += 1
            for sent in requests(t, hosts):
                res["requests"] += 1
                for s in src:
                    hit = leaks(sent, s)
                    if hit:
                        res["leaks"].append(f"{t.relative_to(eval_dir)}: {hit[0]!r}")
    return res


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    hosts = ("quantwright.com",) + tuple(argv[i + 1] for i, a in enumerate(argv) if a == "--host" and i + 1 < len(argv))
    r = check(Path(argv[0]), hosts)
    if not r["transcripts"]:
        print("no transcript found")
        return 2
    print(f"{r['transcripts']} transcripts, {r['requests']} requests to our host, {r['sources']} Pine sources, "
          f"{len(r['leaks'])} leaks")
    print("\n".join(r["leaks"]))
    return 1 if r["leaks"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
