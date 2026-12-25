# SPDX-License-Identifier: MIT
"""`qwk settings debrief-count` exists. It is local, defaults to off, asks the template's question
(default No) on `on`, only in a terminal, and `qwk doctor` shows the off command. Nothing here sends a call."""
from __future__ import annotations

import io
import re
from pathlib import Path

from quantwright import cli, doctor

ROOT = Path(__file__).resolve().parents[2]


class Tty(io.StringIO):
    def __init__(self, text, tty=True):
        super().__init__(text)
        self._tty = tty

    def isatty(self):
        return self._tty


def _run(tmp_path, argv, stdin=None):
    out = io.StringIO()
    code = cli.main(argv, cli.Deps(home=tmp_path, out=out, err=out, stdin=stdin))
    return code, out.getvalue()


def test_the_default_is_off_and_status_says_how_to_turn_it_on(tmp_path):
    code, text = _run(tmp_path, ["settings", "debrief-count"])
    assert code == 0 and "off" in text and "qwk settings debrief-count on" in text
    assert doctor.debrief_count_on(tmp_path) is False


def test_on_asks_the_question_and_only_a_typed_y_turns_it_on(tmp_path):
    code, text = _run(tmp_path, ["settings", "debrief-count", "on"], Tty("\n"))
    assert code == 0 and "[y/N]" in text and "no statement, trade, figure or result" in text
    assert doctor.debrief_count_on(tmp_path) is False          # Enter is No
    code, text = _run(tmp_path, ["settings", "debrief-count", "on"], Tty("y\n"))
    assert code == 0 and doctor.debrief_count_on(tmp_path) is True
    code, text = _run(tmp_path, ["settings", "debrief-count", "off"])
    assert code == 0 and doctor.debrief_count_on(tmp_path) is False and "Nothing is sent" in text


def test_on_is_refused_where_no_one_is_typing(tmp_path):
    code, text = _run(tmp_path, ["settings", "debrief-count", "on"], Tty("y\n", tty=False))
    assert code == 2 and "your own choice" in text and doctor.debrief_count_on(tmp_path) is False


def test_doctor_prints_the_off_command_in_both_states(tmp_path):
    for state in (False, True):
        doctor.save_setting("debrief_count", state, tmp_path)
        _, text = _run(tmp_path, ["doctor", "--lab", str(tmp_path)])
        assert "Weekly debrief count: " + ("on" if state else "off") in text and "debrief-count off" in text


def test_the_databento_setting_still_needs_its_date(tmp_path):
    code, text = _run(tmp_path, ["settings", "databento-cap"])
    assert code == 2 and "--set-on" in text


def test_every_debrief_count_command_the_kit_prints_exists():
    """The init skill, the question template and the README name only commands qwk has."""
    for rel in ("skills/init/SKILL.md", "templates/lab/debrief-count-question.md", "README.md"):
        for m in re.finditer(r"qwk settings debrief-count (\w+)", (ROOT / rel).read_text(encoding="utf-8")):
            assert m.group(1) in ("on", "off", "status"), (rel, m.group(0))
    code, _ = _run(Path("/nonexistent-qwk-home-unused"), ["settings", "debrief-count", "status"])
    assert code == 0
