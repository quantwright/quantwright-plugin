# SPDX-License-Identifier: MIT
"""init's file work is a command. `qwk lab init --plan` writes nothing;
`qwk lab init --apply` copies, adds blocks, never overwrites a file the user changed, records hashes, is idempotent,
and puts everything back when a write fails."""
from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))

from k2_fixtures import snapshot  # noqa: E402
from quantwright.lab import cli as lab_cli  # noqa: E402
from quantwright.lab.common import read_lab  # noqa: E402

TPL = ROOT / "templates" / "lab"


def init(folder: Path, *args) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = lab_cli.main(["lab", "init", *args, "--lab", str(folder)], out=out, err=err)
    return code, out.getvalue() + err.getvalue()


def test_plan_writes_nothing_and_lists_every_file(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
    before = snapshot(tmp_path)
    code, text = init(tmp_path, "--plan")
    assert code == 0 and snapshot(tmp_path) == before and not (tmp_path / ".quant").exists()
    for line in ("write .quant/LAB.md", "write .claude/rules/data.md", "add a block to CLAUDE.md",
                 "write AGENTS.md (with the QuantWright block)", "create (empty) research/", "write .quant/lab.toml"):
        assert line in text, line
    assert text.rstrip().endswith("Nothing was written.")


def test_apply_writes_the_lab_and_a_second_apply_changes_nothing(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
    code, text = init(tmp_path, "--apply")
    assert code == 0 and "Added the QuantWright block to: CLAUDE.md, AGENTS.md, .gitignore." in text
    assert (tmp_path / ".quant" / "LAB.md").read_bytes() == (TPL / "LAB.md").read_bytes()
    assert (tmp_path / ".claude" / "rules" / "pine.md").read_bytes() == (TPL / "rules" / "pine.md").read_bytes()
    claude = (tmp_path / "CLAUDE.md").read_text()
    assert claude.startswith("# mine\n") and claude.endswith((TPL / "claude-block.md").read_text())
    assert (tmp_path / "research").is_dir()
    files = read_lab(tmp_path)["files"]
    assert set(files) == {".quant/LAB.md", ".claude/rules/data.md", ".claude/rules/pine.md", ".claude/rules/research.md",
                          ".claude/rules/statements.md"}
    once = snapshot(tmp_path)
    code, text = init(tmp_path, "--apply")
    assert code == 0 and text.strip() == "Nothing changed: the lab is as init leaves it." and snapshot(tmp_path) == once


def test_a_file_the_user_changed_is_kept_and_the_kits_copy_goes_beside_it(tmp_path):
    init(tmp_path, "--apply")
    mine = tmp_path / ".claude" / "rules" / "data.md"
    mine.write_text(mine.read_text() + "my own line\n", encoding="utf-8")
    edited = mine.read_bytes()
    assert "keep yours .claude/rules/data.md (you edited it; the kit's copy goes to data.md.new)" in init(tmp_path, "--plan")[1]
    code, text = init(tmp_path, "--apply")
    assert code == 0 and mine.read_bytes() == edited
    assert (mine.parent / "data.md.new").read_bytes() == (TPL / "rules" / "data.md").read_bytes()
    assert "Kept your edited .claude/rules/data.md" in text


def test_an_unedited_file_from_an_older_kit_is_updated(tmp_path):
    init(tmp_path, "--apply")
    lab_md = tmp_path / ".quant" / "LAB.md"
    lab_md.write_text("old kit text\n", encoding="utf-8", newline="\n")
    toml = tmp_path / ".quant" / "lab.toml"
    import hashlib
    old = hashlib.sha256(b"old kit text\n").hexdigest()
    toml.write_text(__import__("re").sub(r'"\.quant/LAB\.md" = "[0-9a-f]+"', f'".quant/LAB.md" = "{old}"',
                                         toml.read_text()), encoding="utf-8")
    assert "update .quant/LAB.md" in init(tmp_path, "--plan")[1]
    assert init(tmp_path, "--apply")[0] == 0 and lab_md.read_bytes() == (TPL / "LAB.md").read_bytes()


def test_a_failed_write_puts_back_everything_this_run_changed(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# mine\n", encoding="utf-8")
    (tmp_path / ".gitignore").mkdir()  # the last block write fails
    before = snapshot(tmp_path)
    code, text = init(tmp_path, "--apply")
    assert code == 2 and text.startswith("Can't write to ") and "this run's changes were put back" in text
    assert snapshot(tmp_path) == before
    assert not (tmp_path / ".quant").exists() and not (tmp_path / ".claude").exists()


def test_the_skill_runs_the_command_instead_of_copying_files_itself():
    t = " ".join((ROOT / "skills" / "init" / "SKILL.md").read_text().split())
    assert "`qwk lab init --plan` writes nothing." in t
    assert t.index("qwk lab init --plan") < t.index("ask once: \"Write these files?\"") < t.index("qwk lab init --apply")
    assert "Copy `LAB.md` to" not in t and "undo what you wrote" not in t
