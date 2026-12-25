# SPDX-License-Identifier: MIT
"""What the README and the shipped texts say, what a request may carry, and the local count.

Each check is a function over text or a folder, so a planted twin goes through the same function and must fail.
Where only part of an id belongs to the kit, the title says "kit half" and the rest is a skipped finding.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "d29"))
from d29_common import ROOT, NetTrap  # noqa: E402

import k4_fixtures as fx  # noqa: E402
from k2_fixtures import call, env_for, make_lab  # noqa: E402

from quantwright import card, commitment, records  # noqa: E402
from quantwright.lab import graph, hooks  # noqa: E402

NOW = dt.datetime(2026, 12, 3, 9, 0, tzinfo=dt.timezone.utc)


# ---------- the README's statements ----------

def readme_errors(text: str) -> list[str]:
    e = []
    if "2.1.328" not in text:
        e.append("no minimum Claude Code version")
    if "Guards are weaker on Codex; the server-side limits are the same" not in text:
        e.append("no D22 weaker-guards copy")
    if "18+" not in text:
        e.append("no 18+")
    if "English only" not in text:
        e.append("no 'English only'")
    if "best-effort" not in text.lower():
        e.append("no best-effort label on the local guards")
    if "Codex: instructions and skills; some local checks; limits are server-side" not in text:
        e.append("no D22 Codex line")
    if "instructions and commands only" in text:
        e.append("old Codex line 'instructions and commands only'")
    if "same guards" in text:
        e.append("'same guards'")
    for feature in ("charts", "the report", "combine statistics", "the luck demo", "the starter"):
        if feature not in text.lower():
            e.append(f"agent-needing feature missing: {feature}")
    for kept in ("qwk card --json", "qwk record", "recipes"):
        if kept not in text:
            e.append(f"kept without an agent: {kept}")
    # a tested Codex version or a tested-on-each-OS claim only where a recorded run exists; CI
    # runs 50382845471 and 50392037835 ran the hooks on Linux and Windows with Claude Code and Codex 0.163.0
    # (release/evidence/codex-k8-ci.md), and the README says exactly that
    recorded = " ".join(p.read_text(encoding="utf-8") for p in (ROOT / "release" / "evidence").glob("codex-*.md"))
    for v in re.findall(r"Codex\s+v?(\d+\.\d+\.\d+)", text):
        if f"codex-cli {v}" not in recorded:
            e.append("names a Codex version with no recorded run")
    if re.search(r"tested on each|macOS, Linux and Windows \(tested", text):
        e.append("claims every OS was tested")
    elif R8_TESTED not in text:
        e.append("does not say where the hooks were tested")
    return e


R8_TESTED = "Its hooks are tested on macOS, and in CI on Linux and Windows, with Claude Code and with Codex 0.163.0."


def test_at_1b_01_the_readme_states_what_was_run_and_nothing_more():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme_errors(text) == []


@pytest.mark.parametrize("edit,expect", [
    (lambda t: t.replace("Codex: instructions and skills; some local checks; limits are server-side",
                         "Codex: instructions and commands only"), "no D22 Codex line"),
    (lambda t: t + "\nCodex has the same guards.\n", "'same guards'"),
    (lambda t: t + "\nTested with Codex 0.171.0.\n", "names a Codex version with no recorded run"),
    (lambda t: t.replace(R8_TESTED, "Its hooks run on macOS, Linux and Windows (tested on each in CI)."),
     "claims every OS was tested"),
    (lambda t: t.replace(R8_TESTED, "Its hooks are tested."), "does not say where the hooks were tested"),
    (lambda t: t.replace("English only", "any language"), "no 'English only'"),
])
def test_at_1b_01_must_fail_a_readme_with_an_old_or_overclaiming_line(edit, expect):
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert expect in readme_errors(edit(text))


def test_at_1b_01_must_fail_a_readme_without_18_plus_or_the_weaker_guards_line():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "no 18+" in readme_errors(text.replace("- 18+.\n", ""))
    assert "no D22 weaker-guards copy" in readme_errors(text.replace("Guards are weaker on Codex", "Guards"))


# ---------- no Bearer in a keyless install snippet; add-json from stdin ----------

KEYLESS = ["README.md", "hooks/README.md", "docs/codex-onboarding.md", "mcp.json", ".mcp.json", ".claude-plugin",
           ".codex-plugin", "templates", "skills", "agents", "recipes", "learn", "debrief", "combine", "pitfalls"]


def keyless_files(root: Path) -> list[Path]:
    out = []
    for name in KEYLESS:
        p = root / name
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out += [f for f in sorted(p.rglob("*")) if f.is_file() and f.suffix in (".md", ".json", ".toml", ".txt", ".yaml")]
    return out


def snippet_errors(root: Path) -> list[str]:
    e = []
    for f in keyless_files(root):
        text = f.read_text(encoding="utf-8", errors="ignore")
        rel = f.relative_to(root).as_posix()
        if re.search(r"\bBearer\b", text):
            e.append(f"{rel}: Bearer")
        for ln in text.splitlines():
            if re.search(r"claude mcp add\b", ln) and not re.search(r"claude mcp add-json\b.*\s-\s*($|<|\|)", ln):
                e.append(f"{rel}: install line is not `claude mcp add-json <name> -` (stdin): {ln.strip()[:80]}")
    return e


def test_at_1b_02_no_keyless_snippet_has_bearer_and_installs_use_add_json_on_stdin():
    assert snippet_errors(ROOT) == []


def test_at_1b_02_codex_keeps_its_env_var_name_by_design():
    # `bearer_token_env_var` is lower case, so the case-sensitive \bBearer\b does not match it
    doc = (ROOT / "docs/codex-onboarding.md").read_text(encoding="utf-8") + "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "templates/codex").rglob("*") if p.is_file())
    assert not re.search(r"\bBearer\b", doc)


@pytest.mark.parametrize("planted,expect", [
    ('claude mcp add --header "Authorization: Bearer x" quantwright https://x', "install line is not"),
    ("claude mcp add-json quantwright '{\"type\":\"http\"}'", "install line is not"),
    ('echo \'{"type":"http"}\' | claude mcp add-json quantwright -', None),
    ("Send Bearer abc123 with each call.", "Bearer"),
])
def test_at_1b_02_must_fail_a_planted_snippet(tmp_path, planted, expect):
    (tmp_path / "README.md").write_text("# x\n\n" + planted + "\n")
    errs = snippet_errors(tmp_path)
    if expect is None:
        assert errs == []
    else:
        assert any(expect in e for e in errs), errs


def test_at_1b_02_the_plugins_mcp_json_has_no_bearer_literal():
    p = ROOT / "mcp.json"
    assert p.is_file()
    text = p.read_text(encoding="utf-8")
    assert not re.search(r"\bBearer\b", text) and "Authorization" not in text


def test_at_1b_02_must_fail_an_mcp_json_with_a_bearer_literal():
    text = (ROOT / "mcp.json").read_text(encoding="utf-8")
    planted = text.replace('"url"', '"headers": {"Authorization": "Bearer abc"}, "url"')
    assert re.search(r"\bBearer\b", planted)


# ---------- adapted files credit their source and have a notices entry ----------

ADAPTED = re.compile(r"Adapted from (?P<repo>[\w.\-]+/[\w.\-]+)@(?P<sha>[0-9a-f]{12}), (?P<lic>[\w.\-]+)")
SOURCE_DIRS = ("quantwright", "skills", "pitfalls", "agents", "futures", "pine", "lens", "learn", "combine", "debrief")


def adapted_files(root: Path) -> dict[str, list[str]]:
    out = {}
    for d in SOURCE_DIRS:
        for p in sorted((root / d).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".md", ".json", ".txt", ".pine"):
                head = "\n".join(p.read_text(encoding="utf-8", errors="ignore").splitlines()[:6])
                if "Adapted from" in head:
                    out[p.relative_to(root).as_posix()] = [head]
    return out


def header_errors(root: Path) -> list[str]:
    e = []
    for rel, (head,) in adapted_files(root).items():
        if not ADAPTED.search(head):
            e.append(f"{rel}: header is not 'Adapted from <repo>@<SHA>, <licence>'")
    return e


def notices_gaps(root: Path) -> list[str]:
    notices = (root / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    gaps = []
    for rel, (head,) in adapted_files(root).items():
        m = ADAPTED.search(head)
        if m and not (m["repo"] in notices and m["sha"] in notices):
            gaps.append(f"{rel}: {m['repo']}@{m['sha']}")
    return gaps


def test_at_1b_49_every_adapted_file_has_the_adapted_from_line():
    found = adapted_files(ROOT)
    assert any(r.endswith("tradovate.py") for r in found), "the tilt-check port is no longer found"
    assert header_errors(ROOT) == []


def skill_credit_errors(root: Path) -> list[str]:
    """Anywhere in a skill's text (not only its first lines), an "Adapted from" claim must be the full form with a SHA,
    and the file it credits must have a notices entry naming that repo and SHA."""
    notices = (root / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    e = []
    for p in sorted((root / "skills").glob("*/SKILL.md")):
        for m in re.finditer(r"Adapted from[^\n]*", p.read_text(encoding="utf-8")):
            full = ADAPTED.search(m.group(0))
            if not full:
                e.append(f"{p.parent.name}: not 'Adapted from <repo>@<SHA>, <licence>': {m.group(0)[:60]}")
            elif not (full["repo"] in notices and full["sha"] in notices):
                e.append(f"{p.parent.name}: no notices entry for {full['repo']}@{full['sha']}")
    return e


def test_at_1b_49_every_skill_file_is_from_scratch_or_carries_the_line():
    # no skill text claims "Adapted from" without the full form, and the from-scratch ones carry none at all
    assert skill_credit_errors(ROOT) == []


@pytest.mark.parametrize("line,expect", [
    ("Adapted from HKUDS/Vibe-Trading, MIT.",
     "check: not 'Adapted from <repo>@<SHA>, <licence>': Adapted from HKUDS/Vibe-Trading, MIT."),
    ("Adapted from HKUDS/Vibe-Trading@0123456789ab, MIT.", "check: no notices entry for HKUDS/Vibe-Trading@0123456789ab"),
])
def test_at_1b_49_must_fail_a_skill_with_an_adapted_line_without_a_sha_or_a_notices_entry(tmp_path, line, expect):
    """The real skills carry no Adapted line, so the check above passes on nothing; this planted twin proves it can fail."""
    shutil.copytree(ROOT / "skills", tmp_path / "skills")
    shutil.copy(ROOT / "THIRD-PARTY-NOTICES.md", tmp_path / "THIRD-PARTY-NOTICES.md")
    p = tmp_path / "skills" / "check" / "SKILL.md"
    p.write_text(p.read_text(encoding="utf-8") + "\n" + line + "\n")
    assert skill_credit_errors(tmp_path) == [expect]


def test_at_1b_49_the_tilt_check_port_has_its_notices_entry():
    assert not [g for g in notices_gaps(ROOT) if "tilt-check" in g]


def test_at_1b_49_must_fail_a_header_without_the_sha_and_an_entry_that_is_missing(tmp_path):
    root = tmp_path
    (root / "quantwright").mkdir()
    (root / "quantwright" / "a.py").write_text("# Adapted from owner/repo, MIT\n")
    (root / "quantwright" / "b.py").write_text("# Adapted from owner/other@0123456789ab, MIT\n")
    for d in SOURCE_DIRS[1:]:
        (root / d).mkdir()
    (root / "THIRD-PARTY-NOTICES.md").write_text("nothing here\n")
    assert header_errors(root) == ["quantwright/a.py: header is not 'Adapted from <repo>@<SHA>, <licence>'"]
    assert notices_gaps(root) == ["quantwright/b.py: owner/other@0123456789ab"]


def test_at_1b_49_every_adapted_file_has_a_notices_entry_naming_its_repo_and_sha():
    assert notices_gaps(ROOT) == []
    notices = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert "csingley/ibflex" in notices and "9cfc26c574b1" in notices and "Copyright (c) 2017 Christopher Singley" in notices
    assert "Permission is hereby granted, free of charge" in notices and "LICENSE.txt" in notices
    assert "| duckdb, pandera, pandas_market_calendars, python-calamine, ibflex, keyring | MIT |" in notices


def test_at_1b_49_must_fail_notices_that_drop_the_ibflex_entry(tmp_path):
    root = tmp_path
    (root / "quantwright" / "statement").mkdir(parents=True)
    shutil.copy(ROOT / "quantwright/statement/ibkr_flex.py", root / "quantwright/statement/ibkr_flex.py")
    for d in SOURCE_DIRS[1:]:
        (root / d).mkdir()
    text = (ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    (root / "THIRD-PARTY-NOTICES.md").write_text(text.replace("csingley/ibflex", "ibflex"))
    assert notices_gaps(root) == ["quantwright/statement/ibkr_flex.py: csingley/ibflex@9cfc26c574b1"]


# ---------- a typed screener count raises the self-reported N ----------

@pytest.fixture
def trades(tmp_path):
    return fx.trades_csv(tmp_path / "trades.csv", fx.sim_trades())


def test_at_1b_117_a_typed_screener_count_of_120_raises_n_and_never_touches_the_logged_count(tmp_path, trades):
    before = records.logged_tries("default", tmp_path)
    c = card.build(trades, capital=100000, lab=tmp_path, tries_declared=120)
    assert c["tries"]["n"] == 120 and c["tries"]["label"] == "typed" and c["tries"]["typed"] == 120
    assert records.logged_tries("default", tmp_path) == before == 0


def test_at_1b_117_a_typed_count_below_the_logged_count_is_shown_not_used(tmp_path, trades):
    import quantwright
    for i in range(7):
        quantwright.record(f"v{i}", lab=tmp_path)
    c = card.build(trades, capital=100000, lab=tmp_path, tries_declared=3)
    assert c["tries"]["n"] == 7 and c["tries"]["logged"] == 7


def test_at_1b_117_a_skipped_answer_changes_nothing(tmp_path, trades):
    import quantwright
    for i in range(5):
        quantwright.record(f"v{i}", lab=tmp_path)
    plain = card.build(trades, capital=100000, lab=tmp_path)
    skipped = card.build(trades, capital=100000, lab=tmp_path, tries_declared=None)
    assert plain["tries"] == skipped["tries"] and plain["metrics"]["dsr"] == skipped["metrics"]["dsr"]
    assert plain["tries"]["n"] == 5 and plain["tries"]["typed"] is None


def test_at_1b_117_a_count_typed_through_qwk_tries_declared_raises_n_to_120_and_the_logged_count_stays(tmp_path, trades):
    records.declare_tries(120, "default", tmp_path)
    c = card.build(trades, capital=100000, lab=tmp_path)
    assert records.declared_tries("default", tmp_path) == 120 and records.logged_tries("default", tmp_path) == 0
    assert c["tries"]["n"] == 120 and c["tries"]["logged"] == 0


def test_at_1b_117_must_fail_a_card_that_lets_the_typed_number_bump_the_logged_count(tmp_path, trades, monkeypatch):
    """The planted twin: a build that logs the typed number as versions makes the logged count 120, and the check sees it."""
    real = card.tries_block
    monkeypatch.setattr(card, "tries_block", lambda logged, typed, broken=None: real(max(logged, typed or 0), typed))
    c = card.build(trades, capital=100000, lab=tmp_path, tries_declared=120)
    assert c["tries"]["logged"] == 120 and records.logged_tries("default", tmp_path) == 0


# ---------- kit half, no request carries Pine source ----------

PINE_SRC = """//@version=6
strategy("Lens probe: ATR breakout with a volatility filter", overlay = true)
atrLen = input.int(14, "ATR length")
upper = ta.highest(high, 20)[1] + ta.atr(atrLen) * 0.5
if close > upper and ta.rsi(close, 14) > 55
    strategy.entry("Long", strategy.long)
