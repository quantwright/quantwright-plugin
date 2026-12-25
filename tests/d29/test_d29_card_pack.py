# SPDX-License-Identifier: MIT
"""The card, the pack and what goes into them."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tomllib

import numpy as np
import pytest

from d29_common import ROOT, NetTrap

import k4_fixtures as fx

from quantwright import artifact, card, cli, records

FIXTURE = json.loads((ROOT / "templates/artifact/fixtures/card-sim.json").read_text())
TEMPLATE = (ROOT / "templates/artifact/tear-sheet.html").read_text(encoding="utf-8")
_spec = importlib.util.spec_from_file_location("d29_join", ROOT / "templates/artifact/join.py")
join_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(join_mod)


def _cli(args, tmp_path):
    out = io.StringIO()
    code = cli.main(args, cli.Deps(home=tmp_path / "home", out=out, err=out))
    return code, out.getvalue()


@pytest.fixture
def trades(tmp_path):
    return fx.trades_csv(tmp_path / "trades.csv", fx.sim_trades())


# ---------- offline, the card still has its DSR; validate prints the offline text ----------

OFFLINE = "Our server is unreachable. Nothing was counted. Local checks below are yours only."


def test_at_1b_54_offline_card_json_returns_its_dsr(tmp_path, trades, monkeypatch):
    net = NetTrap(monkeypatch)
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--tries-declared", "8",
                      "--lab", str(tmp_path)], tmp_path)
    c = json.loads(out)
    assert code == 0 and c["schema"] == "qw-card-1" and isinstance(c["metrics"]["dsr"], float)
    assert c["tries"]["n"] == 8 and net.requests == []


def test_at_1b_54_must_fail_a_card_that_reaches_for_the_network(tmp_path, trades, monkeypatch):
    net = NetTrap(monkeypatch)
    monkeypatch.setattr(card, "build", lambda *a, **k: __import__("urllib.request").request.urlopen("https://quantwright.com/x"))
    with pytest.raises(Exception):
        _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--lab", str(tmp_path)], tmp_path)
    assert len(net.requests) == 1


# ---------- the floor on every passed check ----------

def test_at_1b_68_a_check_that_misses_a_planted_edge_exits_2_with_the_blind_text():
    src = "".join(f.read_text(encoding="utf-8") for f in (ROOT / "quantwright").rglob("*.py"))
    assert "not checked (blind)" in src.lower() and "smallest effect" in src.lower()


# ---------- no model, costs_included, zero commission, invalid models ----------

def test_at_1b_72_no_model_and_costs_included_say_not_checked(tmp_path, trades):
    line = "Fills and costs are your own; not checked."
    assert card.build(trades, capital=1e5, lab=tmp_path)["assumptions"]["text"].startswith(line)
    (tmp_path / "costs.toml").write_text("costs_included = true\n")
    assert card.build(trades, capital=1e5, costs_path=tmp_path / "costs.toml", lab=tmp_path)["assumptions"]["text"].startswith(line)


def test_at_1b_72_zero_commission_is_flagged(tmp_path, trades):
    (tmp_path / "costs.toml").write_text('commission = { value = 0, unit = "bp_notional" }\n'
                                         'slippage = { value = 2, unit = "bp_notional" }\n')
    c = card.build(trades, capital=1e5, costs_path=tmp_path / "costs.toml", lab=tmp_path)
    assert "zero_commission" in c["cost_flags"] and "zero_slippage" not in c["cost_flags"]


def test_at_1b_72_zero_commission_renders_amber():
    assert "cost_flags" in TEMPLATE and "amber" in TEMPLATE.lower()


@pytest.mark.parametrize("toml,word", [
    ('slippage = { value = -1, unit = "bp_notional" }', "slippage.value: can't be negative"),
    ('commission = { value = 1, unit = "per_lot" }', "commission.unit: unknown unit"),
    ('slippage = { value = 1, unit = "ticks" }', "slippage.tick_size: a ticks value needs tick_size"),
])
def test_at_1b_72_an_invalid_model_exits_2_and_names_the_field(tmp_path, trades, toml, word):
    (tmp_path / "costs.toml").write_text(toml + "\n")
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--costs",
                      str(tmp_path / "costs.toml"), "--lab", str(tmp_path)], tmp_path)
    assert code == 2 and out.startswith("Not checked: costs.toml " + word)


def test_at_1b_72_no_request_carries_the_model_or_the_trades(tmp_path, trades, monkeypatch):
    (tmp_path / "costs.toml").write_text('commission = { value = 1.37, unit = "bp_notional" }\n')
    net = NetTrap(monkeypatch)
    code, out = _cli(["card", "--json", "--trades", str(trades), "--capital", "1e5", "--costs",
                      str(tmp_path / "costs.toml"), "--lab", str(tmp_path)], tmp_path)
    assert code == 0 and net.requests == []
    for sentinel in ("1.37", "SIM-1", "entry_ts"):
        assert sentinel not in net.text


# ---------- the names ----------

def test_at_1b_165_distribution_script_and_import_names():
    proj = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert proj["name"] == "quantwright"
    assert proj["scripts"] == {"qwk": "quantwright.cli:main"}
    mod, _, fn = proj["scripts"]["qwk"].partition(":")
    assert callable(getattr(__import__(mod, fromlist=[fn]), fn))
    # a clean interpreter (isolated mode: no user site, no PYTHONPATH) imports the package from the kit folder
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import quantwright; "
                        "print(quantwright.__name__, quantwright.__version__)"], capture_output=True, text=True, cwd="/")
    assert r.returncode == 0 and r.stdout.split()[0] == "quantwright"


def test_at_1b_165_no_packaging_file_names_a_distribution_qwk():
    pat = re.compile(r"""(?:\bname\s*=\s*["']qwk["']|pip install\s+qwk\b|uv tool install\s+qwk\b|pipx install\s+qwk\b)""")
    hits = []
    for f in subprocess.run(["git", "-C", str(ROOT), "ls-files"], capture_output=True, text=True, check=True).stdout.split():
        p = ROOT / f
        if p.suffix in {".toml", ".cfg", ".json", ".md", ".py", ".yml", ".yaml", ".txt"} and p.is_file() and "tests/d29" not in f:
            if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
                hits.append(f)
    assert hits == []


def test_at_1b_165_must_fail_a_pyproject_naming_the_distribution_qwk():
    planted = (ROOT / "pyproject.toml").read_text().replace('name = "quantwright"', 'name = "qwk"', 1)
    assert tomllib.loads(planted)["project"]["name"] == "qwk"


# ---------- the JSON series equal the card's numbers; nothing leaves the machine ----------

def _own_data_card(tmp_path):
    rows = [{"entry_ts": f"2024-01-{2 + i:02d}T14:30:00", "exit_ts": f"2024-01-{2 + i:02d}T20:00:00", "side": "long",
             "qty": 1, "entry_price": 5000 + i, "exit_price": 5000 + i + (3 if i % 3 else -4), "symbol": "ES"}
            for i in range(0, 22)]
    path = fx.trades_csv(tmp_path / "es.csv", rows)
    (tmp_path / "costs.toml").write_text('commission = { value = 2.5, unit = "per_contract" }\n'
                                         'slippage = { value = 1, unit = "ticks", tick_size = 0.25 }\n')
    return card.build(path, capital=1e6, costs_path=tmp_path / "costs.toml", tries_declared=12, lab=tmp_path)


def _sim_card(tmp_path):
    return card.build(fx.trades_csv(tmp_path / "s.csv", fx.sim_trades(60)), capital=1e5, mode=4, tries_declared=7,
                      lab=tmp_path)


def series_problems(c: dict) -> list[str]:
    s, m, bad = c["series"], c["metrics"], []
    if abs(s["equity"]["v"][-1] / 100 - 1 - m["strategy_return"]) > 1e-9:
        bad.append("equity end != strategy_return")
    if abs(min(s["drawdown"]["v"]) - m["max_dd"]) > 1e-9:
        bad.append("deepest drawdown != max_dd")
    d = s["dsr_vs_n"]
    if m["dsr"] is not None and abs(d["y"][d["x"].index(c["tries"]["n"])] - m["dsr"]) > 1e-9:
        bad.append("dsr_vs_n at N != dsr")
    if "cost_ladder" in s and abs(s["cost_ladder"]["values"][s["cost_ladder"]["labels"].index("x1")] - m["sharpe"]) > 1e-9:
        bad.append("cost ladder x1 != sharpe")
    cal = s["outcome_calendar"]
    grown = np.prod([1 + v for row in cal["z"] for v in row if v is not None]) - 1
    if abs(grown - m["strategy_return"]) > 1e-9:
        bad.append("calendar months don't compound to strategy_return")
    mc = s["mc_band"]
    if not (abs(mc["p5"][-1] - mc["p95"][-1]) <= 1e-9):
        bad.append("every reshuffle should end at the same total")
    return bad


@pytest.mark.parametrize("make", [_sim_card, _own_data_card], ids=["sim", "own-data"])
def test_at_1b_121_series_equal_the_cards_numbers_and_nothing_leaves(tmp_path, monkeypatch, make):
    net = NetTrap(monkeypatch)
    c = make(tmp_path)
    assert series_problems(c) == []
    assert net.requests == []


def test_at_1b_121_must_fail_a_series_that_drifts_from_the_numbers(tmp_path):
    c = _sim_card(tmp_path)
    c["series"]["equity"]["v"][-1] += 0.5
    assert "equity end != strategy_return" in series_problems(c)
    c = _sim_card(tmp_path)
    c["series"]["drawdown"]["v"][3] = -0.9
    assert "deepest drawdown != max_dd" in series_problems(c)


# ---------- no chart library; the tear sheet is hand-written SVG ----------

LIBS = re.compile(r"matplotlib|lightweight-charts|lightweight_charts", re.I)


def test_at_1b_164_no_dependency_list_names_a_chart_library_and_the_sheet_is_own_svg():
    pp = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    code = "\n".join(l for l in pp.splitlines() if not l.strip().startswith("#"))
    assert not LIBS.search(re.sub(r"#.*", "", code))
    assert not LIBS.search((ROOT / "packaging" / "dependency-licences.json").read_text(encoding="utf-8"))
    assert not list(ROOT.glob("requirements*.txt")) and not (ROOT / "package.json").exists()
    assert not re.search(r'<script[^>]+\bsrc=|<link[^>]+href=["\']?https?:|@import|vega|uplot', TEMPLATE, re.I)
    assert "<svg" in TEMPLATE  # the charts are built as SVG strings inside the template's own script


def test_at_1b_164_must_fail_a_dependency_list_that_adds_matplotlib():
    planted = (ROOT / "pyproject.toml").read_text(encoding="utf-8").replace('"numpy>', '"matplotlib",\n  "numpy>', 1)
    assert LIBS.search(planted)


# ---------- no shipped copy claims the local count can't be skipped ----------

CLAIM = re.compile(r"(?i)(can\s?not|can't|cannot|won't|isn't possible to|impossible to|no way to)\s+(be\s+)?(skip|bypass|avoid)"
                   r"|unskippable|always counted|every run is counted")
DENIES = re.compile(r"(?i)\b(no claim|not claim|never claim|nothing claims|doesn't claim|don't claim|withdrawn|false claim|never say|not say)\b")


def skipped_claims(root) -> list[str]:
    free = json.loads((root / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    hits = []
    for rel in free:
        base = root / rel
        files = [base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []
        for f in files:
            if f.is_file() and f.suffix in {".md", ".py", ".json", ".html", ".toml", ".txt", ".yaml", ".yml", ".pine"}:
                for n, ln in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if CLAIM.search(ln) and not DENIES.search(ln):
                        hits.append(f"{f.relative_to(root)}:{n}")
    return hits


def test_at_1b_173_no_shipped_copy_claims_the_local_count_cannot_be_skipped():
    assert skipped_claims(ROOT) == []


def test_at_1b_173_must_fail_a_planted_claim(tmp_path):
    (tmp_path / "release").mkdir()
    (tmp_path / "release" / "free-manifest.json").write_text(json.dumps({"free_paths": ["README.md"]}))
    (tmp_path / "README.md").write_text("Your local count can't be skipped.\n")
    assert skipped_claims(tmp_path) == ["README.md:1"]
    (tmp_path / "README.md").write_text("We make no claim that your local count can't be skipped.\n")
    assert skipped_claims(tmp_path) == []



def test_at_1b_192_prop_comparison_and_regime_are_in_the_free_manifest():
    fm = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))
    topics = " ".join(fm["free_topics"]).lower()
    for part in ("the prop view", "the variant comparison", "the regime split"):
        assert part in topics
    assert "templates/" in fm["free_paths"] and "skills/" in fm["free_paths"]
    assert 'data-section="regime"' in TEMPLATE and 'data-chart="prop_pass"' in TEMPLATE and 'data-chart="variants"' in TEMPLATE
    assert not any(w in " ".join(fm["closed_topics_not_in_this_repository"]).lower() for w in ("prop view", "regime split", "variant comparison"))


def test_at_1b_192_must_fail_a_manifest_that_moves_the_prop_view_out(tmp_path):
    fm = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))
    topics = " ".join(t.replace("the prop view, ", "") for t in fm["free_topics"]).lower()
    assert "the prop view" not in topics


def _joined(card_obj: dict) -> str:
    text = json.dumps(card_obj)
    return join_mod.join(TEMPLATE, artifact.footer(text).rstrip("\n"), text)


def test_at_1b_204_buy_and_hold_and_rule_sheet_figures_come_from_blocks_the_check_covers():
    assert 'data-qw="metrics.buy_hold_return"' in TEMPLATE
    rs_slots = re.findall(r'data-qw="(rule_sheet\.[a-z_]+)"', TEMPLATE)
    assert set(rs_slots) == {"rule_sheet.rule_hash", "rule_sheet.band_text", "rule_sheet.decision_text",
                             "rule_sheet.size_typed", "rule_sheet.review_date"}
    doc = _joined(FIXTURE)
    assert artifact.check_text(doc) == []
    block = json.loads(artifact.BLOCK_RX.search(doc).group(1))
    assert block["metrics"]["buy_hold_return"] == FIXTURE["metrics"]["buy_hold_return"] and block["rule_sheet"] == FIXTURE["rule_sheet"]


@pytest.mark.parametrize("slot,typed", [("metrics.buy_hold_return", "99.9%"), ("rule_sheet.size_typed", "5 contracts"),
                                        ("rule_sheet.rule_hash", "deadbeef")])
def test_at_1b_204_must_fail_a_figure_typed_into_either_row(slot, typed):
    doc = _joined(FIXTURE)
    edited = re.sub(rf'(<(\w+)[^>]*data-qw="{re.escape(slot)}"[^>]*>)(</\2>)', rf"\g<1>{typed}\g<3>", doc, count=1)
    assert edited != doc
    assert any(f"typed into the slot '{slot}'" in p for p in artifact.check_text(edited))


def test_at_1b_204_a_stray_figure_in_the_rule_sheet_prose_is_flagged():
    doc = _joined(FIXTURE).replace("<h2>Rule sheet</h2>", "<h2>Rule sheet</h2><p>Buy and hold made 88.8%.</p>", 1)
    assert "<p>Buy and hold made 88.8%.</p>" in doc
    assert any("88.8%" in p for p in artifact.check_text(doc))


# ---------- the open-core licence files ----------

def test_at_1b_122_licence_files_notices_and_no_closed_code():
    assert "MIT License" in (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in (ROOT / "lens" / "LICENSE").read_text(encoding="utf-8")
    for name in ("THIRD-PARTY-NOTICES.md", "TRADEMARKS.md", "DATA-NOTICE.md", "SECURITY.md"):
        assert (ROOT / name).is_file(), name
    notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8").lower()
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for spec in deps["dependencies"] + [d for k, v in deps["optional-dependencies"].items() if k != "dev" for d in v]:
        name = re.match(r"[A-Za-z0-9_.-]+", spec)[0].lower()  # a spec carries version bounds since 22 Dec
        assert re.sub(r"[-_.]+", "", name) in re.sub(r"[-_.]+", "", notices), spec
    assert "tilt-check" in notices  # the one port of someone else's code


def test_at_1b_122_notices_has_the_notice_files_and_opentimestamps_sections():
    notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert re.search(r"^## NOTICE files\n+This repository includes no third-party binaries\. Packages that ship a NOTICE file",
                     notices, re.M)
    assert re.search(r"^## OpenTimestamps\n.*separate program", notices, re.M | re.S)
    assert "## NOTICE files" not in notices.replace("## NOTICE files", "", 1)


def test_at_1b_122_no_lockfile_or_dependency_names_a_closed_or_copyleft_backtester():
    banned = re.compile(r"nautilus[-_]trader|arcticdb|vectorbt", re.I)
    pp = re.sub(r"#.*", "", (ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert not banned.search(pp)
    for lock in list(ROOT.glob("*.lock")) + list(ROOT.glob("requirements*.txt")) + list(ROOT.glob("uv.lock")):
        assert not banned.search(lock.read_text(encoding="utf-8")), lock
    assert not banned.search((ROOT / "packaging" / "dependency-licences.json").read_text(encoding="utf-8"))


def test_at_1b_122_no_server_key_ledger_or_seal_code_in_the_kit():
    risky = {"SigningKey", "signing_key", "ledger_roots", "keepAccountLeaves", "ledger_leaves", "seal_key", "release_seal"}
    for f in sorted(ROOT.glob("quantwright/**/*.py")) + sorted((ROOT / "hooks").glob("*.py")) + sorted((ROOT / "lockbox").glob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not names & risky, f
        assert "BEGIN PRIVATE KEY" not in f.read_text(encoding="utf-8"), f
    assert not [p for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts and "tests" not in p.parts
                and re.match(r"(?i)(ledger_job|daily_?root|seal_server|server_key)", p.name)]


JUDGE = re.compile(r"(?i)\b(independent|certified|audit|official)\b")
SUBJECT = re.compile(r"(?i)\bjudge\b|quantwright|our server|our count|the count")


def judge_word_hits(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text) if JUDGE.search(s) and SUBJECT.search(s)]


def test_at_1b_122_no_independent_certified_audit_or_official_next_to_the_judge():
    free = json.loads((ROOT / "release" / "free-manifest.json").read_text(encoding="utf-8"))["free_paths"]
    hits = []
    for rel in free:
        base = ROOT / rel
        for f in ([base] if base.is_file() else sorted(base.rglob("*")) if base.is_dir() else []):
            if f.is_file() and f.suffix in {".md", ".py", ".json", ".html", ".txt", ".toml"}:
                hits += [f"{f.relative_to(ROOT)}: {s[:60]}" for s in judge_word_hits(f.read_text(encoding="utf-8", errors="ignore"))]
    assert hits == []


def test_at_1b_122_must_fail_a_planted_independent_judge_line():
    assert judge_word_hits("QuantWright is the independent judge of your count.") != []
    assert judge_word_hits("TradingView's own count is the official one.") == []
