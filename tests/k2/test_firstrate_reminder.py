# SPDX-License-Identifier: MIT
"""H8's training-off reminder also covers FirstRate Data: FirstRate's licence lets the user's AI
assistant use the data only as a service provider acting for them, so a lab whose locked datasets carry the
`firstrate` licence row gets the reminder, worded on FirstRate's licence (not TradingView's §27.3). A lab on the user's
own CSV (licence row unknown) gets none."""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "k2"))
sys.path.insert(0, str(ROOT / "tests" / "k4"))

import test_k4_data as k4  # noqa: E402
from k2_fixtures import env_for, make_lab  # noqa: E402
from quantwright import cli  # noqa: E402
from quantwright.data import convert  # noqa: E402
from quantwright.lab import guard, hooks  # noqa: E402
from quantwright.lab.common import set_lab_keys  # noqa: E402

NOW = dt.datetime(2026, 12, 6, 9, 0, tzinfo=dt.timezone.utc)


def _lab_on(tmp_path: Path, licence: str | None) -> tuple[Path, dict]:
    """A lab whose data.lock pins one dataset added with `licence` (None: the user's own CSV, row unknown)."""
    env = env_for(tmp_path)
    home = Path(env["QWK_HOME"])
    raw = k4._raw_csv(tmp_path / "vendor.csv", k4.fx.bars_from_wall(k4.WALLS), k4.WALLS)
    m = convert.add(converter=k4._conv(tmp_path), input_file=raw, home=home, licence=licence)
    lab = make_lab(tmp_path / "lab")
    out = io.StringIO()
    assert cli.main(["data", "lock", m["ds_id"], "--lab", str(lab)], cli.Deps(home=home, out=out, err=out)) == 0
    return lab, env


def _h8(lab: Path, env: dict, now=NOW) -> str:
    return hooks.run("h8", json.dumps({"cwd": str(lab), "source": "startup"}), env, now)[1]


def test_a_firstrate_lab_gets_the_training_off_reminder_on_firstrates_licence(tmp_path):
    lab, env = _lab_on(tmp_path, "firstrate")
    out = _h8(lab, env)
    [line] = [l for l in out.splitlines() if l.startswith("Reminder")]
    assert "FirstRate Data" in line and "licence" in line and "Switch off model training" in line
    assert "§27.3" not in line and "TradingView" not in line
    assert "Reminder" not in _h8(lab, env, NOW + dt.timedelta(days=3))  # weekly, like TradingView's
    # a lock written before locks carried the licence row: the catalog's manifest still says FirstRate
    lock_path = lab / ".quant" / "data.lock"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    for e in lock.values():
        e.pop("licence_row", None)
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    assert "FirstRate Data" in _h8(lab, env, NOW + dt.timedelta(days=7))
    set_lab_keys(lab, {"tv_training_off": "yes"})  # the user said training is off in this assistant
    assert "Reminder" not in _h8(lab, env, NOW + dt.timedelta(days=30))


def test_the_reminders_command_saves_the_answer_in_a_lab_without_tradingview(tmp_path):
    lab, env = _lab_on(tmp_path, "firstrate")
    (lab / ".mcp.json").unlink(missing_ok=True)
    [line] = [l for l in _h8(lab, env).splitlines() if l.startswith("Reminder")]
    assert line.endswith("qwk lab guard install --training-off yes")
    code, text = guard.install(lab, training_off="yes", home=tmp_path / "home")
    assert code == 0 and text == ("Your answer (yes) is saved in .quant/lab.toml on this computer only.\n" + guard.NO_TV)
    assert not (lab / ".claude" / "settings.json").exists()
    assert "Reminder" not in _h8(lab, env, NOW + dt.timedelta(days=30))
    assert guard.install(lab, home=tmp_path / "home") == (0, guard.NO_TV)


def test_a_lab_on_the_users_own_csv_gets_no_reminder(tmp_path):
    lab, env = _lab_on(tmp_path, None)
    assert "Reminder" not in _h8(lab, env)


def test_tradingview_and_firstrate_each_get_their_own_reminder(tmp_path):
    lab, env = _lab_on(tmp_path, "firstrate")
    set_lab_keys(lab, {"tv_server": "tradingview"})
    reminders = [l for l in _h8(lab, env).splitlines() if l.startswith("Reminder")]
    assert len(reminders) == 2 and "§27.3" in reminders[0] and "FirstRate Data" in reminders[1]
