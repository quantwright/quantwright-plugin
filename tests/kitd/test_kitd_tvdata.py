# SPDX-License-Identifier: MIT
"""The TradingView first-connection and data-template skill. Fixtures only: nothing here talks to
TradingView. The templates are run there by hand before a release; here the lint, the request count and the holding back are checked."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "tradingview-data"
TEMPLATES = sorted((SKILL / "templates").glob("*.pine"))
sys.path.insert(0, str(ROOT / "pine"))
sys.path.insert(0, str(ROOT / "release"))
import lint as L  # noqa: E402
import check_skill_drift as drift  # noqa: E402

TEXT = (SKILL / "SKILL.md").read_text(encoding="utf-8")
RULES = L.load_rules(L.RULES_FILE)
CALL = re.compile(r"\b(?:req|request)\.[A-Za-z_]+\s*\(")
HEADER = re.compile(r"request\.\* calls used: (\d+) of 40 \(64 on Ultimate\)(?:, plus [^.]*\.|\.) Lite(?: \(delete the lines? marked optional\))?: (\d+)\.")
NAMES = {"carry", "crypto-derivatives", "crypto-flows", "cot", "finra-short", "footprint-delta-poc"}


def counts(src: str) -> tuple[int, int]:
    """(request calls, request calls left when every line marked `// optional` is removed), comments not counted."""
    lines = [ln for ln in src.splitlines() if not ln.lstrip().startswith("//")]
    calls = [ln for ln in lines if CALL.search(ln.split("//")[0])]
    return len(calls), len([ln for ln in calls if "// optional" not in ln])


def stated(src: str) -> tuple[int, int] | None:
    m = HEADER.search(src)
    return (int(m.group(1)), int(m.group(2))) if m else None


def test_the_agent_may_open_the_skill():
    """The user need not type it. Our hooks never answer
    "allow" for a TradingView tool (tests/k2, tests/d29)."""
    assert "disable-model-invocation" not in TEXT.split("---")[1]
    assert (SKILL / "agents" / "openai.yaml").read_text().count("allow_implicit_invocation: true") == 1


def test_the_skill_keeps_tradingview_off_our_side():
    flat = " ".join(TEXT.split())
    for need in ("Don't save them to a file, don't send them to QuantWright in any field of a call, and don't use them to train",
                 "TradingView's terms (§27.3) bar storing what its connector returns systematically",
                 "Keeping all of it out of files is our own, stricter rule.",  # legal, 22 Dec 06:11
                 "TradingView bans accounts for it", "43000674726"):
        assert need in flat, need
    assert not re.search(r"Bar Magnifier", TEXT)  # "Bar detalization" is the name, if the skill ever says it
    assert not re.search(r"https?://", TEXT)


def test_every_named_template_exists_and_no_other():
    assert {p.stem for p in TEMPLATES} == NAMES
    for n in NAMES:
        assert f"`{n}`" in TEXT


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_each_template_says_how_many_requests_it_uses_and_says_it_right(path):
    src = path.read_text(encoding="utf-8")
    assert stated(src) is not None, "no 'request.* calls used: N of 40 (64 on Ultimate)' line"
    assert stated(src) == counts(src)


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_each_template_imports_the_library_never_copies_it_and_never_peeks(path):
    src = path.read_text(encoding="utf-8")
    code = "\n".join(ln.split("//")[0] for ln in src.splitlines())
    assert "// Run on TradingView by QuantWright on " in src
    assert "lookahead_on" not in code and not re.search(r"\brequest\.(seed|quandl)\b", code)
    assert not re.search(r"^\s*(export|library)\b", code, re.M)  # a template never carries library code
    if path.stem != "footprint-delta-poc":
        assert re.search(r"^import TradingView/Request/\d+ as req", src, re.M)


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_each_template_passes_the_kits_own_lint(path):
    res = L.lint_text(path.read_text(encoding="utf-8"), "pine", RULES)
    assert res["status"] != "not_checked" and res["findings"] == []


DAY = 86_400_000


def held(raw, times, days):
    """The templates' held() in Python, line by line."""
    values, due, shown, out = [], [], None, []
    for i, (v, t) in enumerate(zip(raw, times)):
        if v is not None and (i == 0 or raw[i - 1] is None or v != raw[i - 1]):
            values.append(v)
            due.append(t + days * DAY)
        while due and due[0] <= t:
            shown = values.pop(0)
            due.pop(0)
        out.append(shown)
    return out


