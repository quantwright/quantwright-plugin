# SPDX-License-Identifier: MIT
"""Everything else is in pyproject.toml. This only puts the kit's non-Python folders (kitroot.FOLDERS) into the wheel,
under quantwright/_kit/, so `qwk lab guard install`, `qwk learn`, `qwk lint` and the lint-on-edit hook work after
`uv tool install quantwright`. Tests and caches are left out. Nothing is downloaded."""
import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

FOLDERS = ("templates", "learn", "pine", "vectors", "futures",  # futures/: the CME session template session-align reads
           "agency", "combine", "data-adapter", "debrief", "pitfalls", "recipes")  # what skills open via `qwk path`
FILES = ("ARTIFACT-STYLE.md",)  # read by the quant-artifacts skill via `qwk path`


class BuildPy(build_py):
    def run(self):
        super().run()
        here = Path(__file__).resolve().parent
        dest = Path(self.build_lib) / "quantwright" / "_kit"
        for name in FOLDERS:
            src = here / name
            if src.is_dir():
                shutil.copytree(src, dest / name, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc", ".DS_Store"))
        for name in FILES:
            if (here / name).is_file():
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copy2(here / name, dest / name)


setup(cmdclass={"build_py": BuildPy})
