# SPDX-License-Identifier: MIT
"""Whether a `qwk run` is an earlier version's rule again, on other dates only.

Opening the hidden years with the version that is kept tries nothing new, so it isn't one more version (runner.run). `rule_id` is what has
to be the same: the bytes of the script, of the project's own modules it imports and of the settings files it names, and the command's
settings without its dates. Whatever can't be told gives None, and the run counts as before: more, never fewer. A bare number that reads as
a day (20240131) is taken for one."""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from .util import canonical, file_sha256, sha256_hex

DAY = re.compile(r"(?:19|20)\d\d-?[01]\d-?[0-3]\d(?:[T ].*)?")
DATES = re.compile(r"--?(?:\w+[-_])?(?:start|begin|since|from|end|until|to|stop)(?:[-_](?:date|day))?", re.I)
HIDDEN = re.compile(r"--?(?:hidden|hold[-_]?out|oos|out[-_]of[-_]sample|unseen)(?:[-_]years)?", re.I)
SETTINGS = (".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".env")
READS = (*SETTINGS, ".csv", ".tsv", ".txt", ".parquet", ".feather", ".pkl", ".pickle", ".npy", ".npz", ".joblib", ".db", ".sqlite",
         ".sqlite3", ".duckdb", ".xlsx", ".xls", ".xlsm", ".ods", ".h5", ".hdf", ".hdf5", ".dat", ".arrow", ".ipc", ".orc", ".avro", ".jsonl", ".ndjson",
         ".xml", ".html", ".gz", ".zip", ".bz2", ".xz", ".zst")
NAMES_A_FILE = re.compile(r"[^\n*?]{0,200}\.[A-Za-z]\w{0,7}")
OUTSIDE = re.compile(r"\benviron\b|\bgetenv\b|\bstdin\b|\binput\s*\(|\bimport_module\b|\b__import__\b|\bexec\s*\(|\beval\s*\(|\brunpy\b|\bsubprocess\b|\bos\.system\b")
MOST = 200  # modules read; a project with more isn't followed


def _without_dates(words: list[str]) -> list[str]:
    """The settings without the dates tested: a date alone or behind a start or an end option, and a bare `--hidden`. A date behind any
    other option belongs to the rule."""
    out: list[str] = []
    for w in words:
        name, sep, value = w.partition("=")
        if sep and DATES.fullmatch(name) and DAY.fullmatch(value) or HIDDEN.fullmatch(w):
            continue
        if DAY.fullmatch(w) and not (out and out[-1].startswith("-") and "=" not in out[-1] and not DATES.fullmatch(out[-1])):
            if out and DATES.fullmatch(out[-1]):
                out.pop()
            continue
        out.append(w)
    return out


def _by_name(root: Path) -> dict[str, list[Path]]:
    """{file name: files} of the project. Installed packages and hidden folders are left out."""
    out: dict[str, list[Path]] = {}
    for folder, below, names in os.walk(root):
        if "pyvenv.cfg" in names:
            below[:] = []
            continue
        below[:] = [d for d in below if not d.startswith(".") and d not in ("__pycache__", "site-packages", "node_modules")]
        for n in names:
            out.setdefault(n, []).append(Path(folder) / n)
    return out


def _not_followed(text: str, there: dict[str, list[Path]]) -> list[Path] | None:
    """The file a text of the script names outside the project. None when the text ends like a file's name and no such file is found: the
    name is put together while it runs, is a pattern, or the file is gone."""
    p = Path(text).expanduser() if text[:1] in "~/\\" or text[1:2] == ":" else None
    if p and p.is_absolute() and p.is_file():
        return [p]
    here = {re.split(r"[/\\]", text)[-1], re.split(r"[/\\\s]", text)[-1]} & there.keys()
    return [] if here or not text.lower().endswith(READS) else None


def _reads(script: Path, root: Path, own: set[Path], since: int) -> list[Path] | None:
    """The script, the project's modules it imports, theirs too, and the files they name. None when that can't be told: they take something
    from outside, or name a settings file this run wrote. What else it wrote, and its results and trades (`own`), say nothing of the rule."""
    there = _by_name(root)
    packages = {f.parent.name for f in there.get("__init__.py", [])}
    todo, out = [script], []
    while todo:
        f = todo.pop().resolve()
        if f in out:
            continue
        if len(out) >= MOST:
            return None
        out.append(f)
        if f.suffix != ".py":
            continue
        code = f.read_text(encoding="utf-8")
        if OUTSIDE.search(code):
            return None
        tree = ast.parse(code)
        said = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings name files without reading them
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in said:
                outside = _not_followed(node.value, there)
                if outside is None:
                    return None
                todo += outside
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or "", *(a.name for a in node.names)]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and NAMES_A_FILE.fullmatch(node.value):
                for p in there.get(re.split(r"[/\\]", node.value)[-1], ()):
                    if p.resolve() in own:
                        continue
                    if p.stat().st_mtime_ns < since:
                        todo.append(p)
                    elif p.suffix.lower() in SETTINGS:
                        return None
            for part in {p for n in names for p in n.split(".")}:
                todo += there.get(f"{part}.py", ())
                if part in packages:
                    todo += [p for p in there["__init__.py"] if p.parent.name == part]
    return out


def rule_id(argv: list[str], settings: list[str], files: list[Path], root: Path, *, own: set[Path], since: int) -> str | None:
    """The id of the rule a command ran, whatever dates it tested, or None when it can't be told. `settings`: the command's words that aren't
    files (runner.settings_of); `files`: every file it names; `own`: the results and trades files; `since`: when it started, in ns."""
    root, home = root.resolve(), Path.home().resolve()
    scripts = [f for f in files if f.suffix == ".py"]
    if any(w in ("-c", "-m") for w in argv) or len(scripts) != 1 or not scripts[0].is_relative_to(root) or root in (home, *home.parents):
        return None
    own = {p.resolve() for p in own}
    try:
        read = _reads(scripts[0], root, own, since)
        if read is None:
            return None
        shas = sorted({file_sha256(f) for f in {*read, *(f.resolve() for f in files)} - own})
    except (OSError, ValueError, SyntaxError, RecursionError):
        return None
    return sha256_hex(canonical({"files": shas, "settings": _without_dates(settings)}))
