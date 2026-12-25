# SPDX-License-Identifier: MIT
"""`qwk lint` on planted fixtures."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

PINE = Path(__file__).resolve().parents[1]
REPO = PINE.parent
sys.path.insert(0, str(PINE))
import lint as L  # noqa: E402

RULES = L.load_rules(L.RULES_FILE)


def ids(src, lang="pine"):
    return [f["id"] for f in L.lint_text(src, lang, RULES)["findings"]]


def test_rsi_over_101_never_true():
    src = '//@version=6\nstrategy("x")\nif ta.rsi(close, 14) > 101\n    strategy.entry("L", strategy.long)\n'
    res = L.lint_text(src, "pine", RULES)
    assert [(f["id"], f["message"]) for f in res["findings"]] == [
        ("PINE-NT-001", "entry condition can never be true: ta.rsi, ta.mfi and ta.stoch only range from 0 to 100.")]
    ok = '//@version=6\nstrategy("x")\nif ta.rsi(close, 14) > 70\n    strategy.entry("L", strategy.long)\n'
    assert ids(ok) == []


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r["id"])
def test_every_rule_catches_its_planted_fixture(rule):
    """Each rule has a planted fixture it must catch, and one it must not."""
    assert rule.get("must_catch") and rule.get("must_pass")
    assert rule["id"] in ids(rule["must_catch"], rule["language"])
    assert rule["id"] not in ids(rule["must_pass"], rule["language"])


def test_leak_lines_1b27():
    assert "PINE-LEAK-COT" in ids('//@version=6\nstrategy("x")\nc = request.security("COT:1", "W", close)\n')
    assert "PINE-LEAK-ECO" in ids('//@version=6\nstrategy("x")\ng = request.security("FRED:GDP", "3M", close)\n')
    assert "PINE-LEAK-FIN" in ids('//@version=6\nstrategy("x")\nr = request.financial("NASDAQ:X", "EPS", "FQ")\n')
    assert "PINE-UNAV-001" in ids('//@version=6\nstrategy("x")\nq = request.quandl("CHRIS/X", barmerge.gaps_off, 0)\n')
    eps = '//@version=6\nstrategy("x")\ne = request.earnings(syminfo.tickerid, earnings.actual)\nif e > 0\n    strategy.entry("L", strategy.long)\n'
    assert ids(eps) == []


def test_comments_are_not_code():
    assert ids('//@version=6\nstrategy("x")\n// d = request.security(t, "D", close, lookahead=barmerge.lookahead_on)\n') == []


def run_cli(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    r = subprocess.run([sys.executable, str(PINE / "lint.py"), str(p)], capture_output=True, text=True)
    return r.returncode, r.stdout


def test_exit_codes(tmp_path):
    """Clean fixture 0, a finding 1, unparseable 2 with the reason."""
    code, out = run_cli(tmp_path, "ok.pine", '//@version=6\nstrategy("x")\nstrategy.entry("L", strategy.long)\n')
    assert code == 0 and "found none of them" in out and "Not checked:" in out
    code, out = run_cli(tmp_path, "bad.pine", RULES[0]["must_catch"])
    assert code == 1 and "found 1" in out and "Not checked:" in out
    code, out = run_cli(tmp_path, "v4.pine", '//@version=4\nstrategy("x")\n')
    assert code == 2 and out.startswith("Not checked: no //@version=5 or 6 line")
    code, out = run_cli(tmp_path, "broken.py", "def f(:\n")
    assert code == 2 and out.strip() == "Not checked: Python syntax error on line 1."
    code, out = run_cli(tmp_path, "notes.txt", "hello")
    assert code == 2 and out.startswith("Not checked:")
    for o in (out,):
        assert "clean" not in o.lower() and "no look-ahead" not in o.lower()


def test_output_never_says_clean():
    for r in RULES:
        for src in (r["must_catch"], r["must_pass"]):
            _, text = L.report(L.lint_text(src, r["language"], RULES))
            assert "clean" not in text.lower() and "no look-ahead" not in text.lower()


def test_no_pine_tools_data_in_the_repo():
    """Neither banned Pine tool name appears anywhere in the kit."""
    banned = ["pine" + "-tools", "pine" + "-facade"]
    files = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True, check=True).stdout.split()
    # The packaging deny list must name what it denies; it ships no data from those tools.
    allowed = {"packaging/denied-dependencies.json"}
    for f in files:
        if f in allowed:
            continue
        p = REPO / f
        if p.is_file():
            text = p.read_bytes().decode("utf-8", "replace").lower()
            for b in banned:
                assert b not in text, f"{b} in {f}"


# ---------- the final rules file ----------

def test_rules_file_is_the_generated_copy():
    """The app's lint-rules.json is the source; this copy must match the SHA-256 recorded when it was generated."""
    import hashlib
    recorded = (PINE / "lint-rules.SOURCE").read_text().split()
    assert recorded[0] == "sha256"
    assert hashlib.sha256((PINE / "lint-rules.json").read_bytes()).hexdigest() == recorded[1]


def test_every_rule_is_complete_and_claims_only_what_it_checks():
    seen = set()
    for r in RULES:
        assert r["id"] not in seen
        seen.add(r["id"])
        assert r["kind"] in ("regex", "call", "never_true")
        assert r["language"] in ("pine", "python")
        assert r["catches"].strip() and r["message"].strip() and r["pattern"]
        said = (r["catches"] + r.get("limits", "") + r["message"]).lower()
        for banned in ("compile", "clean", "no look-ahead", "tradingview"):
            assert banned not in said, (r["id"], banned)
    assert {r["kind"] for r in RULES} == {"regex", "call", "never_true"}


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r["id"])
def test_a_rule_alone_flags_only_its_own_trigger(rule):
    """Run on its own, a rule flags its must_catch fixture (and only itself) and stays silent on its twin."""
    only = [r for r in RULES if r["id"] == rule["id"]]
    hit = L.lint_text(rule["must_catch"], rule["language"], only)["findings"]
    assert hit and {f["id"] for f in hit} == {rule["id"]}
    assert L.lint_text(rule["must_pass"], rule["language"], only)["findings"] == []


def test_the_message_of_a_range_rule_makes_no_claim_about_the_data():
    nt = next(r for r in RULES if r["id"] == "PINE-NT-001")
    assert "test window" not in nt["message"]
    for ok in ("ta.rsi(close, 14) >= 100", "ta.rsi(close, 14) < 30", "ta.stoch(close, high, low, 14) > 80.5"):
        assert ids(f'//@version=6\nstrategy("x")\nif {ok}\n    strategy.entry("L", strategy.long)\n') == []
    for bad in ("ta.rsi(close, 14) > 100", "ta.mfi(hlc3, volume, 14) > 150", "ta.rsi(close, 14) < 0", "ta.stoch(close, high, low, 14) >= 101"):
        assert ids(f'//@version=6\nstrategy("x")\nif {bad}\n    strategy.entry("L", strategy.long)\n') == ["PINE-NT-001"]
