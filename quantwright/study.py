# SPDX-License-Identifier: MIT
"""`qwk study new <name>`: one study folder, `research/<name>/`, from templates/lab/study/.

It writes question.md (with the decision on pass or fail, to be filled in before the first run), kill.md,
predictions.md, STUDY.md and study.py. study.py starts with a PEP 723 block that pins the packages this qwk runs with
(numpy, pandas, scipy at their installed versions), so `uv run study.py` gets the same ones; study.json holds the
SHA-256 of that block (`env_lock_sha256`, the field `qwk commitment make` records for the environment). A file that is
already there is never overwritten.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from importlib import metadata
from pathlib import Path

from .kitroot import KIT_ROOT
from .util import Refused

FILES = ("question.md", "kill.md", "predictions.md", "STUDY.md", "study.py")
PINNED = ("numpy", "pandas", "scipy")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_BLOCK = re.compile(r"^# /// script$\n(?:^#(?: .*)?$\n)+?^# ///$", re.M)


def pins() -> dict[str, str]:
    out = {}
    for p in PINNED:
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            pass
    return out


def header_block(text: str) -> str:
    """The PEP 723 `script` block of a file, as written."""
    m = _BLOCK.search(text)
    if not m:
        raise Refused("The study script has no PEP 723 `# /// script` block. Nothing was recorded.")
    return m.group(0)


def new(name: str, lab=None, today: dt.date | None = None) -> tuple[Path, list[str], list[str]]:
    """(folder, written, kept). Never overwrites."""
    if not _NAME.match(name):
        raise Refused("A study name is letters, digits, - and _ (up to 64), starting with a letter or digit. "
                      "Nothing was written.")
    tpl = KIT_ROOT / "templates" / "lab" / "study"
    if not tpl.is_dir():
        raise Refused("The kit's templates/lab/study/ folder isn't installed. Nothing was written.")
    folder = Path(lab or ".") / "research" / name
    folder.mkdir(parents=True, exist_ok=True)
    pv = pins()
    fill = {"{name}": name, "{date}": (today or dt.date.today()).isoformat(),
            "{pins}": "\n".join(f'#   "{p}=={v}",' for p, v in pv.items())}
    written, kept = [], []
    for f in FILES:
        dest = folder / f
        if dest.exists():
            kept.append(f)
            continue
        text = (tpl / (f + ".template" if f.endswith(".py") else f)).read_text(encoding="utf-8")
        for k, v in fill.items():
            text = text.replace(k, v)
        dest.write_text(text, encoding="utf-8")
        written.append(f)
    man = folder / "study.json"
    if not man.exists():
        block = header_block((folder / "study.py").read_text(encoding="utf-8"))
        man.write_text(json.dumps({"study": name, "script": "study.py", "pins": pv,
                                   "env_lock": "the PEP 723 block of study.py",
                                   "env_lock_sha256": hashlib.sha256(block.encode("utf-8")).hexdigest()},
                                  indent=1, sort_keys=True) + "\n", encoding="utf-8")
        written.append("study.json")
    else:
        kept.append("study.json")
    return folder, written, kept
