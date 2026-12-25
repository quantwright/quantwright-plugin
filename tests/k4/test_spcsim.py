# SPDX-License-Identifier: MIT
"""The weekly control chart's false-alarm simulation. The chart stays hidden on cards."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import k4_fixtures as fx
from quantwright import card, spcsim

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "vectors" / "spc" / "arl0-limits.json"
B = 52


@pytest.fixture(scope="module")
def fam():
    return spcsim.family(1500, seed0=spcsim.SEED0)


@pytest.fixture(scope="module")
def fresh():
    return spcsim.family(1500, seed0=spcsim.SEED0 + 100_000)


def test_at_1b_231_known_limits_arl0_matches_normal_theory(fam):
    z = spcsim.standardise(fam, B, known=True)
    got, se = spcsim.arl0(z, 3.0), spcsim.arl0_se(z, 3.0)
    assert abs(got - spcsim.theory_arl0(3.0)) < 4 * se, (got, se)


def test_at_1b_231_family_has_at_least_104_watched_weeks(fam):
    assert fam.shape[1] - 104 >= 104


def test_at_1b_231_calibrated_limits_hit_their_target_on_fresh_markets(fam, fresh):
    z_fit, z_new = spcsim.standardise(fam, B), spcsim.standardise(fresh, B)
    for target in (104, 260):
        L = spcsim.limit_for(z_fit, target)
        se = spcsim.arl0_se(z_new, L)
        assert abs(spcsim.arl0(z_new, L) - target) < 5 * se, (target, L)


def test_at_1b_231_the_old_3_sigma_rule_does_not_hit_370(fresh):
    """The old chart took 3 sigma from a short in-sample window; frozen from 26 weeks it alarms far too often."""
    z = spcsim.standardise(fresh, 26)
    assert spcsim.arl0(z, spcsim.OLD_L) < 0.6 * spcsim.theory_arl0(3.0)


def test_at_1b_231_estimated_limits_are_wider_than_the_textbook_ones(fam):
    for b in (26, 52):
        assert spcsim.limit_for(spcsim.standardise(fam, b), 260) > spcsim.theory_limit(260)


def test_at_1b_231_delay_is_monotone_in_shift_size(fam):
    L = spcsim.limit_for(spcsim.standardise(fam, B), 260)
    means = [spcsim.delay(spcsim.standardise(fam, B, shift=s), L)["mean"] for s in spcsim.SHIFTS]
    assert all(a > b for a, b in zip(means, means[1:])), means


def test_at_1b_231_shipped_file_regenerates_identically_and_names_the_kit_sha():
    v = json.loads(SHIPPED.read_text())
    assert re.fullmatch(r"[0-9a-f]{40}", v["kit_sha"])
    assert v["generator"]["hidden_on_cards"] is True
    assert SHIPPED.read_text() == json.dumps(spcsim.build(v["kit_sha"]), indent=1, sort_keys=True) + "\n"


def test_at_1b_231_shipped_delays_are_monotone_in_shift_and_in_limit():
    d = json.loads(SHIPPED.read_text())["delay"]
    for t in d:
        m = [d[t]["by_shift"][str(s)]["mean"] for s in spcsim.SHIFTS]
        assert all(a > b for a, b in zip(m, m[1:])), (t, m)
    for s in spcsim.SHIFTS:
        m = [d[str(t)]["by_shift"][str(s)]["mean"] for t in spcsim.TARGETS]
        assert all(a <= b for a, b in zip(m, m[1:])), (s, m)


def test_the_card_still_has_no_spc(tmp_path):
    t = fx.trades_csv(tmp_path / "trades.csv", fx.sim_trades())
    c = card.build(t, capital=1e5, lab=tmp_path)
    assert "spc" not in c["series"]


def test_at_1b_231_shipped_limit_gives_arl0_of_at_least_370_on_fresh_seeds(fresh):
    shipped = json.loads(SHIPPED.read_text())["shipped"]
    assert shipped["copy"] == spcsim.COPY == "If nothing changed, a false alarm about once in 7 years of weekly checks."
    z = spcsim.standardise(fresh, shipped["baseline_weeks"])
    assert spcsim.arl0(z, shipped["L"]) >= 370, shipped["L"]
