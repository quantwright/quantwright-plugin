# SPDX-License-Identifier: MIT
"""`qwk path <resource>`: the absolute path of one of the kit's files, from the installed package.

Skills name `$(qwk path templates/lab)` instead of `${CLAUDE_PLUGIN_ROOT}/templates/lab`, because only Claude Code puts the
plugin folder into a skill's text; Codex expands that variable in hooks, never in a skill. The files are the kit's own
(kitroot.KIT_ROOT: quantwright/_kit/ in a wheel, the checkout otherwise). `pythonpath` is the folder that holds the
`quantwright` package, for the lab cases' `PYTHONPATH`."""
from __future__ import annotations

from pathlib import Path

from .kitroot import KIT_ROOT
from .util import Refused

# The kit's resources a skill opens, each a folder or a file under the kit root; a path below one of them is accepted too.
RESOURCES = ("templates", "learn", "agency", "data-adapter", "combine", "recipes", "debrief", "pitfalls",
             "ARTIFACT-STYLE.md")
PYTHONPATH = "pythonpath"
CONTRACT = "quantwright/DATA-CONTRACT.md"  # it ships inside the package, so it is found there, not under the kit root


def resolve(name: str, root: Path = KIT_ROOT) -> Path:
    if name == PYTHONPATH:  # the import root the running quantwright came from; nothing is read there
        import importlib.util
        return Path(importlib.util.find_spec("quantwright").submodule_search_locations[0]).resolve().parent
    if name == CONTRACT:
        return Path(__file__).resolve().with_name("DATA-CONTRACT.md")
    rel = Path(name.strip().strip("/"))
    if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] not in RESOURCES:
        raise Refused(f"qwk path knows {', '.join(RESOURCES)}, {CONTRACT} and {PYTHONPATH} (or a path below one of them), "
                      f"not {name!r}. Nothing was printed.")
    p = (root / rel).resolve()
    if not p.exists():
        raise Refused(f"The kit has no {rel.as_posix()} here ({root}). Reinstall the kit. Nothing was printed.")
    return p