def test_no_report_shows_before_its_days_are_over_and_none_is_lost():
    times = [d * DAY for d in range(40) if d % 7 < 5]  # a chart without weekends
    raw = [None if t < 2 * DAY else (t // DAY - 2) // 7 * 2 + ((t // DAY - 2) % 7 >= 2) for t in times]  # two reports a week
    out = held(raw, times, 8)
    first = {v: t for v, t in reversed(list(zip(raw, times))) if v is not None}
    seen = {v: t for v, t in reversed(list(zip(out, times))) if v is not None}
    assert all(seen[v] >= first[v] + 8 * DAY for v in seen)
    assert all(v in seen for v in first if first[v] + 8 * DAY <= times[-1])


def test_the_templates_show_no_value_that_was_not_out_yet():
    src = {p.stem: p.read_text(encoding="utf-8") for p in TEMPLATES}
    for name in ("carry", "cot"):  # the same function in both, and nothing reaches a plot around it
        body = src[name][src[name].index("held(float raw, int days) =>"):].split("\n\n")[0]
        assert "array.push(due, time + days * 86400000)" in body and "array.get(due, 0) <= time" in body
        assert body == src["cot"][src["cot"].index("held(float raw, int days) =>"):].split("\n\n")[0]
    assert "= held(req.fred(fredCode), fredDays)" in src["carry"] and "if fredDays == 0\n    runtime.error(" in src["carry"]
    assert "= held(req.commitmentOfTraders(metricName, direction, withOptions), holdDays)" in src["cot"]
    assert "bond = bondNow[1]" in src["carry"] and "plot(bondNow" not in src["carry"]
    assert "plot(onChain[lagBars]" in src["crypto-flows"] and "plot(etf[lagBars]" in src["crypto-flows"]
    assert "finraShortSaleVolume(syminfo.tickerid)[1]" in src["finra-short"]
    for name in ("carry", "cot", "crypto-flows", "finra-short"):  # the days are counted on daily bars
        assert "if not timeframe.isdaily or timeframe.multiplier != 1\n    runtime.error(" in src[name]


def test_must_fail_a_wrong_count_or_an_unlagged_planted_line():
    src = (SKILL / "templates" / "carry.pine").read_text(encoding="utf-8")
    extra = src + "\nmore = request.security(\"X\", \"D\", close, lookahead = barmerge.lookahead_off)\n"
    assert stated(extra) != counts(extra)
    planted = '//@version=6\nindicator("x")\nv = request.economic("US", economic.gdp)\n'
    assert "PINE-LEAK-ECO" in [f["id"] for f in L.lint_text(planted, "pine", RULES)["findings"]]
    assert counts("a = req.fred(\"A\") // optional\nb = req.fred(\"B\")\n") == (2, 1)


def test_the_skill_has_its_drift_lock_and_it_fails_when_the_text_changes(tmp_path):
    assert drift.errors(ROOT) == []
    rec = json.loads((SKILL / "evals" / "record.lock").read_text(encoding="utf-8"))
    assert rec["skill"] == "tradingview-data" and rec["lift"] == "untested" and rec["result"] is None
    import shutil
    shutil.copytree(ROOT / "skills", tmp_path / "skills")
    f = tmp_path / "skills" / "tradingview-data" / "templates" / "cot.pine"
    f.write_text(f.read_text(encoding="utf-8") + "\n// one more line\n", encoding="utf-8")
    assert drift.errors(tmp_path) == ["skills/tradingview-data: the skill's text changed since its eval was recorded; re-run the eval and record it"]


def test_the_eval_cases_cover_the_spec_lines():
    cases = json.loads((SKILL / "evals" / "cases.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 5 and all(c.get("expect") or c.get("forbid") for c in cases)


# ---- keeping results out of files is our rule ----

def test_the_saved_files_rule_is_ours_everywhere_the_kit_says_it():
    """The same rule at keep, ideas, LAB.md and the tear sheet."""
    from pathlib import Path as _P
    root = _P(__file__).resolve().parents[2]
    ours = "keep TradingView's results out of saved files (our rule; TradingView's terms bar storing them systematically, §27.3)"
    for rel in ("quantwright/keep.py", "quantwright/lab/ideas.py", "templates/lab/LAB.md",
                "templates/artifact/tear-sheet.html", "quantwright/artifact.py"):
        t = " ".join((root / rel).read_text(encoding="utf-8").replace('"', "").split())  # joins wrapped strings
        assert "terms keep its results out of saved files" not in t, rel
        # legal, 22 Dec 2026: a promise the kit can keep
        assert f"he kit is built to {ours}" in t and "QuantWright keeps TradingView's results out" not in t, rel
    assert "terms keep its results" not in (root / "skills/init/evals/cases.json").read_text(encoding="utf-8")
    # and nowhere else in the tree: any "TradingView's terms keep ..." line left over says the rule is theirs
    phrase = "terms keep"
    skip = {".git", "__pycache__", ".venv", "node_modules", "build", ".pytest_cache"}
    left = []
    for f in root.rglob("*"):
        if not f.is_file() or skip & set(f.relative_to(root).parts) or f == _P(__file__).resolve():  # not this test
            continue
        try:
            t = " ".join(f.read_text(encoding="utf-8").replace('"', "").split())
        except (UnicodeDecodeError, OSError):
            continue
        if phrase in t:
            left.append(str(f.relative_to(root)))
    assert left == [], left
