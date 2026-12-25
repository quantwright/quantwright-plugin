# SPDX-License-Identifier: MIT
import json
import os
import re
import subprocess

import pytest

from helpers_k5 import ROOT, frontmatter, skills

K5_DIRS = ["skills", "templates", "recipes", "pitfalls", "data-adapter", "agency", "report", "combine", "debrief", "learn"]
K5_FILES = ["ARTIFACT-STYLE.md"]
# The exact legal text of the training-off question names a plan tier; it is the one file exempt from the word scan.
EXACT_TEXT = {"templates/lab/tv-training-off.md", "templates/git/qw-review.yml"}  # the second one needs the actions checkout step by name
TEXT_SUFFIXES = {".md", ".json", ".html", ".py", ".js", ".yml", ".txt", ".toml", ".template"}

# Built from pieces so this test file never names what it bans.
BANNED_NAMES = [re.compile("".join(p), re.I) for p in (("TEXT", r"\s*TO\s*", "QUANT"), ("Lux", "Algo"), ("Bla", "ve"))]
CLAIM_WORDS = re.compile(r"\b(verified|proof|proven)\b", re.I)
PAID_WORDS = re.compile(r"\b(ext" + "ras|pro|upgrade|checkout|independent|certified|official)\\b|kit\\.ext" + "ras|quantwright-ext" + "ras", re.I)  # pieces: the packaging test scans this repo for the closed-pack names
OLD_COUNT_WORDS = re.compile(r"can'?t be skipped|attested|self-reported", re.I)


def shipped():
    out = []
    for d in K5_DIRS:
        out += [p for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in TEXT_SUFFIXES and "__pycache__" not in p.parts]
    out += [ROOT / f for f in K5_FILES]
    return [p for p in out if p.name != "K5-SCOPE.md"]  # the scope file quotes the spec word for word


# Skills the user starts; they compute no maths inline.
def test_at_1b_236_every_skill_description_is_300_characters_or_fewer():
    """The skill listing carries each description, so each stays within 300."""
    assert skills()
    for p in skills():
        assert 0 < len(frontmatter(p)["description"]) <= 300, p


# "Inline maths": an auto skill's text may name a statistic but never compute one. These are inline maths:
#   (a) TeX: $...$, $$...$$, \(...\), \[...\], or \frac, \sqrt, \sum, \cdot, \times;
#   (b) an equation or assignment whose right side has a number or name joined to another by + - * / ^ (x = a / b);
#   (c) a call to a maths function: sqrt( log( exp( mean( std( var( sum( norm( cdf( ppf( .
INLINE_MATHS = re.compile(
    r"(?<![\w{])\$[^$\n{]+\$|\\\(|\\\[|\\(?:frac|sqrt|sum|cdot|times)\b"
    r"|[A-Za-z_][\w.]*(?:\([^)\n]*\))? *= *-?[\w.()]+ *[-+*/^] *[\w.(]"
    r"|\b(?:sqrt|log|ln|exp|mean|std|var|sum|norm|cdf|ppf)\(")


@pytest.mark.parametrize("text", ["z = (x - m) / s", "SR = mean(r) / std(r)", "so $\\sqrt{n}$ scales", "\\frac{a}{b}",
                                  "see \\(a+b\\)", "x = a * b"])
def test_the_inline_maths_pattern_catches_each_form(text):
    assert INLINE_MATHS.search(text), text


def test_at_1b_236_skills_hold_no_inline_maths():
    """Every number comes from `qwk` or the connector, so no skill computes one."""
    for p in skills():
        name = p.parent.name
        body = p.read_text(encoding="utf-8").split("---\n", 2)[2]
        body = re.sub(r"\$\(qwk path [^)]*\)", "", body)
        hit = INLINE_MATHS.search(body)
        assert not hit, (name, hit.group(0))


def test_every_skill_has_frontmatter_and_evals():
    assert skills(pointers=False)
    for p in skills(pointers=False):
        fm = frontmatter(p)
        assert fm["name"] == p.parent.name
        cases = json.loads((p.parent / "evals" / "cases.json").read_text())
        assert cases["skill"] == fm["name"] and cases["cases"], p
        for c in cases["cases"]:
            assert c["id"] and c["turns"], (p, c)


def test_banned_names_nowhere():
    for p in shipped():
        t = p.read_text(encoding="utf-8")
        for rx in BANNED_NAMES:
            assert not rx.search(t), (p, rx.pattern)


