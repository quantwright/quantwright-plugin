# SPDX-License-Identifier: MIT
"""Path checks. Static, standard library only, run against a kit tree (default: this one).

N0.1  a path a SKILL.md tells the agent to write is one the code owns (`.quant/lab.toml`, not a bare `lab.toml`).
N0.2  no package code reads repo files relative to `__file__` (a `parents[k]` or `.parent` chain that leaves `quantwright/`),
      except a listed use that is guarded where it reads.
N0.3  an install line the launcher prints agrees with the README: it is in the README, and if the README says the
      package is not published, the launcher line says so too.

Usage: python release/check_kit_paths.py [KIT_ROOT]   (exit 1 and one line per problem)
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# N0.2: file -> text that must be in the file for its one repo-relative default to be safe (it reads only behind this guard).
GUARDED = {"quantwright/lab/plugin_venv.py": "if toml.is_file():"}
INSTALL = re.compile(r"`((?:uv tool|pipx) install quantwright)`")
UNPUBLISHED = re.compile(r"not (?:yet )?(?:been )?published|once (?:it is|published)", re.I)


def _lab_paths(root: Path) -> set[str]:
    """The `.quant/...` paths the code names in quantwright/lab/common.py (`Path(".quant") / "lab.toml"` and the like)."""
    text = (root / "quantwright" / "lab" / "common.py").read_text(encoding="utf-8")
    found = set()
    for m in re.finditer(r'Path\("\.quant"\)((?:\s*/\s*"[^"]+")+)', text):
        found.add(".quant/" + "/".join(re.findall(r'"([^"]+)"', m.group(1))))
    return found


def check_skill_paths(root: Path = ROOT) -> list[str]:
    known = _lab_paths(root)
    names = {p.rsplit("/", 1)[1] for p in known}
    out = []
    for skill in sorted((root / "skills").glob("*/SKILL.md")):
        for n, line in enumerate(skill.read_text(encoding="utf-8").splitlines(), 1):
            rel = f"{skill.relative_to(root)}:{n}"
            for target in re.findall(r"\b[Ww]rites?\s+`([^`/\s]+)`", line):  # a write target with no folder
                if target in names:
                    out.append(f"{rel}: writes bare `{target}`; the code owns it as `{next(p for p in known if p.endswith('/' + target))}`")
            for p in re.findall(r"`(\.quant/[^`\s<>*]+)`", line):
                if p.endswith("/") or p in known:
                    continue
                base = p.rsplit("/", 1)[1]
                code = [f.read_text(encoding="utf-8", errors="ignore") for f in (root / "quantwright").rglob("*.py")]
                if not (any(base in c for c in code) or list((root / "templates").rglob(base))):
                    out.append(f"{rel}: `{p}` is named nowhere in the code or templates")
    return out


def _steps(node: ast.AST) -> tuple[int, bool]:
    """(parent steps up, whether the chain starts at `__file__`) for `x.parent...` and `x.parents[k]`."""
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == "parents":
        k = node.slice.value if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int) else 0
        n, f = _steps(node.value.value)
        return n + k + 1, f
    if isinstance(node, ast.Attribute):
        n, f = _steps(node.value)
        return n + (1 if node.attr == "parent" else 0), f
    if isinstance(node, ast.Call):
        n, f = _steps(node.func)
        return n, f or any(isinstance(a, ast.Name) and a.id == "__file__" for a in node.args)
    return 0, isinstance(node, ast.Name) and node.id == "__file__"


def check_no_file_relative(root: Path = ROOT) -> list[str]:
    out = []
    pkg = root / "quantwright"
    for f in sorted(pkg.rglob("*.py")):
        rel = f.relative_to(root).as_posix()
        if "_kit" in f.relative_to(pkg).parts:
            continue
        inside = len(f.relative_to(pkg).parts) - 1  # folders between the file and quantwright/; quantwright/ is inside+1 steps up
        src = f.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.Attribute, ast.Subscript)):
                n, from_file = _steps(node)
                if from_file and n > inside + 1:
                    if GUARDED.get(rel) and GUARDED[rel] in src:
                        continue
                    out.append(f"{rel}:{node.lineno}: reaches {n - inside - 1} folder(s) above quantwright/ from __file__")
    return sorted(set(out))


def _missing(root: Path) -> str:
    for node in ast.walk(ast.parse((root / "hooks" / "qw_launch.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "MISSING" for t in node.targets):
            return ast.literal_eval(node.value)
    return ""


def check_readme_launcher(root: Path = ROOT) -> list[str]:
    readme = (root / "README.md").read_text(encoding="utf-8")
    missing = _missing(root)
    out = []
    for cmd in INSTALL.findall(missing):
        if f"`{cmd}`" not in readme:
            out.append(f"hooks/qw_launch.py MISSING gives `{cmd}`, which README.md does not")
    if INSTALL.search(missing) and UNPUBLISHED.search(readme) and not UNPUBLISHED.search(missing):
        out.append("README.md says the package is not published; hooks/qw_launch.py MISSING gives the install line without saying so")
    return out


def check_all(root: Path = ROOT) -> list[str]:
    return check_skill_paths(root) + check_no_file_relative(root) + check_readme_launcher(root)


if __name__ == "__main__":
    problems = check_all(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT)
    print("\n".join(problems) if problems else "kit paths: ok")
    sys.exit(1 if problems else 0)
