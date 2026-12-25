# SPDX-License-Identifier: MIT
"""`qwk doctor` marks Claude Code older than the README's minimum (2.1.328) as a step to do. Not found stays ok
(Codex-only users don't need it), and a version string it can't read stays ok, as before."""
from __future__ import annotations

import pytest

from quantwright import doctor, errata

UPDATE = "Update Claude Code to 2.1.328 or later."


def _line(tmp_path, version):
    items = doctor.checklist(tmp_path, tmp_path, {}, None, claude_version=lambda: version,
                             errata_fetch=lambda: errata.parse({"as_of": "2026-12-01", "errata": []}))
    [line] = [i for i in items if i[0].startswith("Claude Code")]
    return line


@pytest.mark.parametrize("version", ["2.1.236 (Claude Code)", "2.0.999 (Claude Code)", "1.9.400", "2.1.327"])
def test_an_older_claude_code_is_a_step_to_do(tmp_path, version):
    assert _line(tmp_path, version) == (f"Claude Code: {version}", False, UPDATE)


@pytest.mark.parametrize("version", ["2.1.328 (Claude Code)", "2.1.330 (Claude Code)", "2.2.0", "3.0.1 (Claude Code)"])
def test_the_minimum_or_newer_is_ok(tmp_path, version):
    assert _line(tmp_path, version) == (f"Claude Code: {version}", True, "")


@pytest.mark.parametrize("version", ["Claude Code (dev build)", "2.1", "v-next", "2.1.x"])
def test_a_version_it_cannot_read_stays_ok(tmp_path, version):
    assert _line(tmp_path, version)[1] is True


def test_not_found_stays_ok(tmp_path):
    assert _line(tmp_path, None) == ("Claude Code: not found (optional; the kit's guards run in it)", True, "")


def test_the_next_step_is_the_update_line(tmp_path):
    items = doctor.checklist(tmp_path, tmp_path, {}, None, claude_version=lambda: "2.1.236 (Claude Code)",
                             errata_fetch=lambda: errata.parse({"as_of": "2026-12-01", "errata": []}))
    code, text = doctor.render(items)
    assert code == 1 and "[to do] Claude Code: 2.1.236 (Claude Code)" in text
