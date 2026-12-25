# SPDX-License-Identifier: MIT
"""`.quant/` exists but `lab.toml` is missing: h8 says so, instead of the generic init offer."""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k2"))

from k2_fixtures import env_for  # noqa: E402
from quantwright.lab import hooks  # noqa: E402

NOW = dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.timezone.utc)


def test_h8_names_the_missing_lab_file(tmp_path):
    (tmp_path / "work" / ".quant").mkdir(parents=True)
    (tmp_path / "work" / ".quant" / "LAB.md").write_text("lab\n")
    ev = '{"session_id": "s1", "source": "startup", "cwd": "%s"}' % (tmp_path / "work").as_posix()
    res = hooks.run("h8", ev, env_for(tmp_path), NOW)
    assert res[0] == 0 and ".quant/lab.toml" in res[1] and "missing" in res[1] and "init" in res[1]
    assert "isn't a QuantWright lab" not in res[1]
    again = hooks.run("h8", ev, env_for(tmp_path), NOW)  # loud every session, not once per folder
    assert ".quant/lab.toml" in again[1]


def test_a_folder_with_no_quant_folder_still_gets_the_plain_offer(tmp_path):
    (tmp_path / "plain").mkdir()
    ev = '{"session_id": "s1", "source": "startup", "cwd": "%s"}' % (tmp_path / "plain").as_posix()
    assert "isn't a QuantWright lab" in hooks.run("h8", ev, env_for(tmp_path), NOW)[1]
