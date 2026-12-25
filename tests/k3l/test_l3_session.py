# SPDX-License-Identifier: MIT
"""`qwk session-align` on a CME file reads futures/cme_session.py, so each bar gets its trading day:
Globex opens at 18:00 ET (17:00 CT) the evening before, and Sunday-evening bars belong to Monday's session."""
from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "skills7"))

from helpers7 import NS, bars, write  # noqa: E402
from quantwright import cli  # noqa: E402

CT = ZoneInfo("America/Chicago")


def globex_week(sunday: dt.date, step_min: int = 30) -> list[int]:
    """Bar opens from Sunday 17:00 CT to Friday 16:00 CT, skipping the daily 16:00-17:00 CT halt (true UTC ns)."""
    out = []
    t = dt.datetime.combine(sunday, dt.time(17, 0), CT)
    stop = dt.datetime.combine(sunday + dt.timedelta(days=5), dt.time(16, 0), CT)
    while t < stop:
        if not (16 * 60 <= t.hour * 60 + t.minute < 17 * 60):
            out.append(int(t.timestamp()) * NS)
        t = (t.astimezone(dt.timezone.utc) + dt.timedelta(minutes=step_min)).astimezone(CT)
    return out


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err))
    return code, out.getvalue(), err.getvalue()


def test_sunday_evening_cme_bars_are_in_mondays_session(tmp_path):
    import numpy as np
    ts = np.array(globex_week(dt.date(2024, 1, 7)), dtype=np.int64)
    f = write(tmp_path / "es.parquet", bars(ts, 4800.0))
    code, out, err = run(["session-align", str(f), "--venue", "CME_GLOBEX", "--json"])
    r = json.loads(out)
    assert r["status"].startswith("constant") and r["constant_correction_hours"] == 0, r["status"]
    td = r["trading_days"]
    assert td["checked"] and td["count"] == 5 and td["bars_in_halt"] == 0
    assert td["first"][0] == {"session": "2024-01-08", "first_bar": "2024-01-07 23:00 UTC", "bars": 46}
    assert [x["session"] for x in td["first"]] == ["2024-01-08", "2024-01-09", "2024-01-10", "2024-01-11", "2024-01-12"]
    assert td["first"][1]["first_bar"] == "2024-01-08 23:00 UTC"  # Monday 17:00 CT opens Tuesday's session
    code, out, _ = run(["session-align", str(f), "--venue", "CME_GLOBEX"])
    assert "Sunday evening is Monday" in out


def test_a_closed_holiday_moves_the_evening_bars_to_the_next_business_day(tmp_path):
    import numpy as np
    # New Year's Day 2024 (Monday) is closed; the Sunday-evening bars of 31 Dec belong to Tuesday 2 Jan.
    ts = np.array([t for t in globex_week(dt.date(2023, 12, 31)) if t >= int(dt.datetime(2024, 1, 1, 17, 0, tzinfo=CT)
                                                                                  .timestamp()) * NS
                   or t < int(dt.datetime(2024, 1, 1, 0, 0, tzinfo=CT).timestamp()) * NS], dtype=np.int64)
    f = write(tmp_path / "es.parquet", bars(ts, 4800.0))
    r = json.loads(run(["session-align", str(f), "--venue", "CME_GLOBEX", "--json"])[1])
    td = r["trading_days"]
    assert td["first"][0]["session"] == "2024-01-02" and td["first"][0]["first_bar"] == "2023-12-31 23:00 UTC"
    assert td["bars_moved_past_a_closed_day"] > 0
