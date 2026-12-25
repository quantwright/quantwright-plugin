# SPDX-License-Identifier: MIT
"""Which kit is this? One hash over the files of a commit, the same in the private repository and in the public one.

The public repository starts with a fresh history, so a commit id from the private one means nothing there. The kit's
identity is therefore its content: SHA-256 over (mode, path, git blob id) of every tracked file, without the evidence
(release/evidence/ and each skill's evals/record.lock: written after the thing they speak for) and without the files that
never go public (release/leave-out.json). `files_id` is the same over some of the files.

    python release/kitid.py [COMMIT]     print the identity of a commit (default HEAD)
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import functools
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ("release/evidence/*", "skills/*/evals/record.lock")


def leave_out(root: Path = ROOT) -> list[dict]:
    return json.loads((root / "release" / "leave-out.json").read_text(encoding="utf-8"))["leave_out"]


def named(rule: dict) -> str | None:
    """The file name a rule keeps out wherever the file is, or None where the rule's last part is a pattern."""
    name = rule["path"].rpartition("/")[2]
    return None if "*" in name else name


def left_out(path: str, rules: list[dict]) -> dict | None:
    """The rule that keeps this file out: by its path, or by its name in any folder. Letter case makes no difference."""
    path = path.lower()
    return next((r for r in rules if fnmatch.fnmatchcase(path, r["path"].lower())
                 or path.rpartition("/")[2] == (named(r) or "/").lower()), None)


def holds_left_out(path: str, data: bytes, rules: list[dict]) -> str | None:
    """The left-out file whose own text (the rule's `holds`) is in this one, whatever its name. The list itself is not checked."""
    return next((r["path"] for r in rules if "holds" in r and r["holds"].encode() in data and path != "release/leave-out.json"), None)


class Kit:
    """One commit of a kit repository (HEAD unless named)."""

    def __init__(self, root: Path = ROOT, commit: str = "HEAD"):
        self.root = Path(root)
        self.commit = self.git("rev-parse", "--verify", "--quiet", commit + "^{commit}").strip()
        self.rules = leave_out(self.root)

    def git(self, *args: str) -> str:
        r = subprocess.run(["git", "-C", str(self.root), "-c", "core.quotepath=off", *args], capture_output=True, text=True,
                           encoding="utf-8")
        if r.returncode:
            raise LookupError(f"git {args[0]}: {r.stderr.strip() or 'no such commit'}")
        return r.stdout

    @functools.cache
    def _rows(self, commit: str) -> list[tuple[str, str]]:
        out = []
        for row in self.git("ls-tree", "-r", "-z", commit).split("\0"):
            if row:
                meta, path = row.split("\t", 1)
                out.append((path, meta))
        return sorted(out)

    def counts(self, path: str) -> bool:
        return not left_out(path, self.rules) and not any(fnmatch.fnmatchcase(path, e) for e in EVIDENCE)

    def files_id(self, prefixes: tuple[str, ...] = ("",), commit: str | None = None) -> str:
        """SHA-256 over the kit files under `prefixes`. Refuses a prefix that names no file: it would hash nothing."""
        rows = [(p, m) for p, m in self._rows(commit or self.commit) if self.counts(p)]
        for prefix in prefixes:
            if not any(p.startswith(prefix) for p, _ in rows):
                raise LookupError(f"no file under {prefix!r} in {commit or self.commit}")
        h = hashlib.sha256()
        for path, meta in rows:
            if path.startswith(prefixes):
                h.update(f"{meta}\t{path}\n".encode())
        return h.hexdigest()

    def kit_id(self, commit: str | None = None) -> str:
        return self.files_id(commit=commit)

    @functools.cache
    def has(self, commit: str) -> bool:
        try:
            self.git("cat-file", "-e", commit + "^{commit}")
        except LookupError:
            return False
        return True

    def dirty(self) -> list[str]:
        """Tracked files that differ from the commit (evidence too: a gate reads what is committed)."""
        return [l[3:] for l in self.git("status", "--porcelain", "--untracked-files=no").splitlines()]

    def shallow(self) -> bool:
        return self.git("rev-parse", "--is-shallow-repository").strip() == "true"

    @functools.cache
    def changed_on(self, prefixes: tuple[str, ...] = ("",)) -> dt.date:
        """The day the kit files under `prefixes` last changed in this repository."""
        spec = [p or "." for p in prefixes] + [f":(exclude,glob){g.replace('*', '**')}" for g in EVIDENCE[:1]]
        spec += [f":(exclude,glob){g}" for g in (*EVIDENCE[1:], *(r["path"] for r in self.rules))]
        spec += [f":(exclude,glob,icase)**/{n}" for n in map(named, self.rules) if n]
        return dt.date.fromisoformat(self.git("log", "-1", "--format=%cs", self.commit, "--", *spec).strip())


if __name__ == "__main__":
    print(Kit(commit=sys.argv[1] if len(sys.argv) > 1 else "HEAD").kit_id())
