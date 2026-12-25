# SPDX-License-Identifier: MIT
"""Small shared pieces: exit codes, refusals, canonical JSON, paths and the clock."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

OK, PROBLEMS, NOT_CHECKED = 0, 1, 2  # exit codes 0, 1 and 2


class Refused(Exception):
    """A refusal the user sees word for word. `code` is the exit code (2 unless said)."""

    def __init__(self, text: str, code: int = NOT_CHECKED):
        super().__init__(text)
        self.text = text
        self.code = code


ODD_NAME = "a field with an unusual name"


def plain_name(x, odd: str = ODD_NAME, also: str = "") -> str:
    """A name from a file someone else made, as an answer may print it: up to 60 letters, digits, `_`, `.`, `-` and the characters of `also`.
    Any other is said in words, so a name can't write a line of its own into the answer."""
    s = str(x)
    return s if re.fullmatch(rf"[A-Za-z0-9_.{re.escape(also)}-]{{1,60}}", s) else odd


def one_line(x, most: int = 30) -> str:
    """A market's name or a source from a data file, which may have spaces: on one line, and cut after `most` characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(x)).split())[:most].rstrip()


LINE = 5000  # characters: a line about files that qwk builds itself is never cut


def shown(p: str | Path) -> str:
    """A project's path as a line may print it. A folder's name can come from someone else, and hold a line break.
    Its spaces stay as they are, so the path printed is the path on disk."""
    return "".join(c if c.isprintable() or unicodedata.category(c) == "Zs" else " " for c in str(p))


def duplicate_key_text(key: str) -> str:
    named = f"`{key}`" if plain_name(key) == key else ODD_NAME
    return f"Your rule gives {named} two values. Nothing was run or counted."  # the app's builder route says the same


def loads_refusing_duplicates(text: str, **kw):
    """json.loads, except a key an object holds twice is refused (json keeps the last silently). Used for every qw.rule/1 read."""
    def pairs(items):
        seen = set()
        for k, _ in items:
            if k in seen:
                raise Refused(duplicate_key_text(k))
            seen.add(k)
        return dict(items)
    return json.loads(text, object_pairs_hook=pairs, **kw)


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def file_sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _writable_or_creatable(p: Path) -> bool:
    q = p
    while not q.exists():
        if q.parent == q:
            return False
        q = q.parent
    return os.access(q, os.W_OK | os.X_OK)


def say_once(line: str) -> None:
    """One line on stderr, once for each run of qwk."""
    if line not in _SAID:
        _SAID.add(line)
        print(line, file=sys.stderr)


_SAID: set[str] = set()


def _keep_from_git(folder: Path) -> None:
    """A project's .qwk holds raw vendor files, so it carries a .gitignore that keeps git from taking any of it. One that is
    there, as a file or as a link, stays as it is."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not (folder / ".gitignore").is_symlink():
            with open(folder / ".gitignore", "x", encoding="utf-8") as f:  # "x" only makes a new file
                f.write("*\n")
    except OSError:  # it is there already, or the folder can't be written
        pass


def _git_may_take(folder: Path) -> None:
    """Says once that a .gitignore the user wrote in the folder may let git take what is saved there."""
    f = folder / ".gitignore"
    try:
        kept = not f.is_symlink() and [x.strip() for x in f.read_text(encoding="utf-8").splitlines() if x.strip() and x[0] != "#"] == ["*"]
    except (OSError, UnicodeDecodeError):
        kept = False
    if not kept:
        say_once(f"qwk: {shown(f)} isn't the one qwk writes, so git may take the raw data files saved there. qwk leaves it as it is. "
                 "To keep them out of git, let it hold one line: *")


def _leads_out(folder: Path) -> bool:
    """Whether a project's .qwk is a link, or no folder: nothing is read or written through it."""
    return folder.resolve() != folder.parent.resolve() / folder.name or (folder.exists() and not folder.is_dir())


def _made_here(qwk: Path) -> Path:
    """The folder inside a project's .qwk that holds what this computer saved there. Its name comes from the home folder and from the
    numbers the disk gave the project's folder and its .qwk, so it stays when the project is renamed or moved on its disk. What a clone,
    an archive, a copy or a pull brings lies elsewhere in .qwk, and isn't used (unknown_folders)."""
    who = [str(Path.home().resolve()), *(str(d.stat().st_ino) for d in (qwk.parent, qwk))]
    return qwk / sha256_hex("|".join(who).encode("utf-8", "surrogatepass"))[:16]


