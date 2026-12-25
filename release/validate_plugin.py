# SPDX-License-Identifier: MIT
"""`validate --strict` for the kit's plugin folders, offline.

Checks both manifests, the hooks file, every skill's front matter and the core-only file list.
It does not replace `claude plugin validate --strict`; CI runs that too when the claude CLI is there.
Usage: python release/validate_plugin.py --strict   (exit 0 clean, 1 findings)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))
sys.path.insert(0, str(ROOT / "tests"))

AUTO_MAX, DESC_MAX = 17, 300  # every skill but init (12 and five old names); tests/kb holds the descriptions' total


def _front(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}
    return {k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in m.group(1).splitlines()) if _}


def skill_errors(root: Path) -> list[str]:
    errs, auto = [], 0
    for d in sorted(p for p in (root / "skills").iterdir() if p.is_dir()):
        f = d / "SKILL.md"
        if not f.is_file():
            errs.append(f"skills/{d.name}: no SKILL.md")
            continue
        fm = _front(f.read_text(encoding="utf-8"))
        if fm.get("name") != d.name:
            errs.append(f"skills/{d.name}: name must equal the folder name")
        desc = fm.get("description", "")
        if not desc:
            errs.append(f"skills/{d.name}: no description")
        elif len(desc) > DESC_MAX:
            errs.append(f"skills/{d.name}: description over {DESC_MAX} characters")
        if fm.get("disable-model-invocation") != "true":
            auto += 1
    if auto > AUTO_MAX:
        errs.append(f"{auto} auto skills; at most {AUTO_MAX}")
    return errs


def core_errors(root: Path) -> list[str]:
    from build_core import core_files
    m = json.loads((root / "release" / "core-only-plugin.json").read_text(encoding="utf-8"))
    errs = [f"core manifest holds {k}" for k in ("hooks", "lspServers", "commands", "agents") if k in m]
    if "quantwright" not in m.get("mcpServers", {}):
        errs.append("core manifest has no connector")
    if re.search(r"Authorization|\bBearer\b|\bqwk\b", json.dumps(m)):
        errs.append("core manifest carries a header or a qwk call")
    for name in core_files(root):
        if not (name == ".claude-plugin/plugin.json" or name.startswith("skills/") or name in
                ("LICENSE", "README.md", "THIRD-PARTY-NOTICES.md", "TRADEMARKS.md")):
            errs.append(f"core bundle lists {name}")
    return errs


def errors(root: Path = ROOT) -> list[str]:
    from helpers import guard_hook_errors, manifest_errors
    out = [f"plugin.json: {e}" for e in manifest_errors(json.loads((root / ".claude-plugin/plugin.json").read_text("utf-8")))]
    out += [f"hooks.json: {e}" for e in guard_hook_errors(json.loads((root / "hooks/hooks.json").read_text("utf-8")))]
    pm = json.loads((root / ".claude-plugin/plugin.json").read_text("utf-8"))
    for name, srv in pm.get("lspServers", {}).items():
        rel = next((a.replace("${CLAUDE_PLUGIN_ROOT}/", "") for a in srv.get("args", []) if a.startswith("${CLAUDE_PLUGIN_ROOT}/")), None)
        if not rel or not (root / rel).is_file():
            out.append(f"lspServers.{name}: its script is missing")
    return out + skill_errors(root) + core_errors(root)


if __name__ == "__main__":
    if "--strict" not in sys.argv[1:]:
        print("Usage: python release/validate_plugin.py --strict")
        sys.exit(2)
    errs = errors()
    print("\n".join(errs) or "plugin folders ok")
    sys.exit(1 if errs else 0)