def test_no_claim_words():
    for p in shipped():
        assert not CLAIM_WORDS.search(p.read_text(encoding="utf-8")), p


def test_no_paid_pack_words_or_old_count_claims():
    for p in shipped():
        rel = p.relative_to(ROOT).as_posix()
        t = p.read_text(encoding="utf-8")
        if rel not in EXACT_TEXT:
            assert not PAID_WORDS.search(t), (rel, PAID_WORDS.search(t).group(0))
        assert not OLD_COUNT_WORDS.search(t), rel


def test_claim_word_scan_catches_a_plant():
    assert CLAIM_WORDS.search("this file is " + "veri" + "fied")


def test_no_dollar_amounts_in_sim_material():
    for rel in ["skills/learn/SKILL.md", "learn/lab/cases.json", "templates/artifact/fixtures/card-sim.json"]:
        t = (ROOT / rel).read_text()
        assert not re.search(r"\$\s?\d", t), rel


def test_tradingview_results_never_saved_wording_present():
    assert "Don't save them to a file, don't send them to QuantWright" in (ROOT / "skills/tradingview-data/SKILL.md").read_text()
    assert "Do not save TradingView results" in (ROOT / "templates/lab/rules/pine.md").read_text()


def test_skill_references_resolve():
    """Every `$(qwk path X)` a skill names resolves, and every skill a skill says to follow exists."""
    from quantwright import kitpath
    for p in skills():
        t = p.read_text()
        for ref in re.findall(r"\$\(qwk path ([^)\s]+)\)", t):
            assert kitpath.resolve(ref).exists(), (p, ref)
        for name in re.findall(r"[Ff]ollow the `([a-z0-9-]+)` skill", t):
            assert (ROOT / "skills" / name / "SKILL.md").is_file(), (p, name)


def test_no_skill_names_the_plugin_folder_variable():
    """Codex expands ${CLAUDE_PLUGIN_ROOT} in hooks only (openai/codex hooks/src/engine/discovery.rs), never in a
    skill's text, so a skill names a kit file by `$(qwk path X)` and another skill by its name. Hooks may keep it."""
    hits = [p.parent.name for p in skills() if "CLAUDE_PLUGIN_ROOT" in p.read_text(encoding="utf-8")]
    assert hits == []


def test_lab_template():
    assert len((ROOT / "templates/lab/LAB.md").read_text().splitlines()) <= 120
    lab = (ROOT / "templates/lab/rules/data.md").read_text()
    rows = [l for l in lab.splitlines() if re.match(r"\| \*\*(Kibot|Databento|FirstRate)\*\*", l)]
    assert len(rows) == 3
    assert "Vendor data itself is never uploaded, and prices are never sent." in lab
    assert sum("**verify**" in r for r in rows) == 1
    assert "`licences.toml` (27 rows)" in lab


def test_training_off_text_is_exact():
    t = (ROOT / "templates/lab/tv-training-off.md").read_text()
    assert t.startswith("**TradingView connector: one setting to check.**")
    assert t.rstrip().endswith("TradingView's terms are between you and TradingView.")
    assert "[Not yet: I'll switch it off now]" in t


def test_debrief_question_defaults_no():
    t = (ROOT / "templates/lab/debrief-count-question.md").read_text()
    assert "[y/N]" in t and "qwk settings debrief-count off" in t


def test_agency_rows_complete_and_fred_user_side():
    d = json.loads((ROOT / "agency/sources.json").read_text())["sources"]
    for s in d:
        for k in ("endpoint", "citation", "available_at_rule", "licence_row"):
            assert s[k], (s["id"], k)
        assert (ROOT / "agency" / f"{s['id']}.md").exists()
    fred = next(s for s in d if s["id"] == "fred")
    assert fred["starter"] is None and "no storage" in fred["licence_row"]["status"]
    assert "Friday" in next(s for s in d if s["id"] == "cot")["available_at_rule"]


def test_a_source_that_bars_storing_is_never_told_to_be_kept():
    d = json.loads((ROOT / "agency/sources.json").read_text())["sources"]
    barred = [s["id"] for s in d if s["licence_row"]["storage"] == "no"]
    assert "fred" in barred
    for sid in barred:
        text = (ROOT / f"agency/{sid}.md").read_text()
        assert "raw/" not in text and "Save no file" in text, sid


