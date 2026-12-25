# SPDX-License-Identifier: MIT
"""`qwk weights hrp|erc|lw|1n` (information only), `qwk study new` and
`qwk artifact join`. Fixtures only; nothing leaves the machine."""
from __future__ import annotations

import datetime as dt
import io
import json
import re
from pathlib import Path

import numpy as np
import pytest

from quantwright import cli, weights

ROOT = Path(__file__).resolve().parents[2]


def qwk(argv, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, cli.Deps(out=out, err=err, stdin=stdin))
    return code, out.getvalue(), err.getvalue()


# ---------- weights, information only ----------

SIG = np.array([1.0, 2.0, 1.0, 1.0]) * 0.01
RHO = np.array([[1, .8, 0, 0], [.8, 1, 0, 0], [0, 0, 1, .8], [0, 0, .8, 1]])
COV = RHO * np.outer(SIG, SIG)
# Two clusters {A, B} and {C, D}. Inside {A, B} inverse variance gives 0.8 / 0.2 (variance 1.312 in units of 1e-4);
# {C, D} gives 0.5 / 0.5 (variance 0.9). The bisection splits 0.9 / 2.212 to {A, B} and 1.312 / 2.212 to {C, D}.
HRP = np.array([0.8 * 0.9, 0.2 * 0.9, 0.5 * 1.312, 0.5 * 1.312]) / 2.212


MILD = np.array([[1, .3, 0, 0], [.3, 1, 0, 0], [0, 0, 1, .3], [0, 0, .3, 1]]) * np.outer(SIG, SIG)


def returns_file(tmp_path: Path, t: int = 250, cov: np.ndarray = COV) -> Path:
    """Returns whose sample covariance is `cov` exactly (whitened noise times the Cholesky factor)."""
    z = np.random.default_rng(5).normal(size=(t, 4))
    q, _ = np.linalg.qr(z - z.mean(axis=0))
    r = q * np.sqrt(t - 1) @ np.linalg.cholesky(cov).T
    days = [(dt.date(2024, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(t)]
    doc = {name: {d: float(r[i, j]) for i, d in enumerate(days)} for j, name in enumerate("ABCD")}
    p = tmp_path / "returns.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def printed(out: str) -> np.ndarray:
    return np.array([float(x) for x in re.findall(r"^  [A-D]: ([0-9.]+)$", out, re.M)])


def test_hrp_reproduces_the_fixture_vector_and_sums_to_1(tmp_path):
    f = returns_file(tmp_path)
    _, m = weights.load(str(f))
    assert np.allclose(np.cov(m), COV, atol=1e-15)
    w = weights.hrp(m)
    assert np.allclose(w, HRP, atol=1e-12) and abs(w.sum() - 1) < 1e-12
    code, out, _ = qwk(["weights", "hrp", str(f), "--user-started", "--lab", str(tmp_path)])
    assert code == 0 and np.allclose(printed(out), HRP, atol=5e-5)
    assert "Information only" in out and "not a recommendation" in out


def test_erc_lw_and_1n_sum_to_1_and_erc_equalises_risk(tmp_path):
    f = returns_file(tmp_path)
    # minimum variance on COV wants B short (rho 0.8, twice A's volatility): refused, like `calc min-variance`
    code, _, err = qwk(["weights", "lw", str(f), "--user-started", "--lab", str(tmp_path / "other")])
    assert code == 2 and "negative weight" in err
    mild = returns_file(tmp_path / "mild", cov=MILD) if (tmp_path / "mild").mkdir() is None else None
    got = {}
    for meth in ("erc", "lw", "1n"):
        code, out, _ = qwk(["weights", meth, str(mild if meth == "lw" else f), "--user-started", "--lab", str(tmp_path)])
        assert code == 0 and "Information only" in out, out
        got[meth] = printed(out)
        assert abs(got[meth].sum() - 1) < 5e-4
    assert np.allclose(got["1n"], 0.25)
    w = weights.equal_risk(weights.load(str(f))[1])
    rc = w * (COV @ w)
    assert np.allclose(rc, rc.mean(), rtol=1e-6)
    # each method on the same rules is one more counted weight set (lw ran on other returns, same rule names)
    assert "Counted tries for this combination's weights: 3" in out


# ---------- study new ----------

def test_study_new_writes_the_five_files_and_a_pep_723_script_and_never_overwrites(tmp_path):
    import hashlib
    code, out, _ = qwk(["study", "new", "x", "--lab", str(tmp_path)])
    d = tmp_path / "research" / "x"
    assert code == 0
    for f in ("question.md", "kill.md", "predictions.md", "STUDY.md", "study.py", "study.json"):
        assert (d / f).is_file(), f
    q = (d / "question.md").read_text()
    assert "Decision on pass or fail" in q and "Pass if" in q and "Fail if" in q and "{name}" not in q
    script = (d / "study.py").read_text()
    block = re.search(r"^# /// script$\n(?:^#(?: .*)?$\n)+?^# ///$", script, re.M).group(0)
    assert '"numpy==' in block and "requires-python" in block
    man = json.loads((d / "study.json").read_text())
    assert man["env_lock_sha256"] == hashlib.sha256(block.encode()).hexdigest()
    (d / "question.md").write_text("my own question\n")
    code, out, _ = qwk(["study", "new", "x", "--lab", str(tmp_path)])
    assert code == 0 and "not overwritten" in out and "Wrote" not in out
    assert (d / "question.md").read_text() == "my own question\n"


def test_study_new_refuses_a_name_that_is_a_path(tmp_path):
    code, _, err = qwk(["study", "new", "../escape", "--lab", str(tmp_path)])
    assert code == 2 and "Nothing was written" in err and not (tmp_path / "escape").exists()


# ---------- artifact join: the same bytes as join.py ----------

ART = ROOT / "templates" / "artifact"


def _join_py(args):
    """join.py run as a script, importing the same quantwright this test process imports (the checkout, an editable
    install or the wheel), never an older copy installed in the venv: a script's own folder, not the cwd, leads its
    sys.path."""
    import os
    import subprocess
    import sys
    import quantwright
    pkg_root = str(Path(quantwright.__file__).resolve().parents[1])
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in (pkg_root, os.environ.get("PYTHONPATH")) if p))
    subprocess.run([sys.executable, str(ART / "join.py"), *map(str, args)], check=True, timeout=60, env=env)


