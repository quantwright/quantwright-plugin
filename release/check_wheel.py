# SPDX-License-Identifier: MIT
"""The published wheel must carry what the kit opens at run time.

`python -m build` builds the sdist first and the wheel from the sdist, so a file missing from the sdist is missing from the
wheel. This builds both offline (setuptools only, no isolation, no download) the same way, or checks a built pair:

  python release/check_wheel.py dist/py          check the .whl and .tar.gz in that folder (release.yml, before upload)
  python release/check_wheel.py --build [DIR]    build sdist -> wheel from a copy of this tree, then check them

Exit 0 clean, 1 findings, 2 nothing to check. The required list is read from the tree, not typed here: every file under
KIT_FOLDERS and KIT_FILES (tests and caches excepted) must sit at quantwright/_kit/<same path> in the wheel and under
the same path in the sdist; every non-.py data file under quantwright/ must be in the wheel.
A file that release/leave-out.json keeps out of the public kit must be in neither, whatever its folder or name: only the exported public tree builds a release.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitid import holds_left_out, leave_out, left_out  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KIT_FOLDERS = ("templates", "learn", "pine", "vectors", "futures",  # futures/: L3 ships it (setup.py, MANIFEST.in)
               "agency", "combine", "data-adapter", "debrief", "pitfalls", "recipes")  # `qwk path` resources
KIT_FILES = ("ARTIFACT-STYLE.md",)  # a single file `qwk path` serves
SKIP_PARTS = {"tests", "__pycache__"}
SKIP_NAMES = {".DS_Store"}
SKIP_SUFFIX = {".pyc"}


def runtime_files(root: Path) -> list[str]:
    """Posix paths, relative to root, of every file the wheel must carry from the kit folders and the package."""
    out = []
    for folder in (*KIT_FOLDERS, "quantwright"):
        for p in sorted((root / folder).rglob("*")):
            rel = p.relative_to(root)
            if not p.is_file() or SKIP_PARTS & set(rel.parts) or p.name in SKIP_NAMES or p.suffix in SKIP_SUFFIX:
                continue
            if folder == "quantwright" and "_kit" in rel.parts:
                continue
            out.append(rel.as_posix())
    return out + [f for f in KIT_FILES if (root / f).is_file()]


def missing_from_wheel(names: list[str], required: list[str]) -> list[str]:
    have = set(names)
    out = []
    for rel in required:
        want = f"quantwright/_kit/{rel}" if rel.split("/")[0] in KIT_FOLDERS or rel in KIT_FILES else rel
        if want not in have:
            out.append(want)
    return out


def missing_from_sdist(names: list[str], required: list[str]) -> list[str]:
    have = {n.split("/", 1)[1] for n in names if "/" in n}
    return [r for r in required if r not in have and (r.split("/")[0] in KIT_FOLDERS or r in KIT_FILES)]


def private_files(packed: list[tuple[str, bytes]], rules: list[dict]) -> list[str]:
    """The files in the wheel or the sdist (path in the repository, contents) that must stay out of the public kit."""
    return sorted({n for n, data in packed if left_out(n, rules) or holds_left_out(n, data, rules)})


def check_dir(dist: Path, root: Path = ROOT) -> list[str]:
    wheels, sdists = sorted(dist.glob("quantwright-*.whl")), sorted(dist.glob("quantwright-*.tar.gz"))
    if not wheels or not sdists:
        return [f"{dist}: needs one quantwright wheel and one sdist"]
    rules = leave_out(root)
    required = [f for f in runtime_files(root) if not left_out(f, rules)]
    with zipfile.ZipFile(wheels[-1]) as z:
        in_wheel = z.namelist()
        packed = [(n.removeprefix("quantwright/_kit/"), z.read(n)) for n in in_wheel]
    problems = [f"wheel lacks {m}" for m in missing_from_wheel(in_wheel, required)]
    with tarfile.open(sdists[-1]) as t:
        problems += [f"sdist lacks {m}" for m in missing_from_sdist(t.getnames(), required)]
        packed += [(m.name.partition("/")[2], t.extractfile(m).read()) for m in t.getmembers() if m.isfile()]
    problems += [f"must not be public (release/leave-out.json): {n}; build from the public tree" for n in private_files(packed, rules)]
    return problems


def _setuptools_python() -> str | None:
    for exe in (sys.executable, shutil.which("python3"), "/opt/homebrew/bin/python3", "/usr/bin/python3"):
        if exe and Path(exe).exists() and subprocess.run([exe, "-c", "import setuptools.build_meta"],
                                                         capture_output=True).returncode == 0:
            return exe
    return None


def build_via_sdist(out: Path, root: Path = ROOT, exe: str | None = None, manifest: bool = True) -> tuple[Path, Path]:
    """Offline: sdist from a copy of the tree, then the wheel from the unpacked sdist (what `python -m build` does)."""
    exe = exe or _setuptools_python()
    if exe is None:
        raise RuntimeError("no Python with setuptools to build offline")
    out.mkdir(parents=True, exist_ok=True)
    src = out / "src"
    src.mkdir()
    ign = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    for name in ("pyproject.toml", "setup.py", "MANIFEST.in", "README.md", "LICENSE"):
        if (root / name).exists() and (manifest or name != "MANIFEST.in"):
            shutil.copy(root / name, src / name)
    for d in ("quantwright", *KIT_FOLDERS):
        shutil.copytree(root / d, src / d, ignore=ign)
    for f in KIT_FILES:
        shutil.copy(root / f, src / f)
    env = {**os.environ, "PIP_NO_INDEX": "1"}
    sd = out / "sdist"
    sd.mkdir()
    code = "import setuptools.build_meta as b, sys; print(b.build_sdist(sys.argv[1]))"
    r = subprocess.run([exe, "-c", code, str(sd)], cwd=src, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("sdist build failed: " + r.stderr[-1500:])
    sdist = next(sd.glob("quantwright-*.tar.gz"))
    unpacked = out / "unpacked"
    with tarfile.open(sdist) as t:
        t.extractall(unpacked, filter="data")
    tree = next(p for p in unpacked.iterdir() if p.is_dir())
    wh = out / "wheel"
    wh.mkdir()
    code = "import setuptools.build_meta as b, sys; print(b.build_wheel(sys.argv[1]))"
    r = subprocess.run([exe, "-c", code, str(wh)], cwd=tree, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError("wheel build failed: " + r.stderr[-1500:])
    return sdist, next(wh.glob("quantwright-*.whl"))


def main(argv: list[str]) -> int:
    if argv[:1] == ["--build"]:
        out = Path(argv[1]) if len(argv) > 1 else Path(tempfile.mkdtemp(prefix="qwk-wheel-"))
        try:
            sdist, wheel = build_via_sdist(out)
        except RuntimeError as e:
            print(e)
            return 2
        dist = out / "dist"
        dist.mkdir()
        shutil.copy(sdist, dist)
        shutil.copy(wheel, dist)
    elif argv:
        dist = Path(argv[0])
    else:
        print(__doc__)
        return 2
    problems = check_dir(dist)
    print("\n".join(problems) if problems else "The wheel and the sdist carry every runtime file, and none that must not be public.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