# the sources that also have a row in quantwright/data/licences.toml, by that row's id
LICENCE_ROW = {"fred": "fred", "french": "ken_french", "alpaca": "alpaca", "edgar": "sec_edgar", "cot": "cftc_cot", "bls": "bls_fed", "h15": "bls_fed",
               "treasury": "treasury", "bea": "bea"}


def test_a_source_and_its_licence_row_say_the_same():
    from quantwright.data import licences
    sources = {s["id"]: s["licence_row"] for s in json.loads((ROOT / "agency/sources.json").read_text())["sources"]}
    for sid, rid in LICENCE_ROW.items():
        assert sources[sid]["context_ok"] == licences.context_ok(rid), sid
        assert "raw/" not in (page := (ROOT / f"agency/{sid}.md").read_text()) or f"`--licence {rid}`" in page, sid
    for sid in ("fred", "french"):
        ours, row = sources[sid], licences.row(LICENCE_ROW[sid])
        text = (ROOT / f"agency/{sid}.md").read_text()
        assert ours["ai_tools"] == row["ai_tools"] and all(ours[k] in text for k in ("status", "ai_tools", "redistribution")), sid


def test_learn_map_covers_card_metrics():
    m = json.loads((ROOT / "learn/learn-map.json").read_text())["metrics"]
    card = json.loads((ROOT / "templates/artifact/fixtures/card-sim.json").read_text())
    for k in card["metrics"]:
        assert k in m, k
    assert all(v["lesson"] or v["lesson"] is None for v in m.values())  # null = no built lesson yet (test_kk.py checks the slugs)


def test_lab_cases_hold_no_answer_key():
    t = (ROOT / "learn/lab/cases.json").read_text()
    assert not re.search(r'"(answer|key|truth)"', t)
    assert len(json.loads(t)["cases"]) == 3


def test_style_file_rules():
    t = (ROOT / "ARTIFACT-STYLE.md").read_text()
    for must in ("Log scale", "No truncated return axes", "Units and time zone", "Phone width", "Alt text", "expanding window"):
        assert must.lower() in t.lower(), must


def _grep_step() -> str:
    """The workflow's own shell for the 'No TradingView export or raw vendor file' step, base_ref filled in."""
    y = (ROOT / "templates/git/qw-review.yml").read_text().split("\n")
    i = next(n for n, l in enumerate(y) if "name: No TradingView export or raw vendor file" in l)
    assert y[i + 1].strip() == "run: |"
    body = []
    for l in y[i + 2:]:
        if l.strip() and not l.startswith(" " * 10):
            break
        body.append(l[10:])
    return "\n".join(body).replace("${{ github.base_ref }}", "main")


def _review_repo(tmp_path, committed: dict[str, str]):
    """A throwaway git repo: a clean main (also its own origin/main), then a branch that commits `committed`."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_SYSTEM": os.devnull}

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, env=env, check=True, capture_output=True)

    tmp_path.mkdir(parents=True)
    git("init", "-q", "-b", "main")
    (tmp_path / "strategy.py").write_text("x = 1\n")
    git("add", "."), git("commit", "-q", "-m", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("checkout", "-q", "-b", "change")
    for name, text in committed.items():
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (tmp_path / "notes.md").write_text("a clean change\n")
    git("add", "."), git("commit", "-q", "-m", "change")
    r = subprocess.run(["bash", "-c", _grep_step()], cwd=tmp_path, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


@pytest.mark.skipif(os.name != "posix", reason="the workflow runs on Linux, in bash")
def test_at_1b_202_the_workflow_grep_fails_on_a_tradingview_export_and_a_raw_vendor_file_and_passes_clean(tmp_path):
    """The workflow's grep step is run on a temporary git repo, not read as text."""
    code, out = _review_repo(tmp_path / "clean", {})
    assert code == 0 and "must not be committed" not in out
    for n, bad in enumerate(["tradingview_export.csv", "my.tvexport.json", "data/raw/ES_2026.csv", "ES.dbn.zst"]):
        code, out = _review_repo(tmp_path / f"bad{n}", {bad: "x\n"})
        assert code == 1 and "must not be committed" in out and bad in out, bad


def test_review_in_git_template():
    y = (ROOT / "templates/git/qw-review.yml").read_text()
    assert "qwk verify" in y and "--leak" in y and "tvexport" in y
    assert "codex" not in y.lower()
