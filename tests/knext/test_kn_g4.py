# SPDX-License-Identifier: MIT
"""The `[files]` rows are init's own
bookkeeping: for each kit file that is byte-equal to the kit's copy after the run (written, updated or already equal),
init sets its row to that hash, adding it if missing. A file kept as the user's keeps its row. No other row or line of
lab.toml changes."""
from __future__ import annotations

import hashlib
import io
import shutil
from pathlib import Path

from quantwright.kitroot import KIT_ROOT
from quantwright.lab import cli as lab_cli
from quantwright.lab import initlab


def init(folder, *args):
    out = io.StringIO()
    code = lab_cli.main(["lab", "init", *args, "--lab", str(folder)], out=out, err=out)
    return code, out.getvalue()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def kit_at(tmp_path, monkeypatch, n):
    """A copy of the kit's templates whose LAB.md is kit version n (through initlab.TPL)."""
    tpl = tmp_path / f"kit-v{n}"
    shutil.copytree(KIT_ROOT / "templates" / "lab", tpl)
    if n:
        (tpl / "LAB.md").write_bytes((tpl / "LAB.md").read_bytes() + f"\nkit version {n}\n".encode())
    monkeypatch.setattr(initlab, "TPL", tpl)
    return (tpl / "LAB.md").read_bytes()


def row(lab, rel):
    text = (lab / ".quant" / "lab.toml").read_text(encoding="utf-8")
    return next(l for l in text.splitlines() if l.startswith(f'"{rel}"')).split('"')[3]


def test_g2_repro_two_kit_updates_update_lab_md_in_place(tmp_path, monkeypatch):
    lab = tmp_path / "lab"
    lab.mkdir()
    kit_at(tmp_path, monkeypatch, 0)
    init(lab, "--apply")
    for n in (1, 2):
        want = kit_at(tmp_path, monkeypatch, n)
        code, out = init(lab, "--apply")
        assert code == 0 and out.strip() == "Wrote: .quant/LAB.md, .quant/lab.toml."
        assert (lab / ".quant" / "LAB.md").read_bytes() == want and row(lab, ".quant/LAB.md") == sha(want)
    assert not (lab / ".quant" / "LAB.md.new").exists()


def test_a_user_edited_file_keeps_its_row_and_gets_a_new_file(tmp_path, monkeypatch):
    lab = tmp_path / "lab"
    lab.mkdir()
    v0 = kit_at(tmp_path, monkeypatch, 0)
    init(lab, "--apply")
    (lab / ".quant" / "LAB.md").write_bytes(v0 + b"my own line\n")
    v1 = kit_at(tmp_path, monkeypatch, 1)
    code, out = init(lab, "--apply")
    assert code == 0 and "Kept your edited .quant/LAB.md" in out
    assert (lab / ".quant" / "LAB.md.new").read_bytes() == v1 and row(lab, ".quant/LAB.md") == sha(v0)