@pytest.mark.parametrize("with_preview", [True, False])
def test_artifact_join_gives_the_bytes_join_py_gives(tmp_path, with_preview):
    prev = tmp_path / "preview.html"
    prev.write_text('<meta property="og:title" content="Sim card">\n' if with_preview else "", encoding="utf-8")
    (tmp_path / "want").mkdir()
    (tmp_path / "got").mkdir()
    # one file name for both: the verify line names the output file
    want, got = tmp_path / "want" / "out.html", tmp_path / "got" / "out.html"
    _join_py([ART / "tear-sheet.html", ART / "fixtures" / "footer.html", ART / "fixtures" / "card-sim.json", want, prev])
    code, out, err = qwk(["artifact", "join", str(ART / "fixtures" / "footer.html"), str(ART / "fixtures" / "card-sim.json"),
                          str(got), str(prev)])
    assert code == 0, err
    assert got.read_bytes() == want.read_bytes()


def test_artifact_join_with_a_lab_gives_join_py_s_tries_tree(tmp_path):
    import sys
    import quantwright
    sys.path.insert(0, str(ROOT / "tests" / "k2"))
    from k2_fixtures import make_lab
    lab = make_lab(tmp_path / "lab")
    quantwright.record("v0", "s", lab=lab)
    (tmp_path / "want").mkdir()
    (tmp_path / "got").mkdir()
    want, got = tmp_path / "want" / "out.html", tmp_path / "got" / "out.html"
    _join_py([ART / "tear-sheet.html", ART / "fixtures" / "footer.html", ART / "fixtures" / "card-sim.json", want,
              "--lab", lab])
    code, _, err = qwk(["artifact", "join", str(ART / "fixtures" / "footer.html"), str(ART / "fixtures" / "card-sim.json"),
                        str(got), "--lab", str(lab)])
    assert code == 0, err
    assert '"study": "s"' in got.read_text(encoding="utf-8")
    assert got.read_bytes() == want.read_bytes()


def test_artifact_join_refuses_a_card_with_a_closing_script_tag(tmp_path):
    bad = tmp_path / "card.json"
    bad.write_text('{"x": "</script>"}', encoding="utf-8")
    code, _, err = qwk(["artifact", "join", str(ART / "fixtures" / "footer.html"), str(bad), str(tmp_path / "o.html")])
    assert code == 2 and "Nothing was written" in err and not (tmp_path / "o.html").exists()
