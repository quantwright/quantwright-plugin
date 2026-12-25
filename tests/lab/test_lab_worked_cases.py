# SPDX-License-Identifier: MIT
"""The three worked lab cases, their steps and their keys.

The keys are computed from each case's definition by running its worked.py on its qwk sim market, so no key is typed
by hand. Nothing here writes a key inside the kit; the app's test checks lib/learn/answerKeys.ts against the file
learn/tools/build_lab.py writes.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "learn" / "tools"))
import build_lab as bl  # noqa: E402

from quantwright import sim  # noqa: E402

IDS = ["SIM-PLANTED", "SIM-ZERO", "SIM-REPLICATE"]
PUBLIC = {"planted_edge", "true_sharpe_annualised", "stated_sharpe_annualised", "rules_tried"}


@pytest.fixture(scope="module")
def keys():
    return bl.build_keys()


def test_three_cases_each_defined_in_full():
    doc = bl.lab_doc()
    assert [c["id"] for c in doc["cases"]] == IDS
    for c in doc["cases"]:
        s = c["sim"]
        assert set(s) == {"seed", "bars", "edge"}
        for line in (c["build"], c["holdout"]):
            a = shlex.split(line)
            assert a[:2] == ["qwk", "sim"]
            flags = dict(zip(a[2::2], a[3::2]))
            assert (int(flags["--seed"]), int(flags["--bars"]), float(flags["--edge"])) == (s["seed"], s["bars"], s["edge"])
            assert flags["--out"] == f"lab/{c['id']}/market"
        assert c["holdout"].endswith(" --holdout") and not c["build"].endswith("--holdout")
        assert c["rule"] and c["question"]
        for f in c["files"].values():
            assert (bl.LAB / f).exists(), f
        assert not [k for k in c if re.search("answer|key|truth", k, re.I)]
    assert len({c["sim"]["seed"] for c in doc["cases"]}) == 3
    assert bl.case("SIM-ZERO")["sim"]["edge"] == 0 and bl.case("SIM-PLANTED")["sim"]["edge"] > 0


def test_each_case_is_reproducible_from_its_seed(tmp_path):
    for c in bl.lab_doc()["cases"]:
        s = c["sim"]
        a, b = sim.market(s["seed"], s["bars"], s["edge"]), sim.market(s["seed"], s["bars"], s["edge"])
        for col in ("open", "high", "low", "close", "volume"):
            assert np.array_equal(a[col], b[col])
        for run in ("one", "two"):
            sim.build(s["seed"], tmp_path / run / c["id"], s["bars"], s["edge"])
        t1 = pq.read_table(tmp_path / "one" / c["id"] / "bars.parquet")
        t2 = pq.read_table(tmp_path / "two" / c["id"] / "bars.parquet")
        assert t1.equals(t2) and t1.num_rows == bl.cut(c)


def test_every_key_states_its_planted_truth(keys):
    assert list(keys) == IDS
    for cid, k in keys.items():
        assert bl.check_key(cid, k) == [], cid
    assert keys["SIM-PLANTED"]["has_edge"] is True and keys["SIM-PLANTED"]["found"] is True
    assert keys["SIM-ZERO"]["has_edge"] is False and keys["SIM-ZERO"]["best_visible_dsr"] < 0.95
    assert keys["SIM-REPLICATE"]["stated_sharpe_annualised"] == bl.case("SIM-REPLICATE")["stated"]["sharpe_annualised"]
    for k in keys.values():
        assert all(isinstance(v, (str, int, float, bool)) for v in k.values())  # flat, as the server sends it
        assert k["answer"].endswith("Synthetic, not real prices.") and "$" not in k["answer"]


def test_keys_are_computed_not_typed(keys):
    assert bl.build_keys() == keys  # the same seed gives the same key, twice


def test_must_fail_a_key_that_disagrees_with_its_case_is_caught(keys):
    planted = dict(keys["SIM-PLANTED"], has_edge=False)
    assert any("has_edge" in p for p in bl.check_key("SIM-PLANTED", planted))
    zero = dict(keys["SIM-ZERO"], best_visible_dsr=0.97)
    assert bl.check_key("SIM-ZERO", zero)
    rep = dict(keys["SIM-REPLICATE"], stated_holds=not keys["SIM-REPLICATE"]["stated_holds"])
    assert any("stated_holds" in p for p in bl.check_key("SIM-REPLICATE", rep))
    typed = dict(keys["SIM-PLANTED"], all_sharpe_annualised=1.27)  # a hand-typed "nice" number
    assert any("differs from the kit's computation" in p for p in bl.check_key("SIM-PLANTED", typed))


def test_the_textbook_value_matches_a_long_sim_market():
    """The closed form behind SIM-PLANTED's truth and SIM-REPLICATE's stated result, against 200,000 sim bars."""
    for edge in (0.05, 0.1):
        c = sim.market(777, 200_000, edge)["close"]
        r = np.diff(np.log(c))
        s = np.sign(r[:-1]) * r[1:]
        got = s.mean() / s.std(ddof=1) * math.sqrt(252)
        assert abs(got - bl.true_sharpe(edge, 252)) < 3 * math.sqrt(252 / len(s)), (edge, got)
    stated = bl.case("SIM-REPLICATE")["stated"]["sharpe_annualised"]
    assert abs(stated - bl.true_sharpe(0.05, 252)) < 5e-5


def test_the_planted_edge_is_found_reliably_and_zero_is_not():
    pl, c = bl.worked("SIM-PLANTED"), bl.case("SIM-PLANTED")
    seeds = range(70_000, 70_100)
    found = sum(pl.figures(sim.market(s, 2000, 0.1)["close"], bl.cut(c))["all"]["psr"] > 0.95 for s in seeds)
    false = sum(pl.figures(sim.market(s, 2000, 0.0)["close"], bl.cut(c))["all"]["psr"] > 0.95 for s in seeds)
    assert found >= 90 and false <= 15, (found, false)


# ---- the steps a learner runs ----

def _lab(tmp_path: Path) -> Path:
    """What init does: copy learn/lab/ to lab/ and build each case's visible market."""
    shutil.copytree(bl.LAB, tmp_path / "lab", ignore=shutil.ignore_patterns("__pycache__", "market"))
    for c in bl.lab_doc()["cases"]:
        s = c["sim"]
        sim.build(s["seed"], tmp_path / "lab" / c["id"] / "market", s["bars"], s["edge"])
    return tmp_path / "lab"


