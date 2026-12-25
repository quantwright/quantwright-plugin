# SPDX-License-Identifier: MIT
"""qwk writes .quant/lab.toml."""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from quantwright.lab import cli, common, guard  # noqa: E402

def test_ks0_g_writer_makes_the_lab_findable_and_guard_install_stops_saying_no_lab(tmp_path):
    assert common.find_lab(tmp_path) is None
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["lab", "init-file", "--lab", str(tmp_path)], out=out, err=err) == 0
    assert (tmp_path / ".quant" / "lab.toml").is_file()
    assert common.find_lab(tmp_path) == tmp_path.resolve()
    assert re.search(r'kit_version = "\d', (tmp_path / ".quant" / "lab.toml").read_text())
    _, text = guard.install(tmp_path, home=tmp_path)
    assert "No lab here" not in text


def test_ks0_g_writer_leaves_an_existing_file_alone(tmp_path):
    guard.write_lab_file(tmp_path)
    p = tmp_path / ".quant" / "lab.toml"
    p.write_text(p.read_text() + "# mine\n")
    before = p.read_bytes()
    guard.write_lab_file(tmp_path)
    assert p.read_bytes() == before
