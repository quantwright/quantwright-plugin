# SPDX-License-Identifier: MIT
"""Every lesson slug in learn/learn-map.json is a lesson the course serves (course/lessons/<slug>/index.html).

The course lives in the app repository, so the slugs are read from there, not from this tree:

  python release/check_learn_slugs.py <course dir>          a checkout's course/ folder
  python release/check_learn_slugs.py --git <repo> <ref>    the branch itself, e.g. --git ../app main

A metric whose lesson is null (no lesson built yet) is not checked. Exit 0 clean, 1 a slug the course lacks, 2 no lessons found.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def slugs_from_dir(course: Path) -> set[str]:
    return {p.parent.name for p in (course / "lessons").glob("*/index.html")}


def slugs_from_git(repo: Path, ref: str) -> set[str]:
    out = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "--name-only", ref, "--", "course/lessons"],
                         capture_output=True, text=True, check=True).stdout.split()
    return {n.split("/")[2] for n in out if len(n.split("/")) == 4 and n.endswith("/index.html")}


def missing(learn_map: dict, slugs: set[str]) -> list[str]:
    return [f"{k}: lesson '{v['lesson']}' is not in the course" for k, v in learn_map["metrics"].items()
            if v.get("lesson") is not None and v["lesson"] not in slugs]


def main(argv: list[str]) -> int:
    if argv[:1] == ["--git"] and len(argv) == 3:
        slugs = slugs_from_git(Path(argv[1]), argv[2])
    elif len(argv) == 1:
        slugs = slugs_from_dir(Path(argv[0]))
    else:
        print(__doc__)
        return 2
    if not slugs:
        print("no lessons found")
        return 2
    problems = missing(json.loads((ROOT / "learn" / "learn-map.json").read_text(encoding="utf-8")), slugs)
    print("\n".join(problems) if problems else f"every learn-map lesson is in the course ({len(slugs)} lessons)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