def _look(lab: Path, c: dict) -> None:
    """The one hold-out look's file (as `qwk sim --holdout` writes it, without logging a look in a test)."""
    s = c["sim"]
    a = sim.market(s["seed"], s["bars"], s["edge"])
    sim._write({k: v[bl.cut(c):] for k, v in a.items()}, lab / c["id"] / "market" / "holdout.parquet")


def _run(path: Path, cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT), "QWK_LAB_REEXEC": "1"}
    return subprocess.run([sys.executable, str(path)], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


def _nums(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"-?\d+\.\d{3,4}", text)]


def test_worked_steps_print_what_the_key_holds(tmp_path, keys):
    lab = _lab(tmp_path)
    for c in bl.lab_doc()["cases"]:
        _look(lab, c)
        out = _run(lab / c["files"]["worked"], tmp_path)
        assert out.returncode == 0, out.stderr
        assert "synthetic, not market data" in out.stdout and "$" not in out.stdout
        printed, k = _nums(out.stdout), keys[c["id"]]
        secret = [v for f, v in k.items() if isinstance(v, float) and f not in PUBLIC and not f.endswith("_bars")]
        for v in secret:
            assert any(abs(p - v) <= 6e-4 for p in printed), (c["id"], v, out.stdout)


def test_worked_steps_before_the_look_say_to_take_it(tmp_path):
    lab = _lab(tmp_path)
    out = _run(lab / "SIM-ZERO" / "worked.py", tmp_path)
    assert out.returncode == 0 and "take your one hold-out look" in out.stdout