def _project_dirs(start: Path) -> list[Path]:
    """`start` and the folders above it up to its project's root: its lab's, or its Git repository's if that is higher. Without
    either, `start` alone. The home folder and what is above it are no project."""
    up = [start, *start.parents]
    up = up[:max(1, next((i for i, d in enumerate(up) if d in (Path.home(), Path.home().resolve())), len(up)))]
    roots = [i for i, d in enumerate(up) if (d / ".quant" / "lab.toml").is_file()][:1] + [i for i, d in enumerate(up) if (d / ".git").exists()][:1]
    return up[:max(roots, default=0) + 1]


def _root_of(dirs: list[Path]) -> Path:
    return next((d for d in dirs if (d / ".quant" / "lab.toml").is_file()), dirs[-1])


def _below(root: Path) -> list[Path]:
    """The .qwk folders in the subfolders of a project: a sandbox started in a subfolder can write nowhere else. Four folders deep and
    1,000 folders at most; a lab or a repository inside is a project of its own. Read once for each run of qwk (forget_folders)."""
    if root not in _BELOW:
        found, level, left, lab = [], [root], 1000, (root / ".quant" / "lab.toml").is_file()
        for _ in range(4):
            level, deeper = level[:left], []
            left -= len(level)
            for d in level:
                try:
                    with os.scandir(d) as it:
                        inside = sorted(e.name for e in it if e.is_dir(follow_symlinks=False))
                except OSError:
                    continue
                if d != root and ((d / ".quant" / "lab.toml").is_file() or not lab and (d / ".git").exists()):
                    continue
                if ".qwk" in inside and d.resolve() == root.resolve() / d.relative_to(root):  # not in a folder that lies elsewhere
                    found.append(d / ".qwk")
                deeper += [d / n for n in inside if n[0] != "." and n not in SKIPPED]
            level = deeper
        _BELOW[root] = found
    return _BELOW[root]


_BELOW: dict[Path, list[Path]] = {}
SKIPPED = frozenset(("node_modules", "__pycache__", "venv", "env", "site-packages", "dist", "build"))


def forget_folders() -> None:
    _BELOW.clear()


def _project_home() -> Path | None:
    """The .qwk qwk writes to when it can't write ~/.qwk: the one in the lab's root, else in the Git repository's, else in the current
    folder. Where that root can't be written, in the folder nearest to it that can. None where there is none."""
    dirs = _project_dirs(Path.cwd())
    return next((d / ".qwk" for d in reversed(dirs[:dirs.index(_root_of(dirs)) + 1]) if not _leads_out(d / ".qwk") and _writable_or_creatable(d / ".qwk")), None)


def _project_qwks(lab: str | Path | None = None) -> list[Path]:
    """Every .qwk from the current folder and from `lab` up to the project's root, and in the project's subfolders, but for one that is the
    user's own ~/.qwk."""
    own, out = (Path.home() / ".qwk").resolve(), []
    for start in (Path.cwd(), Path(lab).resolve() if lab else None):
        if start:
            dirs = _project_dirs(start)
            root = _root_of(dirs)
            project = any((root / x).exists() for x in (".git", ".quant/lab.toml"))
            out += [*(d / ".qwk" for d in dirs), *(_below(root) if project else [])]
    return [q for q in dict.fromkeys(out) if q.is_dir() and q.resolve() != own]


def qwk_home() -> Path:
    """The folder qwk writes its records to: QWK_HOME, else ~/.qwk. Where ~/.qwk can't be written (the sandbox of Codex or
    Claude Code, a read-only home), the project's `.qwk` (_project_home, _made_here), with one line on stderr saying where and how to
    choose. What reads them asks qwk_homes()."""
    if os.environ.get("QWK_HOME"):
        return Path(os.environ["QWK_HOME"])
    home = Path.home() / ".qwk"
    if _writable_or_creatable(home):
        return home
    qwk = _project_home()
    if qwk is None:
        raise Refused(f"{home} isn't writable here (a sandbox?), and {shown(Path.cwd() / '.qwk')} can't be written either, or is a link. To choose "
                      "a folder, set QWK_HOME. Nothing was saved.")
    if not getattr(qwk_home, "_said", False):
        qwk_home._said = True
        print(f"qwk: {home} isn't writable here (a sandbox?), so this project's {shown(qwk)} is used. "
              "To choose a folder, set QWK_HOME.", file=sys.stderr)
    if not qwk.exists():
        forget_folders()
    _keep_from_git(qwk)
    local = _made_here(qwk)
    _keep_from_git(local)
    _git_may_take(local)
    return local