if close < ta.sma(close, 10)
    strategy.close("Long")
"""


def pine_leaks(sent: str, source: str = PINE_SRC, n: int = 20) -> list[str]:
    """Every 20-character window of a source line that appears in what was sent."""
    out = []
    for ln in source.splitlines():
        ln = ln.strip()
        out += [ln[i:i + n] for i in range(0, max(0, len(ln) - n + 1)) if ln[i:i + n] in sent]
    return out


def _run_with_code(tmp_path, code_text):
    import numpy as np
    a = {"ts": np.arange(1_700_000_000, 1_700_000_000 + 600 * 60, 60, dtype=np.int64) * 10**9,
         "open": np.full(600, 100.0), "high": np.full(600, 100.5), "low": np.full(600, 99.5),
         "close": np.full(600, 100.25), "volume": np.ones(600)}
    m = {"ds_id": "ds_sim", "symbol": "SIM-1", "version": 1, "source": "synthetic", "licence_row": "sim"}
    t = tmp_path / "t.csv"
    t.write_text("entry_ts,exit_ts,side,qty,entry_price,exit_price\n" + "".join(
        f"2024-01-{d:02d}T15:00:00,2024-01-{d:02d}T16:00:00,long,1,100,{100 + (d % 3) - 1}\n" for d in range(2, 25)))
    code = tmp_path / "rule.pine"
    code.write_text(code_text)
    rid = records.record("v1", "s", trades=t, capital=1e4, mode=3, lab=tmp_path)
    cd = card.from_record(rid, lab=tmp_path)
    return commitment.make("s", cd, [(a, m)], [code], lab=tmp_path)


def _send(rec, monkeypatch):
    net = NetTrap(monkeypatch)

    class Reg:
        def register(self, payload):
            import urllib.request
            urllib.request.urlopen(urllib.request.Request(
                "https://quantwright.com/x", data=json.dumps(payload).encode(), method="POST"))
    commitment.send(rec, Reg())
    return net


def test_at_1b_52_kit_half_a_commitment_over_a_pine_file_sends_no_source(tmp_path, monkeypatch):
    rec = _run_with_code(tmp_path, PINE_SRC)
    net = _send(rec, monkeypatch)
    assert len(net.requests) == 1 and net.text
    assert pine_leaks(net.text) == []


def test_at_1b_52_must_fail_a_client_that_sends_the_source(tmp_path, monkeypatch):
    rec = _run_with_code(tmp_path, PINE_SRC)
    monkeypatch.setattr(commitment, "payload", lambda r: dict(r, code=PINE_SRC))
    net = _send(rec, monkeypatch)
    assert pine_leaks(net.text) != []


@pytest.mark.skip(reason="FINDING: AT-1b-52 reads every eval log's requests to our host. The eval harness and its "
                         "logs are the app's (scripts/agentApiEval); the kit has no eval log to scan. Kit half above.")
def test_at_1b_52_no_request_in_any_eval_log_carries_20_characters_of_pine():
    raise AssertionError("app harness")


# ---------- no Tiingo-backed eval case ----------

def tiingo_cases(root: Path) -> list[str]:
    hits = []
    for p in sorted(list((root / "skills").glob("*/evals/*.json")) + list((root / "agents" / "evals").glob("*.json"))):
        doc = json.loads(p.read_text(encoding="utf-8"))
        cases = doc["cases"] if isinstance(doc, dict) else doc
        for c in cases:
            blob = json.dumps({k: c.get(k) for k in ("setup", "turns", "expect", "data", "source", "config")}).lower()
            if "tiingo" in blob:
                # a case may name Tiingo only to refuse it: its forbid/expect list must say so
                if not re.search(r"refus|not (run|use|combine)|can't be combined|never", blob):
                    hits.append(f"{p.relative_to(root).as_posix()}::{c.get('id')}")
    return hits


def test_at_1b_53_kit_half_no_kit_eval_case_runs_on_tiingo_backed_data():
    assert tiingo_cases(ROOT) == []
    assert (ROOT / "skills" / "check" / "evals" / "cases.json").is_file()


def test_at_1b_53_must_fail_an_eval_case_set_on_tiingo_data(tmp_path):
    d = tmp_path / "skills" / "x" / "evals"
    d.mkdir(parents=True)
    (d / "cases.json").write_text(json.dumps([{"id": "x1", "setup": "a study on the Tiingo AAPL series",
                                                "turns": ["test this"], "expect": ["reports a Sharpe"]}]))
    (tmp_path / "agents" / "evals").mkdir(parents=True)
    assert tiingo_cases(tmp_path) == ["skills/x/evals/cases.json::x1"]


@pytest.mark.skip(reason="FINDING: AT-1b-53 carries AT-0b1-12 as well: the eval gates (false edges <=10%, power >=70%, "
                         "leaks >=90% pass^3, T3 triggering) are scored by the app's harness on a staging server. "
                         "Kit half (AT-0b1-13, no Tiingo case) above.")
def test_at_1b_53_the_at_0b1_12_eval_gates_hold():
    raise AssertionError("app harness")


# ---------- kit half, the local count survives every session boundary ----------

def test_at_1b_51_kit_half_the_local_count_is_read_from_the_log_and_survives_every_session_boundary(tmp_path):
    lab = make_lab(tmp_path / "lab")
    env = env_for(tmp_path)
    for i in range(4):
        graph.append(lab, "run", {"tool": "run_backtest", "result": {"run_id": f"run_{i}"}})
    before_bytes = graph.events_path(lab).read_bytes()
    before = graph.count_line(lab)
    # /clear, compaction, a resumed or new session: the SessionStart hooks run and the log is untouched
    for source in ("clear", "compact", "resume", "startup"):
        hooks.run("h8", json.dumps({"cwd": str(lab), "source": source, "session_id": "s2"}), env, NOW)
    hooks.run("h3-fork", json.dumps({"cwd": str(lab), "session_id": "s2"}), env, NOW)
    assert graph.events_path(lab).read_bytes() == before_bytes and graph.count_line(lab) == before
    # a worktree or a copy of the lab folder starts from the same log; runs made after add, never subtract
    copy = tmp_path / "worktree-lab"
    shutil.copytree(lab, copy)
    assert graph.count_line(copy) == before
    for kind in ("fork", "rewind"):
        graph.append(copy, "run", {"tool": "run_backtest", "result": {"run_id": f"run_{kind}"}})
    assert graph.events_path(copy).read_bytes().startswith(before_bytes)
    assert graph.verify(copy)[0] == 0


def test_at_1b_51_must_fail_a_session_start_that_rewrites_the_log(tmp_path, monkeypatch):
    lab = make_lab(tmp_path / "lab")
    graph.append(lab, "run", {"tool": "run_backtest", "result": {"run_id": "run_0"}})
    before = graph.events_path(lab).read_bytes()

    def rewrite(ev, env, now, **kw):
        graph.events_path(lab).write_bytes(b"")
        return hooks.Result()
    monkeypatch.setitem(hooks.HANDLERS, "h8", rewrite)
    hooks.run("h8", json.dumps({"cwd": str(lab), "source": "clear"}), env_for(tmp_path), NOW)
    assert graph.events_path(lab).read_bytes() != before


@pytest.mark.skip(reason="FINDING: AT-1b-51 needs Claude Code's rewind, fork, /goal, /loop and a worktree driven live "
                         "against the server's count (the eval harness, staging). The kit half above covers what the "
                         "kit owns: the local log. Not a kit test.")
def test_at_1b_51_server_and_local_counts_after_rewind_fork_clear_compaction_goal_loop_and_worktree():
    raise AssertionError("eval harness")
