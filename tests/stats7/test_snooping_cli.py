# SPDX-License-Identifier: MIT
"""`qwk snooping grid` and `qwk snooping control` print the checks as information lines, from a CSV
grid or from the versions logged in a study; and the shipped vectors pin the grid tests and the control."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli, records, snooping, vectors

ROOT = Path(__file__).resolve().parents[2]
BANNED = ("certificate", "uncontaminated", "verified safe", "certified", "guaranteed")


def _cli(args):
    out, err = io.StringIO(), io.StringIO()
    return cli.main(args, cli.Deps(out=out, err=err)), out.getvalue(), err.getvalue()


def _grid_csv(p, k=5, t=250, planted=2):
    m = np.random.default_rng(31).normal(0.0, 0.01, (t, k))
    m[:, planted] += 0.004
    p.write_text(",".join(f"v{j}" for j in range(k)) + "\n" + "\n".join(",".join(f"{x:.8f}" for x in r) for r in m) + "\n")
    return m


def test_grid_prints_every_check_as_information(tmp_path):
    m = _grid_csv(tmp_path / "g.csv")
    code, out, _ = _cli(["snooping", "grid", "--matrix", str(tmp_path / "g.csv"), "--draws", "300"])
    assert code == 0
    lines = out.strip().splitlines()
    assert lines[0].startswith("Data-snooping checks on 5 versions over 250 periods.") and snooping.INFO in lines[0]
    for start in ("Stationary bootstrap (Politis-Romano): 300 draws, mean block 10 periods, seed 7.",
                  "White's Reality Check: p < 0.0033, the chance that the best of 5 versions",
                  "Hansen's SPA (consistent): p < 0.0033 (lower < 0.0033, upper < 0.0033).",
                  "Romano-Wolf stepdown at 5% familywise: 1 of 5 versions still above zero", "Model Confidence Set at 90%",
                  "Haircut Sharpe of the best version (v2), annualised at 252 periods a year"):
        assert any(line.startswith(start) for line in lines), start
    assert not any(w in out.lower() for w in BANNED)
    code, js, _ = _cli(["snooping", "grid", "--matrix", str(tmp_path / "g.csv"), "--draws", "300", "--json"])
    got = json.loads(js)
    assert got["labels"] == [f"v{j}" for j in range(5)]
    ref = snooping.grid_report(np.round(m, 8), draws=300)
    assert got["romano_wolf"]["p_adjusted"] == ref["romano_wolf"]["p_adjusted"] and got["romano_wolf"]["stands"] == [2]


@pytest.mark.parametrize("second, said", [
    (-0.002, "Model Confidence Set at 90%: of 3 versions, only the best itself, a, is left."),
    (0.003, "Model Confidence Set at 90%: 2 of 3 versions can't be told apart from the best: a, b.")])
def test_the_confidence_set_line_says_one_left_and_two_left_apart(tmp_path, second, said):
    z = np.random.default_rng(1).normal(0, 0.001, (400, 3))
    np.savetxt(tmp_path / "g.csv", z + [0.003, second, -0.003], delimiter=",", header="a,b,c", comments="")
    code, out, _ = _cli(["snooping", "grid", "--matrix", str(tmp_path / "g.csv"), "--draws", "300"])
    assert code == 0 and said in out.splitlines()


def test_grid_from_the_versions_logged_in_a_study(tmp_path):
    rng = np.random.default_rng(4)
    for k in range(3):
        p = tmp_path / f"t{k}.csv"
        lines = ["entry_ts,exit_ts,side,qty,entry_price,exit_price,symbol"]
        for d in np.busday_offset("2023-01-02", np.arange(120), roll="forward"):
            lines.append(f"{d}T15:00:00,{d}T16:00:00,long,1,100,{100 + rng.normal(0.05 * (k == 0), 1):.4f},SIMSTOCK")
        p.write_text("\n".join(lines) + "\n")
        records.record(f"v{k}", "s", trades=p, capital=10000, mode=3, lab=tmp_path)
    code, out, _ = _cli(["snooping", "grid", "--study", "s", "--lab", str(tmp_path), "--draws", "200"])
    assert code == 0 and out.startswith("Data-snooping checks on 3 versions over 120 periods.")


def test_one_version_or_a_bad_file_is_refused(tmp_path):
    _grid_csv(tmp_path / "one.csv", k=1, planted=0)
    code, out, err = _cli(["snooping", "grid", "--matrix", str(tmp_path / "one.csv")])
    assert code == 2 and "at least two versions" in err and out == ""
    (tmp_path / "bad.csv").write_text("a,b\n1,x\n")
    code, _, err = _cli(["snooping", "grid", "--matrix", str(tmp_path / "bad.csv")])
    assert code == 2 and "isn't a number" in err and "Nothing was computed." in err
    code, _, err = _cli(["snooping", "grid", "--study", "empty", "--lab", str(tmp_path)])
    assert code == 2 and "at least two versions" in err


def test_control_from_positions_and_asset_returns(tmp_path):
    rng = np.random.default_rng(41)
    a = rng.normal(0.0, 0.01, 400)
    pos = (rng.random(400) < 0.3).astype(int)
    p = tmp_path / "c.csv"
    p.write_text("position,asset_return\n" + "\n".join(f"{q},{x:.8f}" for q, x in zip(pos, a)) + "\n")
    code, out, _ = _cli(["snooping", "control", "--file", str(p), "--shuffles", "50"])
    assert code == 0 and out.startswith("Mechanism control: the same signal with its timing shuffled")
    assert snooping.INFO in out and "shows no clear edge" in out
    code, js, _ = _cli(["snooping", "control", "--file", str(p), "--shuffles", "50", "--json"])
    assert json.loads(js)["shuffles"] == 50
    (tmp_path / "d.csv").write_text("pos,ret\n1,0.1\n")
    code, _, err = _cli(["snooping", "control", "--file", str(tmp_path / "d.csv")])
    assert code == 2 and "position and asset_return" in err


def test_the_shipped_snooping_vectors_match_and_an_edit_is_named(tmp_path):
    for name in ("snooping-null", "snooping-planted", "negative-control"):
        v = json.loads((ROOT / "vectors" / f"{name}.json").read_text())
        got = json.loads(json.dumps(vectors.compute(v["statistic"], v["input"])))
        assert vectors._close(got, v["expected"], v["tolerance"]), name
    planted = json.loads((ROOT / "vectors" / "snooping-planted.json").read_text())["expected"]
    assert planted["reality_check_p"] == 0.0 and 2 in planted["mcs_kept"] and planted["haircut_best"] == 2
    v = json.loads((ROOT / "vectors" / "snooping-planted.json").read_text())
    v["expected"]["spa_p_upper"] += 0.002  # one bootstrap draw out of 500
    (tmp_path / "snooping-planted.json").write_text(json.dumps(v))
    bad = vectors.check_dir(tmp_path)
    assert len(bad) == 1 and bad[0].startswith("snooping-planted.json: snooping_grid.spa_p_upper expected")
