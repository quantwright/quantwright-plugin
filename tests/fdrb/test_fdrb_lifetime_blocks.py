# SPDX-License-Identifier: MIT
"""Every e-value on the court uses the same blocks.

A freeze's e-value for the lifetime check (court.freeze_log_e, courtintake.lifetime_log_e) reads the freeze's b-week
blocks, the blocks intake_state and settle_week read: on-time weeks summed into b-week blocks, a block counted once its
closing week settles. With b = 1 (every older freeze) it is the weekly walk, byte-identical to before. Must-fail (shown
red once): lifetime_log_e ignoring b fails the shipped court-lifetime vectors. Synthetic data only."""
from __future__ import annotations

import json
from pathlib import Path

from quantwright import court, courtintake, vectors

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "vectors"
INTAKE = json.loads((SHIPPED / "court-intake" / "intake.json").read_text())
LIFETIME = json.loads((SHIPPED / "court-lifetime" / "lifetime.json").read_text())


def _weekly(f, weeks):
    return [{"x_y": w["net_sum"], "x_k": w["k"], "z_y": w["baseline_sum"], "z_k": w["k"]}
            for w in sorted(weeks, key=lambda w: w["iso_week"]) if not w["late"]]


def test_b1_is_the_weekly_walk_and_an_older_row_reads_the_same():
    for sc in INTAKE["input"]["scenarios"]:
        f = courtintake.frozen_from_row(sc["row"])
        for bar in (court.LN40, 9.0):
            weekly = court.freeze_log_e(f, _weekly(f, sc["weeks"]), bar)
            assert courtintake.lifetime_log_e(sc["row"], sc["weeks"], sc["now"], bar) == weekly
            assert courtintake.lifetime_log_e(dict(sc["row"], block_weeks=1), sc["weeks"], sc["now"], bar) == weekly


def test_at_ln40_the_e_value_is_read_at_the_blocks_settle_week_sets_its_flags():
    for b in (1, 2, 4):
        for c in [c for c, n in zip(LIFETIME["input"]["cases"], LIFETIME["generator"]["cases"]) if n.startswith(f"b{b}-")]:
            f = courtintake.frozen_from_row(c["row"])
            acc, zs, bs = court.new_acc(), None, None
            for wk, net, k, base, _ in courtintake._blocks(f, sorted(c["weeks"], key=lambda w: w["iso_week"]), c["now"]):
                acc = court.settle_week(f, acc, wk, net, k, base, k)
                zs = acc["x"] if acc["zero"] in (None, wk) else zs
                bs = acc["z"] if acc["base"] in (None, wk) else bs
            zs, bs = zs or acc["x"], bs or acc["z"]
            want = min(court.log_e(zs, 0.0, 1, f["rho_x"], f["s2_bt"])["logE"],
                       court.log_e(bs, 0.0, 1, f["rho_z"], f["s2z_bt"])["logE"])
            assert courtintake.lifetime_log_e(c["row"], c["weeks"], c["now"]) == want


def test_b_changes_the_e_value_and_an_open_block_is_not_counted():
    names = LIFETIME["generator"]["cases"]
    c = LIFETIME["input"]["cases"][names.index("b2-true")]
    weekly = courtintake.lifetime_log_e(dict(c["row"], block_weeks=1), c["weeks"], c["now"])
    assert courtintake.lifetime_log_e(c["row"], c["weeks"], c["now"]) != weekly
    f = courtintake.frozen_from_row(c["row"])
    open_block = court.block_index(c["weeks"][-1]["iso_week"], 2)
    closed = [w for w in c["weeks"] if court.block_index(w["iso_week"], 2) != open_block]
    assert court.closing_week(c["weeks"][-1]["iso_week"], 2) != c["weeks"][-1]["iso_week"]
    assert len(closed) == len(c["weeks"]) - 1
    assert courtintake.lifetime_log_e(c["row"], closed, c["now"], 99.0) == \
        courtintake.lifetime_log_e(c["row"], c["weeks"], c["now"], 99.0)


def test_a_day_one_freeze_has_no_e_value():
    c = LIFETIME["input"]["cases"][0]
    assert courtintake.lifetime_log_e(dict(c["row"], c=-0.05), c["weeks"], c["now"]) is None


def test_shipped_lifetime_and_block_freeze_vectors_match():
    assert [p for p in vectors.check_dir(SHIPPED) if "lifetime" in p or "freeze-b" in p] == []
    assert {v["block_weeks"] for v in [json.loads(p.read_text())["input"] for p in (SHIPPED / "court").glob("freeze-b*.json")]} == {2, 4}
