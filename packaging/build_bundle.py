# SPDX-License-Identifier: MIT
"""Build the plugin bundle zip (the free kit only) and print its sha256.

Packaging, release tooling, CI files and tests are not part of the bundle. The bundle is
what gets a GitHub artifact attestation. Deterministic: sorted names, fixed times.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

EXCLUDE_DIRS = {".git", ".github", "packaging", "release", "tests", "dist", "__pycache__", ".pytest_cache",
                "lockbox"}  # the user-run admin-policy script is in no plugin folder
EXCLUDE_SUFFIXES = {".pyc"}
EXCLUDE_NAMES = {".gitignore", ".DS_Store"}  # repository housekeeping, not user files
# A skill's or an agent's evals/ (eval cases, record.lock) are the kit's own test material, read by tests and the
# release checks only.
EVALS_UNDER = ("skills", "agents")
# The Codex directory package carries no lifecycle hooks (OpenAI's submission guide): no hooks/ folder
# (Codex would find hooks/hooks.json at its default path) and no `hooks` key. Hooks on Codex come only from
# `qwk lab codex-hook install`.
CODEX_EXCLUDE = ("hooks/",)
CODEX_MANIFEST = ".codex-plugin/plugin.json"


def allowed(rel: str, free_paths: list[str]) -> bool:
    """A file ships only if release/free-manifest.json lists it (a file, or a folder ending in '/')."""
    return any(rel == a or (a.endswith("/") and rel.startswith(a)) for a in free_paths)


def bundle_files(root: Path) -> list[Path]:
    free = json.loads((root / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or rel.parts[0] in EXCLUDE_DIRS or p.suffix in EXCLUDE_SUFFIXES or p.name in EXCLUDE_NAMES:
            continue
        if any(part in EXCLUDE_DIRS for part in rel.parts) or not allowed(rel.as_posix(), free):
            continue
        if rel.parts[0] in EVALS_UNDER and "evals" in rel.parts[1:-1]:
            continue
        out.append(p)
    return out


def build(root: Path, dest: Path, host: str = "claude") -> str:
    """The bundle; `host="codex"`: the Codex directory package (no hooks/, no `hooks` key in its manifest)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in bundle_files(root):
            rel = p.relative_to(root).as_posix()
            data = p.read_bytes()
            if host == "codex" and rel.startswith(CODEX_EXCLUDE):
                continue
            if host == "codex" and rel == CODEX_MANIFEST:
                manifest = json.loads(data)
                manifest.pop("hooks", None)
                data = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return hashlib.sha256(dest.read_bytes()).hexdigest()


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    args = [a for a in sys.argv[1:] if a != "--codex"]
    host = "codex" if "--codex" in sys.argv[1:] else "claude"
    name = "quantwright-codex-plugin.zip" if host == "codex" else "quantwright-plugin.zip"
    dest = Path(args[0] if args else root / "dist" / name)
    print(build(root, dest, host), dest)
