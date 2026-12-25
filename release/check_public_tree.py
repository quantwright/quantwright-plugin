# SPDX-License-Identifier: MIT
"""The exact list of files that would become public from a commit, and what must not be in them.

    python release/check_public_tree.py [COMMIT] [--list FILE] [--export DIR] [--private]

Fails (exit 1) on: a file on the leave-out list (release/leave-out.json) or one that holds its text, an internal document or a raw log by its name, a
home path, the owner's name, an email address other than support@quantwright.com, the staging address, a key or token, a
file kind that holds data or secrets and wasn't reviewed. With --private the commit is the private repository's: files on
the leave-out list are reported and left out of the list instead of failing. --export writes the listed files to a new
folder. It reads the commit, not the working folder. It prints where a hit is, never a key.

Names, the staging address, reviewed addresses and test keys are kept here as SHA-256, so that this file, which is public too, doesn't
hold them. A reviewed file or text goes into release/public-tree-reviewed.json with its reason.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitid import ROOT, Kit, holds_left_out, left_out  # noqa: E402

REVIEWED = ROOT / "release" / "public-tree-reviewed.json"
SUPPORT = "support@quantwright.com"
INTERNAL_NAME = re.compile(r"(^|/)([\w.-]*(SCOPE|TRIAGE|RULINGS|HANDOFF|RUNBOOK|BUILD-LOG|BUILD-DAY|ROUND-LOG|CHECKLIST)[\w.-]*\.md"
                           r"|(PLAN|STATE|BRIEF|LEGAL)[-_][\w.-]*\.md|CLAUDE\.md|AGENTS\.md)$|\.(log|jsonl)$|(^|/)\.claude/")
HOME = re.compile(r"(?<![\w.])(/Users/|/home/|[A-Za-z]:\\+Users\\+)(?!(?i:you|me|user|name|runner|someone|example|ann|u|x)\b)[A-Za-z0-9]"
                  r"|~/q[w]-|Path\.home\(\) */ *[\"']qw-")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
# reserved for documentation (RFC 2606, RFC 6761), so nobody's address
RESERVED = re.compile(r"@(?:[\w-]+\.)*(?:example(?:\.(?:com|net|org))?|invalid|test|localhost)$", re.I)
WORD = re.compile(r"[^\W\d_]+")
HOST = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", re.I)
B = r"(?<![A-Za-z0-9_-])"
KEY = re.compile("|".join((
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----", rf"{B}(?:AKIA|ASIA)[0-9A-Z]{{16}}\b", rf"{B}sk-(?:ant-|proj-)?[A-Za-z0-9_-]{{20,}}",
    rf"{B}(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{{8,}}", rf"{B}whsec_[A-Za-z0-9]{{8,}}", rf"{B}gh[pousr]_[A-Za-z0-9]{{20,}}",
    r"github_pat_[A-Za-z0-9_]{10,}", rf"{B}xox[abposr]-[A-Za-z0-9-]{{8,}}", rf"FlyV1 [A-Za-z0-9]|{B}fm[12]_[A-Za-z0-9_+/=-]{{10,}}",
    rf"{B}sbp_[A-Za-z0-9]{{20,}}", rf"{B}db-[A-Za-z0-9]{{20,}}", rf"{B}AIza[0-9A-Za-z_-]{{30,}}", rf"{B}pypi-[A-Za-z0-9_-]{{20,}}",
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ", r"(?:postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?)://[^ :/@\"']+:[^ @\"']+@")))
DATA = re.compile(r"\.(csv|tsv|parquet|pkl|pickle|feather|h5|hdf5|zip|gz|tgz|bz2|xz|7z|db|sqlite3?|xlsx?|arrow|npz|npy|pem|key|p12"
                  r"|pfx|jks|ots|xml|html?|pdf|png|jpe?g)$|(^|/)\.env|(^|/)id_(rsa|ed25519|ecdsa)", re.I)


@functools.cache
def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def scan(path: str, data: bytes, reviewed: dict) -> list[tuple[str, str]]:
    """(kind, place) for everything in one public file that must not be there."""
    out = []
    if INTERNAL_NAME.search(path) and path not in reviewed["files"]:
        out.append(("internal document or raw log", path))
    if DATA.search(path) and path not in reviewed["files"]:
        out.append(("data file nobody reviewed", path))
    text = data.decode("utf-8", "replace").replace("\0", "")  # UTF-16: read its characters
    names, hosts, keys = set(reviewed["name_sha256"]), set(reviewed["host_sha256"]), reviewed["key_sha256"]
    for i, line in enumerate(f"{path}\n{text}".split("\n")):  # line 0 is the path itself
        at = f"{path}:{i}"
        if HOME.search(line):
            out.append(("home path", at))
        if any(sha(w.lower()) in names for w in WORD.findall(line)):
            out.append(("owner's name", at))
        out += [("email address", at) for e in EMAIL.findall(line)
                if e.lower() != SUPPORT and not RESERVED.search(e) and sha(f"{path} {e}") not in reviewed["email_sha256"]]
        if any(sha(h.lower()) in hosts for h in HOST.findall(line)):
            out.append(("staging address", at))
        out += [("key or token", f"{at} (sha256 {sha(k)})") for k in KEY.findall(line) if sha(k) not in keys]
    return out


def read_files(kit: Kit, paths: list[str]) -> dict[str, bytes]:
    want = "".join(f"{kit.commit}:{p}\n" for p in paths)
    out = subprocess.run(["git", "-C", str(kit.root), "cat-file", "--batch"], input=want.encode(), capture_output=True, check=True).stdout
    files, at = {}, 0
    for p in paths:
        end = out.index(b"\n", at)
        size = int(out[at:end].split()[-1])
        files[p] = out[end + 1:end + 1 + size]
        at = end + 1 + size + 1
    return files


def check(kit: Kit, private: bool = False, reviewed: dict | None = None) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """(public files, findings, files left out)."""
    reviewed = reviewed or json.loads(REVIEWED.read_text(encoding="utf-8"))
    tracked = [p for p in kit.git("ls-tree", "-r", "-z", "--name-only", kit.commit).split("\0") if p]
    out = [p for p in tracked if left_out(p, kit.rules)]
    public = [p for p in tracked if p not in set(out)]
    findings = [] if private else [("on the leave-out list", p) for p in out]
    for path, data in read_files(kit, public).items():
        findings += scan(path, data, reviewed)
        if (rule := holds_left_out(path, data, kit.rules)):
            findings.append(("text of a file on the leave-out list", f"{path} (as {rule})"))
    return public, findings, out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("commit", nargs="?", default="HEAD")
    ap.add_argument("--list", type=Path, help="write the public files here, one per line")
    ap.add_argument("--export", type=Path, help="write the public files into this new folder")
    ap.add_argument("--private", action="store_true", help="the commit is the private repository's: leave-out files are left out")
    a = ap.parse_args(argv)
    kit = Kit(ROOT, a.commit)
    public, findings, out = check(kit, a.private)
    if a.list:
        a.list.write_text("\n".join(public) + "\n", encoding="utf-8")
    if a.export:
        a.export.mkdir(parents=True)
        for path, data in read_files(kit, public).items():
            (a.export / path).parent.mkdir(parents=True, exist_ok=True)
            (a.export / path).write_bytes(data)
        for path, meta in kit._rows(kit.commit):
            if path in public and meta.startswith("100755"):
                (a.export / path).chmod(0o755)
    print(f"commit {kit.commit}: {len(public)} files would be public, {len(out)} left out")
    if a.private:
        print("\n".join(f"  left out: {p}" for p in out))
    for kind in dict.fromkeys(k for k, _ in findings):
        places = [p for k, p in findings if k == kind]
        print(f"{kind}: {len(places)}")
        print("\n".join(f"  {p}" for p in places))
    print("refused: the list above must not be public" if findings else "nothing found that must not be public")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