def test_steps_refuse_a_market_built_with_another_edge(tmp_path):
    lab = _lab(tmp_path)
    shutil.rmtree(lab / "SIM-PLANTED" / "market")
    sim.build(1101, lab / "SIM-PLANTED" / "market", 2000, 0.0)  # the old `qwk sim --seed <seed>` line: no edge
    out = _run(lab / "SIM-PLANTED" / "worked.py", tmp_path)
    assert out.returncode != 0 and "not this case's" in out.stderr


def test_faded_files_are_current_and_stop_at_the_first_blank(tmp_path):
    assert bl.faded(check=True) == 0
    lab = _lab(tmp_path)
    for c in bl.lab_doc()["cases"]:
        w = (bl.LAB / c["files"]["worked"]).read_text(encoding="utf-8")
        f = (bl.LAB / c["files"]["faded"]).read_text(encoding="utf-8")
        assert f.count('= todo("') == w.count("# faded:") >= 2
        assert f.startswith("# SPDX-License-Identifier: MIT") and "faded version:" in f
        out = _run(lab / c["files"]["faded"], tmp_path)
        assert out.returncode != 0 and "TODO(human):" in out.stderr


def test_must_fail_a_stale_faded_file_is_caught(tmp_path, monkeypatch):
    lab = tmp_path / "lab"
    shutil.copytree(bl.LAB, lab, ignore=shutil.ignore_patterns("__pycache__", "market"))
    p = lab / "SIM-ZERO" / "faded.py"
    p.write_text(p.read_text(encoding="utf-8").replace('todo("the rule with the highest visible Sharpe.")', "max(tried)"))
    monkeypatch.setattr(bl, "LAB", lab)
    monkeypatch.setattr(bl, "KIT", tmp_path)
    assert bl.faded(check=True) == 1


# ---- no key in the kit ----

def _needles(keys: dict, figures: bool = True) -> list[str]:
    """The text a stored key would leave: each answer, and each measured figure with four decimals.

    0.9999 is left out: it is a probability's ceiling at four places and appears in unrelated maths.
    """
    out = []
    for k in keys.values():
        for f, v in k.items():
            if isinstance(v, str):
                out.append(v)
            elif (figures and isinstance(v, float) and f not in PUBLIC and repr(v) != "0.9999"
                  and re.fullmatch(r"-?\d+\.\d{4}", repr(v))):
                out.append(repr(v))
    return out


def _holding(root: Path, needles: list[str]) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if not p.is_file() or {".git", "__pycache__", ".venv", ".pytest_cache", "dist"} & set(p.parts):
            continue
        if p.suffix in {".parquet", ".png", ".jpg", ".gif", ".mp4", ".pdf", ".zip", ".whl", ".gz"}:
            continue
        try:
            t = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if any(n in t for n in needles):
            hits.append(p.relative_to(root).as_posix())
    return hits


def test_no_key_anywhere_in_the_kit(keys):
    """Answers: nowhere in the kit. Four-place figures: nowhere in the learning, skill, template and hook files, where a
    copied key would land (across the whole kit they collide by chance with unrelated test vectors)."""
    assert len(_needles(keys, figures=False)) == 3
    assert _holding(ROOT, _needles(keys, figures=False)) == []
    needles = _needles(keys)
    assert len(needles) >= 12
    for d in ("learn", "skills", "templates", "hooks"):
        assert _holding(ROOT / d, needles) == [], d


def test_must_fail_a_planted_key_in_a_lab_file_is_found(tmp_path, keys):
    lab = tmp_path / "lab"
    shutil.copytree(bl.LAB, lab, ignore=shutil.ignore_patterns("__pycache__", "market"))
    doc = json.loads((lab / "cases.json").read_text(encoding="utf-8"))
    planted = copy.deepcopy(doc)
    planted["cases"][1]["note"] = f"best of 40: {keys['SIM-ZERO']['best_visible_dsr']!r} deflated"
    (lab / "cases.json").write_text(json.dumps(planted), encoding="utf-8")
    assert _holding(tmp_path, _needles(keys)) == ["lab/cases.json"]


def test_keys_are_never_written_inside_the_kit(tmp_path):
    with pytest.raises(SystemExit, match="never go inside the kit"):
        bl.write_keys(ROOT / "learn" / "lab" / "keys.json")
    assert not (ROOT / "learn" / "lab" / "keys.json").exists()
