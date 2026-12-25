# SPDX-License-Identifier: MIT
"""Where the kit's non-Python folders (templates/, learn/, pine/, vectors/) are.

In an installed wheel `setup.py` copies them into `quantwright/_kit/`; that folder wins whenever it has them, so a stray
`templates/` that another package left in site-packages can never be taken for the kit's. From a checkout or the plugin
folder they sit next to `quantwright/`, and that is used only if the folder above names this project in its pyproject.toml.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

FOLDERS = ("templates", "learn", "pine", "vectors")
_PKG = Path(__file__).resolve().parent


def _is_our_checkout(root: Path) -> bool:
    try:
        name = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("project", {}).get("name")
    except (OSError, ValueError):
        return False
    return name == "quantwright" and (root / "templates").is_dir()


def find_kit_root(pkg: Path = _PKG) -> Path:
    if (pkg / "_kit" / "templates").is_dir():
        return pkg / "_kit"
    if _is_our_checkout(pkg.parent):
        return pkg.parent
    return pkg / "_kit"  # neither: nothing is read from a folder that is not ours


KIT_ROOT = find_kit_root()