def qwk_homes(home=None, lab: str | Path | None = None) -> list[Path]:
    """The folders qwk reads its records from, the one it writes to first: ~/.qwk and what this computer saved in the project's `.qwk`,
    found from the current folder and from `lab` up to the project's root and in its subfolders. What was saved in a sandbox is in the second one, and what the
    user saved in their own terminal in the first. `home` (a folder, or a list of them) or QWK_HOME stands alone. Records in the project
    that this computer didn't make aren't read, and one line says so."""
    if home or os.environ.get("QWK_HOME"):
        return list(home) if isinstance(home, (list, tuple)) else [Path(home or os.environ["QWK_HOME"])]
    own = Path.home() / ".qwk"
    mine = []
    for q in _project_qwks(lab):
        if not _leads_out(q):
            _keep_from_git(q)
            if (m := _made_here(q)).is_dir():
                mine.append(m)
    if came := unknown_folders(lab):
        more = f" and {len(came) - 1} more folder{'s' if len(came) > 2 else ''} hold" if len(came) > 1 else " holds"
        say_once(UNKNOWN.format(folders=shown(came[0]) + more))
    if _writable_or_creatable(own):
        for m in mine:
            _carry_looks(m, own)
        return [own, *mine]
    qwk = _project_home()
    first = [m for m in mine if qwk and m.parent == qwk]
    return [*first, *([own] if os.access(own, os.R_OK | os.X_OK) or not mine else []), *(m for m in mine if m not in first)]


def _carry_looks(mine: Path, own: Path) -> None:
    """A sandbox can only note in the project that a study sealed in ~/.qwk was looked at or opened. Here that is added to ~/.qwk, so that
    it counts in every project. Nothing there is replaced or taken away."""
    try:
        sealed = {f.stem for f in (own / "seals").glob("*.json")} if (mine / "seals").is_dir() else set()
        if not sealed:
            return
        for study in sorted(sealed & {f.stem for f in (mine / "seals").glob("*.json")}):
            there, here = (json.loads((h / "seals" / f"{study}.json").read_text(encoding="utf-8")) for h in (mine, own))
            if there.get("opened_on") and not here.get("opened_on") and there.get("sealed_sha256") == here.get("sealed_sha256"):
                (own / "seals" / f"{study}.json").write_text(json.dumps({**here, **there}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        looks, kept = mine / "seals" / LOOKS, own / "seals" / LOOKS
        if looks.exists():
            have = set(kept.read_text(encoding="utf-8").splitlines()) if kept.exists() else set()
            new = [x for x in looks.read_text(encoding="utf-8").splitlines() if x not in have and json.loads(x).get("study") in sealed]
            if new:
                with open(kept, "a", encoding="utf-8") as f:
                    f.write("".join(x + "\n" for x in new))
    except (OSError, ValueError, AttributeError):  # a record that can't be read here; the project keeps it
        pass


LOOKS = "looks.jsonl"  # beside the seals; the lab's own log holds its looks too
UNKNOWN = ("qwk: {folders} records that qwk can't tell are yours: they came with the project, were copied or moved here, or an older qwk "
           "saved them. qwk doesn't use them, and leaves them as they are.")
RECORDS = ("seals", "datasets", "learn", "raw", "quotes", "fetches", "settings.json", "licence-answers.json")


def unknown_folders(lab: str | Path | None = None) -> list[Path]:
    """The folders of records in the project's .qwk that this computer didn't make."""
    out = []
    for q in _project_qwks(lab):
        mine = None if _leads_out(q) else _made_here(q)
        out += [f for f in (q, *sorted(q.glob("[0-9a-f]" * 16))) if f != mine and any((f / r).exists() for r in RECORDS)]
    return out


def in_homes(*parts: str, home=None, lab: str | Path | None = None) -> Path:
    """Where a record lies: in the first of qwk_homes() that holds it, else its place in the one qwk writes to."""
    places = [h.joinpath(*parts) for h in qwk_homes(home, lab)]
    return next((p for p in places if p.exists()), places[0])


def lab_dir(lab: str | Path | None = None) -> Path:
    """The lab's `.quant/` folder: under `lab`, else the current folder."""
    return Path(lab or os.getcwd()) / ".quant"


def test_dates(start, end) -> tuple[str, str] | None:
    """The first and last date a run tested, as YYYY-MM-DD; None unless both are dates and in order."""
    try:
        a, b = (dt.date.fromisoformat(str(x)[:10]).isoformat() for x in (start, end))
    except ValueError:
        return None
    return (a, b) if a <= b else None


test_dates.__test__ = False  # not a test, whatever pytest makes of its name


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def utc_ns(v) -> int:
    """A time as text, to the nanosecond, as int64 nanoseconds since 1970 UTC. One that names no offset is read as UTC."""
    import numpy as np
    s = str(v).strip().replace("Z", "")
    m = re.fullmatch(r"(.{13,}?)([+-])(\d\d):?(\d\d)?", s)  # 13: a date alone has hyphens too
    late = 0 if not m else (int(m[3]) * 60 + int(m[4] or 0)) * (1 if m[2] == "+" else -1)
    return int(np.datetime64(m[1] if m else s, "ns").astype(np.int64)) - late * 60 * 10**9
