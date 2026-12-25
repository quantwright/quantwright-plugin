"""Write lens/SOURCE: the template file's SHA-256 plus the kit commit that holds those exact bytes.

    python lens/tools/write_source.py <kit-commit>

The app copies the template and this file into vendor/lens-template/ (a test checks the hash offline).
The commit is passed in, because a commit can't name itself: SOURCE is committed after the template.
"""
import hashlib
import subprocess
import sys
from pathlib import Path

LENS = Path(__file__).resolve().parents[1]
REPO = LENS.parent
FILES = ["lens/template/lens-block.pine", "lens/fixtures/expected/index.json"]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main():
    commit = sys.argv[1]
    lines = [f"kit_commit: {commit}"]
    for i, rel in enumerate(FILES):
        at_commit = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{rel}"], capture_output=True, check=True).stdout
        on_disk = (REPO / rel).read_bytes()
        if at_commit != on_disk:
            sys.exit(f"{rel} on disk differs from {commit}; commit it first")
        key = "template" if i == 0 else "expected_index"
        lines += [f"{key}: {rel}", f"{key}_sha256: {sha(on_disk)}"]
    (LENS / "SOURCE").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print((LENS / "SOURCE").read_text())


if __name__ == "__main__":
    main()
