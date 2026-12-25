# SPDX-License-Identifier: MIT
"""rules/pine.md, learn-map slugs, the learn modes, ENB, the budget default, user-started weights and mode-2 text in artifacts."""
import io
import json
import re
import shutil

import numpy as np
import pytest

from helpers_k5 import ROOT, card_fixture, frontmatter, mutated, render
import join as join_mod
from quantwright import artifact, card, cli, weights

# The lesson folders in the course (app repo, branch s/l7, course/lessons/<slug>/index.html), read 2 Dec.
COURSE_SLUGS = set("""backtest-capstone bands bell-curve benchmarks best-of-many black-scholes bootstrap claim-check compounding
confluences correlation costs data-quality drawdown engine expectancy fair-value-gaps fat-tails forward-pricing forward-test
forwards-options getting-in greeks held-out how-we-test htf-filter hypothesis-tests ideas-capstone implied-vol liquidity-sweeps
look-ahead ma-cross macd market-structure markets-and-prices monte-carlo opening-range option-bounds-parity options-binomial
options-capstone options-testing order-blocks orders out-of-sample overfitting position-sizing prev-day-levels probability
random-walks regression-basics research-workflow returns risk-limits robustness rsi ruin sample-size sampling-error sessions
sharpe simulation survivorship time-value-bonds volatility vwap what-is-a-backtest what-quants-do""".split())


def _cli(args):
    out = io.StringIO()
    code = cli.main(args, cli.Deps(out=out, err=out))
    return code, out.getvalue()


# ---- rules/pine.md ----
def test_pine_rules_hold_each_rule():
    t = (ROOT / "templates/lab/rules/pine.md").read_text()
    for must in ("it bans accounts for automated optimisation", "solutions/43000674726", "built-in or open-source",
                 "Walk-forward", "5,000 rows", "mode 1", "mode 2", "won't match your TradingView chart"):
        assert must in t, must
    assert "Do not save TradingView results" in t


def test_every_card_metric_has_a_definition_id_and_a_course_lesson():
    m = json.loads((ROOT / "learn/learn-map.json").read_text())["metrics"]
    keys = set(card_fixture()["metrics"]) | {k for k, *_ in artifact.PREVIEW_METRICS}
    for k in keys:
        assert m[k]["definition"] == f"def-{k}", k
    for k, v in m.items():
        assert v["lesson"] is None or v["lesson"] in COURSE_SLUGS, (k, v["lesson"])
    assert [k for k, v in m.items() if v["lesson"] is None] == ["regime"]  # no built lesson yet: listed in the report


def test_must_fail_a_guessed_lesson_slug_is_caught():
    m = json.loads((ROOT / "learn/learn-map.json").read_text())["metrics"]
    m["sharpe"]["lesson"] = "sharpe-ratio"  # the old guess
    assert m["sharpe"]["lesson"] not in COURSE_SLUGS


# ---- the learn modes, the budget default ----
def test_learn_skill_offers_both_modes_and_keeps_the_answer_back():
    t = (ROOT / "skills/learn/SKILL.md").read_text()
    assert "mistake lab" in t and "no hints" in t and "keep your own answer until they have committed one" in t
    assert len(frontmatter(ROOT / "skills/learn/SKILL.md")["description"]) <= 300


# ---- ENB ----
def _returns(path, rho, n=200, seed=3, k=2):
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 0.01, n)
    rows = {}
    for i in range(k):
        x = rho * base + np.sqrt(1 - rho ** 2) * rng.normal(0, 0.01, n) if i else base
        rows[f"r{i}"] = {f"2024-{j // 28 + 1:02d}-{j % 28 + 1:02d}": float(v) for j, v in enumerate(x)}
    path.write_text(json.dumps(rows))
    return rows


def test_enb_matches_the_two_rule_closed_form(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.6)
    names, m = weights.load(str(p))
    r = np.corrcoef(m)[0, 1]
    assert abs(weights.enb(m) - 2 / (1 + r * r)) < 1e-9  # eigenvalues are 1 +- r
    code, out = _cli(["weights", "enb", str(p)])
    assert code == 0 and f"{2 / (1 + r * r):.2f} of 2 rules" in out


def test_enb_of_identical_rules_is_one(tmp_path):
    p = tmp_path / "r.json"
    rows = _returns(p, 0.0)
    rows["r1"] = dict(rows["r0"])
    p.write_text(json.dumps(rows))
    assert abs(weights.enb(weights.load(str(p))[1]) - 1.0) < 1e-9


def test_enb_computes_on_few_shared_days_and_says_so(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.3, n=20)
    code, out = _cli(["weights", "enb", str(p)])
    assert code == 0 and "of 2 rules" in out and "Only 20 shared days" in out


def test_enb_is_not_in_skill_text():
    assert "qwk weights enb" in (ROOT / "skills/combine/SKILL.md").read_text()


# ---- weights ----
def test_weights_need_a_named_objective_and_nothing_else(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.3, k=3)
    code, out = _cli(["weights", "calc", str(p), "--objective", "min-variance", "--lab", str(tmp_path)])
    assert code == 0 and "in-sample arithmetic" in out and "tries for this combination's weights: 1 " in out
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["weights", "calc", str(p)])  # no default objective


