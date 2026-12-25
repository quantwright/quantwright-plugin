# SPDX-License-Identifier: MIT
"""The session template's halt, DST weeks, holiday closes and early halts, and ES rolls."""
import datetime as dt
import importlib.util
from pathlib import Path

import pytest

import cme_session as C

D = dt.date


def test_halt_moves_with_us_dst():
    assert C.HALT == ("17:00", "18:00")
    assert C.halt_utc(D(2024, 1, 10)) == ("22:00", "23:00")
    assert C.halt_utc(D(2024, 7, 10)) == ("21:00", "22:00")


@pytest.mark.parametrize("y,us_start,us_end,eu_start,eu_end", [
    (2015, D(2015, 3, 8), D(2015, 11, 1), D(2015, 3, 29), D(2015, 10, 25)),
    (2020, D(2020, 3, 8), D(2020, 11, 1), D(2020, 3, 29), D(2020, 10, 25)),
    (2024, D(2024, 3, 10), D(2024, 11, 3), D(2024, 3, 31), D(2024, 10, 27)),
    (2025, D(2025, 3, 9), D(2025, 11, 2), D(2025, 3, 30), D(2025, 10, 26)),
])
def test_dst_shift_dates(y, us_start, us_end, eu_start, eu_end):
    assert C.dst_changes(y) == {"us_start": us_start, "us_end": us_end, "eu_start": eu_start, "eu_end": eu_end}


def test_holidays_2024():
    h = C.holidays(2024)
    assert h[D(2024, 1, 1)] == "closed"
    assert h[D(2024, 3, 29)] == "closed"          # Good Friday
    assert h[D(2024, 12, 25)] == "closed"
    for d in (D(2024, 1, 15), D(2024, 2, 19), D(2024, 5, 27), D(2024, 6, 19), D(2024, 7, 4), D(2024, 9, 2),
              D(2024, 11, 28)):
        assert h[d] == "13:00", d
    assert h[D(2024, 11, 29)] == "13:15" and h[D(2024, 12, 24)] == "13:15"


def test_observed_rules_and_exceptions():
    assert C.holidays(2021)[D(2021, 7, 5)] == "13:00"     # 4 July on a Sunday
    assert C.holidays(2022)[D(2022, 12, 26)] == "closed"  # Christmas on a Sunday
    assert D(2021, 6, 18) not in C.holidays(2021)          # Juneteenth only from 2022
    assert "mourning" in C.holidays(2025)[D(2025, 1, 9)]
    assert C.easter(2019) == D(2019, 4, 21)


def test_es_rolls_2015_2025():
    rolls = {r["contract"]: r for r in C.roll_calendar(2015, 2025)}
    assert len(rolls) == 44
    assert rolls["ESH24"]["expiry"] == D(2024, 3, 15) and rolls["ESH24"]["roll"] == D(2024, 3, 7)
    assert rolls["ESZ15"]["expiry"] == D(2015, 12, 18) and rolls["ESZ15"]["roll"] == D(2015, 12, 10)
    assert rolls["ESU20"]["expiry"] == D(2020, 9, 18) and rolls["ESU20"]["roll"] == D(2020, 9, 10)
    for r in rolls.values():
        assert r["expiry"].weekday() == 4 and r["roll"] < r["expiry"]


def test_pine_table_is_current():
    assert (Path(C.__file__).with_name("cme-session.pine")).read_text(encoding="utf-8") == C.write_pine()


@pytest.mark.skipif(importlib.util.find_spec("exchange_calendars") is None,
                    reason="exchange_calendars not installed: the calendar cross-check runs in kit CI")
def test_against_exchange_calendars():  # pragma: no cover - needs the dependency
    import exchange_calendars as xc
    cal = xc.get_calendar("CMES")
    for d, v in C.template(2015, 2025)["holidays"].items():
        if v == "closed" and d.weekday() < 5:
            assert not cal.is_session(d.isoformat()), d