def test_a_stale_row_of_an_unchanged_file_is_set_and_nothing_else_moves(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    lines = toml.read_text(encoding="utf-8").splitlines()
    i = next(i for i, l in enumerate(lines) if l.startswith("[files]"))
    lines = lines[:i + 1] + ["# keep = this comment", "my_count = 3"] + lines[i + 1:]
    j = next(i for i, l in enumerate(lines) if l.startswith('".claude/rules/data.md"'))
    good = lines[j]
    lines[j] = '".claude/rules/data.md"   =   "stale"   # init wrote this'
    toml.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    code, out = init(tmp_path, "--apply")
    want = sha((tmp_path / ".claude" / "rules" / "data.md").read_bytes())
    assert good.endswith(f'"{want}"')
    lines[j] = f'".claude/rules/data.md"   =   "{want}"   # init wrote this'
    assert code == 0 and toml.read_bytes() == ("\r\n".join(lines) + "\r\n").encode("utf-8")
    assert out.strip() == "Wrote: .quant/lab.toml."  # its [files] row, said plainly; no "Left as it is" line


# ---------- SHOULD (a): the template says one run at a time per results file ----------

def test_the_lab_toml_template_says_one_qwk_run_at_a_time_per_results_file():
    text = (KIT_ROOT / "templates" / "lab" / "lab.toml.template").read_text(encoding="utf-8")
    assert "one qwk run at a time per results file" in text.lower()


# ---------- SHOULD (b): a .gitignore that is not UTF-8 is named as unreadable, not as a failed write ----------

import pytest  # noqa: E402

LATIN1_BLOCK = b"caf\xe9/\n# quantwright:begin\ndata/raw/\n# quantwright:end\n"  # missing kit lines: block-lines
LATIN1_NO_BLOCK = b"caf\xe9/\n"  # no block: the block is appended


@pytest.mark.parametrize("data", [LATIN1_BLOCK, LATIN1_NO_BLOCK])
def test_a_gitignore_that_is_not_utf8_says_it_cannot_be_read(tmp_path, data):
    (tmp_path / ".gitignore").write_bytes(data)
    code, text = init(tmp_path, "--apply")
    assert code == 2 and "Can't write" not in text
    assert f"Can't read {tmp_path.resolve() / '.gitignore'} as UTF-8" in text and "Save it as UTF-8" in text
    assert "Nothing was written (this run's changes were put back)." in text
    assert sorted(p.name for p in tmp_path.iterdir()) == [".gitignore"] and (tmp_path / ".gitignore").read_bytes() == data


# ---------- follow-up: a single-quoted [files] key (valid TOML) is matched, never duplicated ----------

import tomllib  # noqa: E402


def quote_row(toml, rel, value=None):
    """Rewrite the row of `rel` with a single-quoted key (and `value` if given); returns the new line."""
    lines = toml.read_text(encoding="utf-8").splitlines()
    j = next(i for i, l in enumerate(lines) if l.startswith(f'"{rel}"'))
    lines[j] = f"'{rel}' = \"{value or lines[j].split(chr(34))[3]}\""
    toml.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return lines[j]


def test_a_single_quoted_key_is_matched_and_not_added_twice(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    quote_row(toml, ".quant/LAB.md")
    before = toml.read_bytes()
    (tmp_path / ".claude" / "rules" / "pine.md").unlink()  # a run that does write
    code, _ = init(tmp_path, "--apply")
    assert code == 0 and toml.read_bytes() == before
    assert ".quant/LAB.md" in tomllib.loads(toml.read_text(encoding="utf-8"))["files"]


def test_a_single_quoted_kit_row_with_a_stale_hash_gets_only_its_value_set(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    want = sha((tmp_path / ".quant" / "LAB.md").read_bytes())
    old = quote_row(toml, ".quant/LAB.md", "stale")
    before = toml.read_text(encoding="utf-8")
    code, _ = init(tmp_path, "--apply")
    got = toml.read_text(encoding="utf-8")
    assert code == 0 and got == before.replace(old, f"'.quant/LAB.md' = \"{want}\"")
    assert tomllib.loads(got)["files"][".quant/LAB.md"] == want


def test_a_single_quoted_value_is_matched_too_and_only_it_changes(tmp_path):
    init(tmp_path, "--apply")
    toml = tmp_path / ".quant" / "lab.toml"
    want = sha((tmp_path / ".quant" / "LAB.md").read_bytes())
    old = quote_row(toml, ".quant/LAB.md")
    toml.write_text(toml.read_text(encoding="utf-8").replace(old, "'.quant/LAB.md' = 'stale'"), encoding="utf-8")
    before = toml.read_text(encoding="utf-8")
    init(tmp_path, "--apply")
    got = toml.read_text(encoding="utf-8")
    assert got == before.replace("'.quant/LAB.md' = 'stale'", f"'.quant/LAB.md' = '{want}'")
    assert tomllib.loads(got)["files"][".quant/LAB.md"] == want
