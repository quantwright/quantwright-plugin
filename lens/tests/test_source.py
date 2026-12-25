"""The template's SHA-256 equals the one in lens/SOURCE, offline."""
import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

LENS = Path(__file__).resolve().parents[1]
REPO = LENS.parent


def read_source(path):
    return dict(line.split(": ", 1) for line in path.read_text(encoding="utf-8").splitlines() if ": " in line)


def check_vendored(folder: Path) -> None:
    """What the app's build runs on vendor/lens-template/: raises unless every file matches SOURCE."""
    src = read_source(folder / "SOURCE")
    for key in ("template", "expected_index"):
        data = (folder / Path(src[key]).name).read_bytes()
        if hashlib.sha256(data).hexdigest() != src[key + "_sha256"]:
            raise AssertionError(f"{src[key]}: SHA-256 differs from SOURCE")


def vendor(tmp_path):
    d = tmp_path / "lens-template"
    d.mkdir()
    shutil.copy(LENS / "SOURCE", d / "SOURCE")
    shutil.copy(LENS / "template/lens-block.pine", d / "lens-block.pine")
    shutil.copy(LENS / "fixtures/expected/index.json", d / "index.json")
    return d


@pytest.mark.skipif(not (LENS / "SOURCE").exists(), reason="SOURCE is written in the commit after the template")
def test_source_matches_template(tmp_path):
    check_vendored(vendor(tmp_path))


@pytest.mark.skipif(not (LENS / "SOURCE").exists(), reason="SOURCE is written in the commit after the template")
def test_source_commit_holds_these_bytes():
    src = read_source(LENS / "SOURCE")
    if subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", src["kit_commit"]], capture_output=True).returncode:
        pytest.skip("that commit is in the private history only; the test above checks the bytes")
    at = subprocess.run(["git", "-C", str(REPO), "show", f"{src['kit_commit']}:{src['template']}"],
                        capture_output=True, check=True).stdout
    assert hashlib.sha256(at).hexdigest() == src["template_sha256"]


@pytest.mark.skipif(not (LENS / "SOURCE").exists(), reason="SOURCE is written in the commit after the template")
def test_tampered_template_fails(tmp_path):
    """Must-fail: a one-line edit in the vendored copy no longer matches its manifest."""
    d = vendor(tmp_path)
    t = d / "lens-block.pine"
    t.write_text(t.read_text(encoding="utf-8").replace("lens_bar = 0.8", "lens_bar = 0.7", 1), encoding="utf-8")
    with pytest.raises(AssertionError, match="SHA-256 differs"):
        check_vendored(d)
