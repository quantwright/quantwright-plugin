# SPDX-License-Identifier: MIT
"""The core-only plugin: skills and the keyless connector, for claude.ai and Cowork.

No hooks, no `qwk`, no language server, no Python. Its manifest is release/core-only-plugin.json and
becomes `.claude-plugin/plugin.json` inside the zip. Same deterministic zip as build_bundle.py.
Usage: python packaging/build_core.py dist/extra/quantwright-core.zip
"""
from __future__ import annotations

import hashlib
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "release" / "core-only-plugin.json"
EXTRA = ("LICENSE", "README.md", "THIRD-PARTY-NOTICES.md", "TRADEMARKS.md")


def core_files(root: Path = ROOT) -> dict[str, Path]:
    """Archive path -> source file."""
    out = {".claude-plugin/plugin.json": root / "release" / "core-only-plugin.json"}
    for p in sorted((root / "skills").rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc":
            out[p.relative_to(root).as_posix()] = p
    for name in EXTRA:
        if (root / name).is_file():
            out[name] = root / name
    return out


def build(dest: Path, root: Path = ROOT) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for name, src in sorted(core_files(root).items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            z.writestr(info, src.read_bytes())
    return hashlib.sha256(dest.read_bytes()).hexdigest()


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
