# SPDX-License-Identifier: MIT
"""The report's provenance section, its tries tree from the lab's log and its verify line."""
from __future__ import annotations

import importlib.util
import io
import json
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

import quantwright
from quantwright import artifact, cli
from quantwright.lab import graph, ideas

ROOT = Path(__file__).resolve().parents[2]
TPL = ROOT / "templates" / "artifact" / "tear-sheet.html"
_spec = importlib.util.spec_from_file_location("k4l_join", ROOT / "templates" / "artifact" / "join.py")
join_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(join_mod)
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "tests" / "k4"))
import k4_fixtures as fx  # noqa: E402


def _cli(args, home):
    out = io.StringIO()
    return cli.main(args, cli.Deps(home=home, out=out, err=out)), out.getvalue()


@pytest.fixture
def report(tmp_path, monkeypatch):
    """A lab with two studies (one retired), a look at hidden data and a freeze; a card; the report joined by join.py
    as the skill runs it, from inside the lab."""
    lab = tmp_path / "lab"
    lab.mkdir()
    monkeypatch.chdir(lab)
    quantwright.record("a1", study="old-idea", lab=lab)
    quantwright.record("a2", study="old-idea", lab=lab)
    ideas.retire(lab, "old-idea", "no edge after costs")
    graph.append(lab, "holdout_spend", {"study": "default", "by": "test"})
    graph.append(lab, "freeze", {"study": "default", "by": "test"})
    t = fx.trades_csv(lab / "t.csv", fx.sim_trades())
    for i in range(3):
        quantwright.record(f"v{i}", lab=lab)
    rid = quantwright.record("v3", trades=t, capital=1e5, mode=4, lab=lab)
    code, card_text = _cli(["card", "--json", rid, "--lab", str(lab)], tmp_path / "home")
    assert code == 0
    (lab / "card.json").write_text(card_text)
    code, foot = _cli(["artifact", "footer", str(lab / "card.json")], tmp_path / "home")
    assert code == 0
    (lab / "foot.html").write_text(foot.rstrip("\n"))
    assert join_mod.main([str(TPL), "foot.html", "card.json", "report.html", "--lab", str(lab)]) == 0
    return {"lab": lab, "html": lab / "report.html", "home": tmp_path / "home"}


def test_the_tries_tree_is_the_lab_log(report):
    doc = report["html"].read_text()
    tree = json.loads(artifact.TRIES_RX.search(doc).group(1))
    assert tree == json.loads(json.dumps(artifact.tries_tree(report["lab"])))
    by = {s["study"]: s for s in tree["studies"]}
    assert by["old-idea"]["logged"] == 2 and by["old-idea"]["versions"] == ["a1", "a2"]
    assert by["old-idea"]["kills"] == ["no edge after costs"]
    assert by["default"]["logged"] == 4 and by["default"]["versions"] == ["v0", "v1", "v2", "v3"]
    assert (by["default"]["spent_holdouts"], by["default"]["freezes"]) == (1, 1)
    assert 'data-section="provenance"' in doc and "<!--qw:tries-->" not in doc and "<!--qw:verify-->" not in doc


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the template's script")
def test_the_page_draws_the_tree(report):
    r = subprocess.run(["node", str(ROOT / "tests" / "k4l" / "run_tries.js"), str(report["html"]),
                        str(report["lab"] / "card.json")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["tries"] == 2
    assert "Study old-idea: N = 2 logged on your machine" in got["html"] and "Kills: no edge after costs" in got["html"]
    assert "Study default: N = 4 logged on your machine" in got["html"]


def test_the_verify_line_run_as_printed_passes(report):
    doc = report["html"].read_text()
    m = artifact.VERIFY_RX.search(doc)
    assert m and m.group(1) == "qwk artifact check report.html"
    argv = shlex.split(m.group(1))
    assert argv[0] == "qwk"
    code, out = _cli(argv[1:], report["home"])
    assert code == 0, out


def test_an_edited_verify_line_is_flagged(report):
    doc = report["html"].read_text().replace("qwk artifact check report.html", "qwk artifact check --skip report.html")
    report["html"].write_text(doc)
    code, out = _cli(["artifact", "check", "report.html"], report["home"])
    assert code != 0 and "The verify line was edited" in out


def test_without_the_lab_the_page_says_the_tree_is_not_available(tmp_path):
    doc = join_mod.join(TPL.read_text(), "<footer></footer>", "{}")
    assert json.loads(artifact.TRIES_RX.search(doc).group(1)) == {"schema": "qw-tries-1", "studies": None}
    assert 'id="qw-verify"' not in doc