def test_min_variance_matches_the_closed_form_and_is_labelled(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.3, k=3)
    names, m = weights.load(str(p))
    cov = np.cov(m)
    w = np.linalg.solve(cov, np.ones(3))
    w /= w.sum()
    code, out = _cli(["weights", "calc", str(p), "--objective", "min-variance", "--user-started", "--lab", str(tmp_path)])
    assert code == 0 and "in-sample arithmetic; not a recommendation" in out
    got = [float(re.search(rf"{n}: (-?[\d.]+)", out).group(1)) for n in names]
    assert np.allclose(got, w, atol=1e-4)
    assert [out.index(n) for n in names] == sorted(out.index(n) for n in names)  # the order given, not by return
    bare = out.replace("not a recommendation", "")
    assert not re.search(r"best|optimal|recommend|should|advice", bare, re.I)


def test_each_distinct_objective_and_weight_set_is_one_try(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.3, k=3)
    run = lambda o: _cli(["weights", "calc", str(p), "--objective", o, "--user-started", "--lab", str(tmp_path)])[1]  # noqa: E731
    assert "tries for this combination's weights: 1 " in run("min-variance")
    assert "weights: 1 " in run("min-variance")  # the same set again counts nothing
    assert "weights: 2 " in run("equal-risk")
    q = tmp_path / "other.json"
    _returns(q, 0.5, k=3, seed=9)  # another combination of rules counts on its own
    assert "weights: 2 " in run("equal-risk") and weights.count_try(tmp_path, ["x", "y"], "equal-risk", np.array([.5, .5])) == 1


def test_equal_risk_contributions_are_equal(tmp_path):
    p = tmp_path / "r.json"
    _returns(p, 0.4, k=3)
    _, m = weights.load(str(p))
    w = weights.equal_risk(m)
    rc = w * (np.cov(m) @ w)
    assert abs(w.sum() - 1) < 1e-9 and np.allclose(rc, rc[0], rtol=1e-6)


# ---- mode-2 text in artifacts ----
def _mode2(**kw):
    c = card_fixture()
    c.update(mode=2, grade="C", verdict="Not enough trades to tell", mode2_share_text=True)
    c.update(kw)
    return card.apply_mode(c)


def _page(c):
    text = card.dumps(c)
    return join_mod.join((ROOT / "templates/artifact/tear-sheet.html").read_text(), artifact.footer(text), text,
                         artifact.preview_meta(text))


def test_mode2_page_has_grade_verdict_and_metrics_as_text_and_passes_the_check(tmp_path):
    c = _mode2()
    r = render(c, tmp_path)
    assert r["slots"]["grade"] == "C" and r["slots"]["verdict"] == "Not enough trades to tell"
    assert r["out"]["mode"] == 2 and r["mode2_hidden"] is False and not any(r["charts"].values())
    html = _page(c)
    assert 'content="Grade: C; Verdict: Not enough trades to tell; Sharpe: 0.83;' in html
    assert html.count('<meta name="description"') == 1 and html.count('<meta property="og:description"') == 1
    assert artifact.check_text(html) == []
    assert "<svg" not in html.split('id="qw-render"')[0]


def test_other_modes_have_no_preview_and_hide_the_section(tmp_path):
    c = card_fixture()
    assert artifact.preview_meta(card.dumps(c)) == ""
    assert render(c, tmp_path)["mode2_hidden"] is True


def test_must_fail_a_mode2_chart_in_a_shared_copy(tmp_path):
    html = _page(_mode2())
    for planted in ("<svg></svg>", "<table><tr><td>x</td></tr></table>", "<img src=x>"):
        bad = html.replace("<h2>Grade and verdict</h2>", "<h2>Grade and verdict</h2>" + planted)
        assert any("text only" in p for p in artifact.check_text(bad)), planted


def test_a_changed_preview_is_flagged(tmp_path):
    html = _page(_mode2()).replace("Grade: C", "Grade: A", 2)
    assert any("link preview" in p for p in artifact.check_text(html))


def test_flag_off_drops_grade_verdict_metrics_and_preview_together(tmp_path):
    c = _mode2(mode2_share_text=False)
    assert c["metrics"] is None and "grade" not in c and "verdict" not in c
    assert artifact.preview_meta(card.dumps(c)) == ""
    r = render(c, tmp_path)
    assert r["mode2_hidden"] is True and r["slots"]["grade"] == "not in this card"
    html = _page(c)
    assert "<meta name=\"description\"" not in html and artifact.check_text(html) == []
    planted = html.replace("<!--", "<meta name=\"description\" content=\"Grade: C\">\n<!--", 1)
    assert any("no preview text" in p for p in artifact.check_text(planted))


def test_mode2_preview_command(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(card.dumps(_mode2()))
    code, out = _cli(["mode2-preview", str(p)])
    assert code == 0 and out.startswith('<meta name="description"')
